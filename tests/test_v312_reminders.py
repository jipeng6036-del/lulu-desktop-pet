from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lulu_pet.life_reminders import CALENDAR_KINDS, INTERVAL_KINDS, ReminderOptions, ReminderScheduler, ReminderSnapshot
from lulu_pet.preferences import load_preferences, save_preferences


MONDAY = datetime(2026, 11, 30, 11, 59, tzinfo=timezone.utc)


class ReminderCalendarTests(unittest.TestCase):
    def start(self, local=MONDAY, snapshot=None, **overrides):
        defaults = dict(water_enabled=False, toilet_enabled=False, meal_enabled=True)
        self.options = ReminderOptions(**(defaults | overrides))
        self.origin = local
        self.wall = local.timestamp()
        self.now = 0
        self.model = ReminderScheduler(0, self.wall, self.options, snapshot)

    def step(self, seconds, **flags):
        self.now += seconds
        return self.model.advance(self.now, self.wall+self.now, self.origin+timedelta(seconds=self.now), **flags)

    def walk(self, seconds, **flags):
        for _ in range(seconds//30):
            self.step(30, **flags)
        if seconds%30:
            self.step(seconds%30, **flags)

    def state(self, kind="meal"):
        snapshot = self.model.snapshot(self.now, self.wall+self.now)
        return getattr(snapshot, kind+"_calendar")

    def test_calendar_overview_displays_next_local_day_and_actual_snooze(self):
        self.start(meal_days=(0, 2), work_end_enabled=True, work_end_days=(1,))
        self.step(1)
        self.assertEqual(self.model.calendar_remaining("meal", MONDAY, show_next=True), "今天 12:00")
        self.assertEqual(self.model.calendar_remaining("work_end", MONDAY, show_next=True), "明天 18:00")
        self.walk(59)
        self.assertTrue(self.model.respond("meal", "later5", self.now))
        local = self.origin + timedelta(seconds=self.now)
        self.assertEqual(self.model.calendar_remaining("meal", local, show_next=True), "延后至 12:05")
        self.walk(300)
        self.assertTrue(self.model.respond("meal", "done", self.now))
        self.assertEqual(self.model.calendar_remaining("meal", local, show_next=True), "周三 12:00")
        self.assertEqual(self.model.calendar_remaining("meal", local), "今天已处理")

    def test_next_calendar_label_crosses_sunday_year_and_single_day_boundaries(self):
        self.start(local=datetime(2026, 12, 31, 17, 30, tzinfo=timezone.utc),
                   meal_enabled=False, meal_days=(), work_end_enabled=True, work_end_days=(0,))
        self.step(1)
        local = self.model.last_local
        self.assertEqual(self.model.calendar_remaining("work_end", local, show_next=True), "下周一 18:00")
        self.assertEqual(self.model.calendar_remaining("meal", local, show_next=True), "关闭")
        self.start(meal_days=(0,))
        self.walk(60)
        self.assertTrue(self.model.respond("meal", "skip", self.now))
        self.assertEqual(self.model.calendar_remaining("meal", self.model.last_local, show_next=True), "下周一 12:00")

    def test_next_calendar_label_skips_muted_slots_including_snooze(self):
        self.start()
        self.step(1)
        self.model.mute_until(self.wall+61)
        self.assertEqual(self.model.calendar_remaining("meal", self.model.last_local, show_next=True), "明天 12:00")
        self.model.mute_until(self.wall+60)
        self.assertEqual(self.model.calendar_remaining("meal", self.model.last_local, show_next=True), "今天 12:00")
        self.walk(59)
        self.assertEqual(self.model.pending, ("meal",))
        self.assertTrue(self.model.respond("meal", "later", self.now))
        self.model.mute_until(self.wall+1800)
        slot = lambda: self.model.calendar_remaining("meal", self.model.last_local, show_next=True)
        self.assertEqual(slot(), "明天 12:00")
        self.model.mute_until(None)
        self.assertEqual(slot(), "延后至 12:10")
        self.model.mute_until(self.wall+1800)
        self.walk(602)
        self.assertEqual(self.state().state, "skipped")
        self.assertEqual(slot(), "明天 12:00")

    def test_all_enabled_items_combine_and_have_independent_responses(self):
        self.start(water_enabled=True, water_minutes=1, toilet_enabled=True, toilet_minutes=1,
                   move_enabled=True, move_minutes=1, look_far_enabled=True, look_far_minutes=1,
                   work_end_enabled=True, work_end_minute=720)
        self.model.configure(self.options, 0, rest_minutes=1, rest_enabled=True)
        self.step(30)
        self.assertEqual(self.step(30), INTERVAL_KINDS + CALENDAR_KINDS)
        token = self.model.offer_token
        self.assertTrue(self.model.presented(60))
        self.assertTrue(self.model.respond("water", "later15", 61, token))
        self.assertTrue(self.model.respond("move", "done", 62, token))
        self.assertTrue(self.model.respond("meal", "skip", 63, token))
        self.assertFalse(self.model.respond("meal", "done", 64, token))
        self.assertEqual(self.model.pending, ("toilet", "rest", "look_far", "work_end"))
        self.assertEqual(self.model.next_due("water"), 961)
        self.assertEqual(self.model.next_due("move"), 122)
        self.assertEqual(self.state().state, "skipped")
        self.assertEqual(self.state("work_end").state, "shown")

    def test_calendar_due_just_before_a_displayed_offer_expires_gets_a_full_response_window(self):
        self.start(MONDAY-timedelta(seconds=16.1), water_enabled=True, water_minutes=1)
        self.walk(60)
        self.step(1.2)
        self.model.presented(self.now)
        first_token = self.model.offer_token
        self.step(14.9)
        self.assertEqual(self.model.pending, ("water",))
        self.assertEqual(self.state().state, "deferred")
        self.assertAlmostEqual(self.state().deadline, self.wall+76.1+self.model.presentation_grace_seconds)
        self.step(.2)
        self.assertFalse(self.model.pending)
        self.assertEqual(self.step(.1), ("meal",))
        self.assertEqual(self.model.offer_token, first_token+1)
        self.model.presented(self.now)
        self.assertFalse(self.model.respond("meal", "skip", self.now, first_token))
        self.assertEqual(self.model.expires_at-self.now, self.model.display_seconds)

    def test_calendar_can_join_an_offer_that_has_not_yet_been_displayed(self):
        self.start(MONDAY-timedelta(seconds=1), water_enabled=True, water_minutes=1)
        self.walk(60)
        token = self.model.offer_token
        self.step(1)
        self.assertEqual(self.model.pending, ("water", "meal"))
        self.assertEqual(self.model.offer_token, token)
        self.model.presented(self.now)
        self.assertEqual(self.state().state, "shown")

    def test_adding_other_weekdays_preserves_todays_snooze_and_deferred_meal(self):
        for snooze in (True, False):
            with self.subTest(snooze=snooze):
                self.start(meal_days=tuple(range(5)))
                self.walk(60, blocked=not snooze)
                if snooze:
                    self.model.presented(self.now)
                    self.step(1)
                    self.assertTrue(self.model.respond("meal", "later5", self.now))
                previous = self.state()
                self.model.configure(replace(self.options, meal_days=tuple(range(7))), self.now)
                self.assertEqual(self.state(), previous)
                if snooze:
                    self.walk(299)
                    self.assertFalse(self.model.pending)
                self.assertEqual(self.step(1), ("meal",))
                self.assertEqual(self.state().snoozed, snooze)

    def test_draft_preview_matches_apply_with_snooze_retime_and_do_not_disturb(self):
        self.start(meal_days=tuple(range(5)))
        self.walk(60)
        self.model.presented(self.now)
        self.model.respond("meal", "later5", self.now)
        local = self.model.last_local
        for change, expected in ((dict(meal_days=tuple(range(7))), "延后至 12:05"),
                                 (dict(meal_minute=735), "今天 12:15"),
                                 (dict(meal_days=(5, 6)), "周六 12:00"),
                                 (dict(meal_enabled=False), "关闭")):
            with self.subTest(change=change):
                draft = replace(self.options, **change)
                before = self.model.snapshot(self.now, self.wall+self.now)
                revision = self.model.revision
                preview = self.model.calendar_remaining("meal", local, show_next=True, draft=draft)
                self.assertEqual(preview, expected)
                self.assertEqual(self.model.snapshot(self.now, self.wall+self.now), before)
                self.assertEqual(self.model.revision, revision)
                applied = ReminderScheduler(self.now, self.wall+self.now, self.options, before)
                applied.last_local = local
                applied.configure(draft, self.now)
                self.assertEqual(applied.calendar_remaining("meal", local, show_next=True), preview)
        self.model.mute_until(self.wall+3600)
        draft = replace(self.options, meal_minute=735)
        self.assertEqual(self.model.calendar_remaining("meal", local, show_next=True, draft=draft),
                         "明天 12:15")

    def test_removing_today_cancels_a_snooze_even_if_the_day_is_added_back(self):
        self.start()
        self.walk(60)
        self.model.presented(self.now)
        self.model.respond("meal", "later5", self.now)
        self.model.configure(replace(self.options, meal_days=(5, 6)), self.now)
        self.assertEqual(self.state().state, "skipped")
        self.model.configure(self.options, self.now)
        self.walk(300)
        self.assertFalse(self.model.pending)

    def test_game_defers_both_calendar_and_interval_until_the_whole_round_ends(self):
        self.start(look_far_enabled=True, look_far_minutes=1)
        self.step(30, game_active=True)
        self.assertIsNone(self.step(30, game_active=True))
        self.assertEqual(self.state().state, "game")
        self.walk(8*60, blocked=True, game_active=True)
        self.assertFalse(self.model.pending)
        self.assertEqual(self.step(1), ("look_far", "meal"))
        self.assertEqual(self.state().state, "offered")

    def test_game_that_outlasts_local_grace_cannot_replay_calendar(self):
        self.start()
        self.walk(11*60+1, blocked=True, game_active=True)
        self.assertEqual(self.state().state, "skipped")
        self.assertIsNone(self.step(1))
        self.assertFalse(self.model.pending)

    def test_waiting_reason_tracks_the_current_blocker_without_extending_grace(self):
        for snooze in (False, True):
            with self.subTest(snooze=snooze):
                self.start()
                if snooze:
                    self.walk(60)
                    self.assertTrue(self.model.respond("meal", "later5", self.now))
                self.walk(300 if snooze else 60, game_active=True)
                original = self.state()
                self.assertEqual(original.state, "game")
                for flag, status, label in (
                        ("blocked", "deferred", "当前操作结束后提醒"),
                        ("game_active", "game", "游戏结束后提醒"),
                        ("blocked", "deferred", "当前操作结束后提醒")):
                    self.step(1, **{flag: True})
                    self.assertEqual(self.state(), replace(original, state=status))
                    self.assertEqual(self.model.calendar_remaining("meal", self.model.last_local, show_next=True), label)
                    revision = self.model.revision
                    self.step(1, **{flag: True})
                    self.assertEqual(self.model.revision, revision)
                self.assertEqual(self.step(1), ("meal",))
                self.assertEqual(self.state().deadline, original.deadline)
                self.assertEqual(self.state().snoozed, snooze)

    def test_resuming_on_the_due_instant_keeps_the_occurrence_without_backfilling(self):
        for snooze in (False, True):
            for late in (0, 2):
                for blocked in (True, False):
                    with self.subTest(snooze=snooze, late=late, blocked=blocked):
                        self.start()
                        if snooze:
                            self.walk(60)
                            self.assertTrue(self.model.respond("meal", "later5", self.now))
                            self.walk(240)
                        self.step(10, paused=True)
                        self.step(30, paused=True)
                        result = self.step(20 + late, blocked=blocked)
                        self.assertFalse(self.model.paused)
                        if late:
                            self.assertIsNone(result)
                            self.assertEqual(self.state().state, "skipped")
                            self.assertIsNone(self.step(1))
                            continue
                        if blocked:
                            self.assertIsNone(result)
                            self.assertEqual(self.state().state, "deferred")
                            result = self.step(1)
                        self.assertEqual(result, ("meal",))
                        self.assertEqual(self.state().snoozed, snooze)

    def test_transient_block_defers_and_merges_with_other_items_on_release(self):
        self.start(look_far_enabled=True, look_far_minutes=1)
        self.step(30)
        self.assertIsNone(self.step(30, blocked=True))
        self.assertEqual(self.state().state, "deferred")
        self.assertEqual(self.state().deadline, self.wall+660)
        self.walk(90, blocked=True)
        self.assertEqual(self.step(1), ("look_far", "meal"))
        self.assertTrue(self.model.presented(self.now))
        self.assertEqual(self.state().state, "shown")

    def test_transient_block_never_extends_deadline_or_crosses_midnight(self):
        self.start()
        self.walk(660, blocked=True)
        self.assertEqual(self.state().state, "deferred")
        self.assertIsNone(self.step(1))
        self.assertEqual(self.state().state, "skipped")

        self.start(MONDAY.replace(hour=23, minute=58), meal_minute=1439)
        self.walk(120, blocked=True)
        self.assertIsNone(self.step(1))
        self.assertEqual(self.state().state, "skipped")

    def test_unshown_offer_interrupted_by_manual_use_keeps_its_original_deadline(self):
        self.start()
        self.walk(60)
        original = self.state().deadline
        self.model.interrupt()
        self.assertEqual(self.state().state, "deferred")
        self.assertEqual(self.state().deadline, original)
        self.assertEqual(self.step(10), ("meal",))
        self.assertEqual(self.state().deadline, original)
        self.model.presented(self.now)
        self.model.interrupt()
        self.assertEqual(self.state().state, "shown")
        self.assertIsNone(self.step(1))

    def test_transient_defer_does_not_survive_unavailability_or_restarting_after_target(self):
        for condition in ("paused", "restart"):
            with self.subTest(condition=condition):
                self.start()
                self.walk(60, blocked=True)
                self.assertEqual(self.state().state, "deferred")
                if condition == "paused":
                    self.assertIsNone(self.step(1, paused=True))
                else:
                    snapshot = self.model.snapshot(self.now, self.wall+self.now)
                    self.start(MONDAY+timedelta(seconds=62), snapshot)
                    self.assertIsNone(self.step(0))
                self.assertEqual(self.state().state, "skipped")

    def test_lock_sleep_mute_and_closed_app_skip_the_scheduled_occurrence(self):
        for condition in ("lock", "sleep", "mute", "exit"):
            with self.subTest(condition=condition):
                self.start(MONDAY+timedelta(minutes=2) if condition == "exit" else MONDAY)
                if condition == "lock":
                    self.step(30, paused=True)
                    self.step(30, paused=True)
                elif condition == "sleep":
                    self.step(70)
                elif condition == "mute":
                    self.model.mute_until(self.wall+300)
                    self.walk(60)
                else:
                    self.step(0)
                self.assertEqual(self.state().state, "skipped")
                self.assertIsNone(self.step(1))
                self.assertFalse(self.model.pending)

    def test_dnd_ending_inside_target_minute_still_skips_that_occurrence(self):
        self.start()
        self.model.mute_until(self.wall+61)
        self.walk(59)
        self.assertIsNone(self.step(3))
        self.assertEqual(self.state().state, "skipped")

    def test_mute_today_ends_at_the_same_midnight_as_a_scheduled_meal(self):
        midnight = datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp()
        for before in (15, 19.9993994):
            for fraction in (.0006006, .0007007, .0342312, .0671935):
                with self.subTest(before=before, fraction=fraction):
                    start = midnight-before
                    self.start(datetime.fromtimestamp(start, timezone.utc), meal_minute=0)
                    end = self.model.mute_today(start, self.origin)
                    self.assertEqual(end, midnight)
                    self.model.advance(0, start, self.origin)
                    wall = midnight + fraction
                    local = datetime.fromtimestamp(wall, timezone.utc)
                    self.assertEqual(self.model.advance(wall-start, wall, local), ("meal",))
                    self.assertEqual(self.model.calendar_remaining("meal", local), "00:00")
                    self.assertIsNone(self.model.advance(wall-start+.1, wall+.1, local+timedelta(seconds=.1)))

    def test_ending_dnd_by_hand_does_not_replay_a_missed_time_between_ticks(self):
        for snooze in (False, True):
            for late in (0, .04, 2):
                with self.subTest(snooze=snooze, late=late):
                    self.start()
                    if snooze:
                        self.walk(60)
                        self.assertTrue(self.model.respond("meal", "later5", self.now))
                        self.walk(240)
                    self.model.mute_until(self.wall + self.now + 1800)
                    self.step(30)
                    self.step(29.95)
                    self.model.mute_until(None)
                    result = self.step(.05 + late)
                    self.assertEqual(result, None if late else ("meal",))
                    self.assertEqual(self.state().state, "skipped" if late else "offered")
                    self.assertEqual(self.state().snoozed, snooze)
                    self.assertIsNone(self.step(.2))

    def test_confirmed_snooze_is_saved_once_and_restarts_before_its_due_time(self):
        self.start()
        self.walk(60)
        self.assertTrue(self.model.presented(60))
        self.assertTrue(self.model.respond("meal", "later5", 61))
        saved = self.model.snapshot(61, self.wall+61)
        restored = ReminderSnapshot.from_dict(json.loads(json.dumps(asdict(saved))))
        self.start(MONDAY+timedelta(seconds=62), restored)
        self.walk(298)
        self.assertFalse(self.model.pending)
        self.assertEqual(self.step(1), ("meal",))
        self.assertFalse(self.model.snooze_available("meal"))
        self.assertFalse(self.model.respond("meal", "later5", self.now))
        self.assertTrue(self.model.respond("meal", "done", self.now))
        self.assertEqual(self.state().state, "done")

    def test_snoozes_crossing_midnight_expire_and_weekdays_are_independent(self):
        start = MONDAY.replace(hour=23, minute=57)
        self.start(start, meal_minute=1438, meal_days=(0,), work_end_enabled=True,
                   work_end_minute=1438, work_end_days=(1,))
        self.walk(60)
        self.assertEqual(self.model.pending, ("meal",))
        self.assertTrue(self.model.respond("meal", "later5", 61))
        self.assertEqual(self.state().state, "skipped")
        self.walk(121)
        self.assertEqual(self.model.calendar_remaining("meal", start+timedelta(seconds=self.now)), "今天不提醒")
        self.assertIsNone(self.state("work_end"))

    def test_calendar_snooze_choices_end_at_midnight_but_intervals_continue(self):
        for minutes, expected in ((16, {"later5", "later", "later15"}),
                                  (15, {"later5", "later"}), (10, {"later5"}), (5, set())):
            with self.subTest(minutes=minutes):
                self.start(MONDAY.replace(hour=23, minute=59-minutes), meal_minute=1440-minutes,
                           work_end_enabled=True, work_end_minute=1440-minutes)
                self.walk(60)
                self.model.presented(self.now)
                for kind in CALENDAR_KINDS:
                    self.assertEqual(set(self.model.snooze_choices(kind, self.now)), expected)
                    self.assertEqual(self.model.snooze_available(kind), bool(expected))
                self.assertEqual(set(self.model.snooze_choices("water", self.now)), {"later5", "later", "later15"})

    def test_snooze_checks_the_reply_time_between_ticks(self):
        self.start(MONDAY.replace(hour=23, minute=53, second=59, microsecond=750000), meal_minute=1434)
        self.step(0)
        self.walk(60, blocked=True)
        self.step(0)
        self.assertTrue(self.model.presented(self.now))
        self.assertIn("later5", self.model.snooze_choices("meal", self.now+.249))
        self.assertNotIn("later5", self.model.snooze_choices("meal", self.now+.25))

    def test_independent_days_and_times_ignore_interval_work_hours(self):
        self.start(schedule_enabled=True, weekdays_only=True, start_minute=60, end_minute=120,
                   meal_days=(0,), work_end_enabled=True, work_end_minute=721, work_end_days=(0,))
        self.walk(60)
        self.assertEqual(self.model.pending, ("meal",))
        self.model.presented(60)
        self.model.respond("meal", "done", 62)
        self.walk(60)
        self.assertEqual(self.model.pending, ("work_end",))
        self.assertEqual(self.state().state, "done")

    def test_dst_repetition_and_rollback_do_not_duplicate_and_skipped_time_stays_skipped(self):
        daylight = timezone(timedelta(hours=-7))
        standard = timezone(timedelta(hours=-8))
        local = datetime(2026, 11, 1, 1, 29, 59, tzinfo=daylight)
        self.start(local, meal_minute=90)
        self.step(0)
        self.assertEqual(self.step(1), ("meal",))
        self.assertTrue(self.model.respond("meal", "done", 1))
        repeated = local.replace(minute=30, second=0, tzinfo=standard)
        self.assertIsNone(self.model.advance(3601, repeated.timestamp(), repeated))
        yesterday = repeated-timedelta(days=1)
        self.assertIsNone(self.model.advance(3602, yesterday.timestamp(), yesterday))
        self.assertEqual(self.state().state, "done")

        local = datetime(2026, 3, 8, 1, 59, 59, tzinfo=standard)
        self.start(local, meal_minute=150)
        self.step(0)
        after_jump = local.replace(hour=3, minute=0, second=0, tzinfo=daylight)
        self.assertIsNone(self.model.advance(1, after_jump.timestamp(), after_jump))
        self.assertEqual(self.state().state, "skipped")

    def test_moving_today_to_a_new_future_time_replaces_only_that_occurrence(self):
        for outcome in ("done", "skip", "later", "deferred", "offered", "shown", "game"):
            with self.subTest(outcome=outcome):
                self.start(work_end_enabled=True, work_end_minute=720)
                self.walk(60, blocked=outcome == "deferred", game_active=outcome == "game")
                token = self.model.offer_token
                if outcome in ("done", "skip", "later", "shown"):
                    self.model.presented(self.now)
                    if outcome != "shown":
                        self.assertTrue(self.model.respond("meal", outcome, self.now, token))
                other = self.state("work_end")
                self.model.configure(replace(self.options, meal_minute=722), self.now)
                self.assertEqual(self.state("work_end"), other)
                self.assertEqual(self.model.calendar_remaining("meal", self.model.last_local), "12:02")
                self.assertFalse(self.model.respond("meal", "done", self.now, token))
                self.assertIsNone(self.state("meal"))
                self.walk(120)
                self.assertIn("meal", self.model.pending)
                self.assertNotEqual(self.model.offer_token, token)
                self.assertTrue(self.model.snooze_available("meal"))

    def test_retime_after_missed_default_survives_restart_but_toggle_does_not_duplicate(self):
        self.start(MONDAY.replace(hour=13, minute=0))
        self.step(0)
        self.assertEqual(self.state().state, "skipped")
        options = replace(self.options, meal_minute=782)
        self.model.configure(options, 0)
        self.model = ReminderScheduler(0, self.wall, options, self.model.snapshot(0, self.wall))
        self.walk(120)
        self.assertEqual(self.model.pending, ("meal",))
        self.model.respond("meal", "done", self.now)
        self.model.configure(replace(options, meal_enabled=False), self.now)
        self.model.configure(options, self.now)
        self.assertIsNone(self.step(1))
        self.assertEqual(self.state().state, "done")
        self.model.configure(replace(options, meal_minute=780), self.now)
        self.assertIsNone(self.step(1))
        self.assertFalse(self.model.pending)

    def test_old_preferences_round_trip_and_create_immutable_migration_backup(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            previous = {
                "version": 3, "quiet_mode": True, "work_mode": True, "break_minutes": 50, "rest_minutes": 7,
                "life_reminders": {
                    "water_enabled": True, "toilet_enabled": False, "water_minutes": 60, "toilet_minutes": 60,
                    "schedule_enabled": True, "start_minute": 1140, "end_minute": 360, "weekdays_only": True,
                    "private_toilet": True, "standard_window": True, "display_size": "compact",
                    "display_position": "pet",
                },
                "reminder_state": {"saved_at": 1800000000, "mute_until": 1800000300},
            }
            old_bytes = json.dumps(previous).encode("utf-8")
            path.write_bytes(old_bytes)
            loaded = load_preferences(path)
            self.assertFalse(any(getattr(loaded.life_reminders, kind+"_enabled") for kind in ("look_far", "move", *CALENDAR_KINDS)))
            self.assertIsNone(loaded.reminder_state.meal_calendar)
            save_preferences(path, loaded)
            current = json.loads(path.read_text(encoding="utf-8"))
            for name, value in previous["reminder_state"].items():
                self.assertEqual(current["reminder_state"][name], value)
            for name, value in previous["life_reminders"].items():
                self.assertEqual(current["life_reminders"][name], value)
            self.assertEqual(load_preferences(path), loaded)
            backup = path.with_name("settings.before-v3.12-backup.json")
            self.assertEqual(backup.read_bytes(), old_bytes)
            save_preferences(path, replace(loaded, life_reminders=replace(loaded.life_reminders, move_enabled=True)))
            self.assertEqual(backup.read_bytes(), old_bytes)
