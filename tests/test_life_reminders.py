from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from lulu_pet.life_reminders import ReminderOptions, ReminderSnapshot, ReminderScheduler


class ReminderSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.wall = 1_800_000_000
        self.local = datetime(2026, 10, 23, 12, 0)
        self.scheduler = ReminderScheduler(0, self.wall, ReminderOptions())

    def advance_to(self, now, **kwargs):
        result = None
        start = self.scheduler.last_tick
        while start < now:
            start = min(now, start + 30)
            event = self.scheduler.advance(start, self.wall+start, self.local, **kwargs)
            if event:
                result = event
        return result

    def test_defaults_are_independent_and_do_not_require_work_mode(self):
        self.assertEqual(self.scheduler.next_due("water"), 3600)
        self.assertEqual(self.scheduler.next_due("toilet"), 5400)
        self.assertIsNone(self.scheduler.next_due("rest"))
        self.assertEqual(self.advance_to(3600), ("water",))
        self.assertEqual(self.scheduler.next_due("toilet"), 5400)

    def test_whole_intervals_survive_a_monotonic_clock_precision_boundary(self):
        # Adding the interval crosses a power of two. The raw subtraction
        # can be a fraction of a nanosecond above or below 3000 seconds.
        for fraction in (.07, .08):
            with self.subTest(fraction=fraction):
                now = 1_048_073 + fraction
                model = ReminderScheduler(now, self.wall, ReminderOptions(), rest_enabled=True, rest_minutes=50)
                due = now + 3000
                self.assertEqual(model.next_due("rest"), due)
                self.assertEqual(model.remaining("rest", now), 3000)
                self.assertEqual(model.remaining("rest", now+1), 2999)
                self.assertAlmostEqual(model.remaining("rest", now+.125), 2999.875)
                self.assertGreater(model.remaining("rest", due-.000001), 0)
                self.assertEqual(model.remaining("rest", due), 0)
                self.assertEqual(model.next_due("rest"), due)

    def test_due_items_merge_but_each_response_is_independent(self):
        self.scheduler.configure(replace(ReminderOptions(), toilet_minutes=60), 0, rest_minutes=60, rest_enabled=True)
        self.assertEqual(self.advance_to(3600), ("water", "toilet", "rest"))
        self.assertTrue(self.scheduler.respond("water", "done", 3605))
        self.assertEqual(self.scheduler.pending, ("toilet", "rest"))
        self.assertEqual(self.scheduler.next_due("water"), 7205)
        self.assertTrue(self.scheduler.respond("toilet", "later", 3606))
        self.assertEqual(self.scheduler.next_due("toilet"), 4206)
        self.assertEqual(self.scheduler.pending, ("rest",))
        self.assertFalse(self.scheduler.respond("water", "done", 3607))

    def test_snooze_presets_keep_the_original_ten_minutes_and_add_five_and_fifteen(self):
        self.scheduler.configure(replace(ReminderOptions(), toilet_minutes=60), 0, rest_minutes=60, rest_enabled=True)
        self.advance_to(3600)
        self.assertTrue(self.scheduler.respond("water", "later5", 3605))
        self.assertEqual(self.scheduler.next_due("water"), 3905)
        self.assertTrue(self.scheduler.respond("toilet", "later15", 3606))
        self.assertEqual(self.scheduler.next_due("toilet"), 4506)
        self.assertTrue(self.scheduler.respond("rest", "later", 3607))
        self.assertEqual(self.scheduler.next_due("rest"), 4207)
        with self.assertRaises(ValueError):
            self.scheduler.respond("rest", "later1", 3608)

    def test_busy_postpones_display_not_deadlines(self):
        self.assertIsNone(self.advance_to(3630, blocked=True))
        self.assertEqual(self.scheduler.next_due("water"), 3600)
        self.assertEqual(self.advance_to(3633), ("water",))

    def test_timeout_does_not_immediately_repeat_or_claim_completion(self):
        self.advance_to(3600)
        self.scheduler.presented(3605)
        self.advance_to(3621)
        self.assertEqual(self.scheduler.pending, ())
        self.assertFalse(self.scheduler.respond("water", "done", 3622))
        self.assertEqual(self.scheduler.next_due("water"), 7200)
        self.assertIsNone(self.advance_to(3630))

    def test_global_cooldown_prevents_back_to_back_prompts(self):
        self.scheduler.configure(replace(ReminderOptions(), toilet_minutes=61), 0)
        self.advance_to(3600)
        self.scheduler.respond("water", "done", 3601)
        self.assertIsNone(self.advance_to(3660))
        self.assertEqual(self.advance_to(3721), ("toilet",))

    def test_pause_and_interval_edit_are_based_on_resume_not_old_pause_age(self):
        self.advance_to(100)
        self.advance_to(110, paused=True)
        self.advance_to(210, paused=True)
        self.scheduler.configure(replace(ReminderOptions(), water_minutes=75), 210)
        self.advance_to(310, paused=True)
        self.advance_to(311)
        self.assertEqual(self.scheduler.next_due("water"), 311+75*60)
        self.assertEqual(self.scheduler.next_due("toilet"), 5400+201)

    def test_sleep_gap_freezes_remaining_and_clears_stale_offer(self):
        self.advance_to(3600)
        before = self.scheduler.next_due("toilet")-3600
        self.assertIsNone(self.scheduler.advance(7200, self.wall+7200, self.local))
        self.assertEqual(self.scheduler.pending, ())
        self.assertEqual(self.scheduler.next_due("toilet")-7200, before)

    def test_restart_restores_remaining_without_catch_up_burst(self):
        self.advance_to(1000)
        snapshot = self.scheduler.snapshot(1000, self.wall+1000)
        restarted = ReminderScheduler(0, self.wall+10000, ReminderOptions(), snapshot)
        self.assertEqual(restarted.next_due("water"), 2600)
        self.assertIsNone(restarted.advance(1, self.wall+10001, self.local))

    def test_clock_rollback_resets_safely_and_keeps_finite_deadlines(self):
        snapshot = self.scheduler.snapshot(100, self.wall+100)
        restarted = ReminderScheduler(0, self.wall-3600, ReminderOptions(), snapshot)
        self.assertEqual(restarted.next_due("water"), 3600)

    def test_manual_done_only_resets_that_task(self):
        self.advance_to(120)
        self.scheduler.mark_done("water", 120)
        self.assertEqual(self.scheduler.next_due("water"), 3720)
        self.assertEqual(self.scheduler.next_due("toilet"), 5400)

    def test_manual_undo_restores_the_old_deadline_not_the_old_duration(self):
        clock = self.scheduler
        self.advance_to(120)
        self.assertTrue(clock.mark_done("water", 120, manual=True))
        self.assertEqual(clock.undoable(121), "water")
        self.assertFalse(clock.undo_manual("toilet", 122))
        self.assertTrue(clock.undo_manual("water", 123))
        self.assertEqual(clock.remaining("water", 123), 3477)
        self.assertEqual(clock.next_due("toilet"), 5400)
        self.assertIsNone(clock.undoable(123))
        self.assertFalse(clock.undo_manual("water", 123))

    def test_undo_never_overwrites_a_later_record_edit_or_dnd(self):
        clock = self.scheduler
        self.advance_to(120)
        clock.mark_done("water", 120, manual=True)
        clock.mark_done("toilet", 121, manual=True)
        self.assertFalse(clock.undo_manual("water", 125))
        self.assertIsNone(clock.undoable(131))
        self.assertFalse(clock.undo_manual("toilet", 131))
        clock.mark_done("water", 132, manual=True)
        clock.configure(replace(clock.options, water_minutes=10), 133)
        self.assertFalse(clock.undo_manual("water", 134))
        self.assertEqual(clock.next_due("water"), 733)
        clock.mark_done("water", 135, manual=True)
        clock.mute_until(self.wall+1800)
        self.assertFalse(clock.undo_manual("water", 136))
        self.assertIsNone(clock.undoable(136))
        self.assertEqual(clock.muted_until, self.wall+1800)

    def test_manual_undo_is_session_only_and_cannot_reopen_a_prompt(self):
        clock = self.scheduler
        self.advance_to(120)
        clock.mark_done("water", 120, manual=True)
        saved = clock.snapshot(121, self.wall+121)
        restored = ReminderScheduler(0, self.wall+122, clock.options, saved)
        self.assertIsNone(restored.undoable(1))
        self.assertAlmostEqual(restored.remaining("water", 1), 3597)
        clock.mark_done("water", 122)
        self.assertFalse(clock.undo_manual("water", 123))
        self.assertFalse(clock.pending)

    def test_dnd_expires_without_replaying_old_reminders(self):
        self.scheduler.mute_until(self.wall+4000)
        self.assertIsNone(self.advance_to(3990))
        self.assertIsNone(self.advance_to(4001))
        self.assertEqual(self.scheduler.next_due("water"), 7601)

    def test_dnd_today_ends_at_next_local_midnight(self):
        end = self.scheduler.mute_today(self.wall, self.local)
        self.assertEqual(end, self.wall+12*3600)

    def test_schedule_and_overnight_weekday_filter(self):
        options = ReminderOptions(schedule_enabled=True, start_minute=22*60, end_minute=6*60, weekdays_only=True)
        self.assertTrue(options.is_active(datetime(2026, 10, 24, 1)))
        self.assertFalse(options.is_active(datetime(2026, 10, 24, 23)))
        self.assertFalse(options.is_active(datetime(2026, 10, 23, 12)))

    def test_interval_forecast_matches_actual_continuous_ticks_across_gaps(self):
        friday = datetime(2026, 12, 25)
        for hour, minute, start, end, weekdays, length, expected, reset in (
                (17, 55, 540, 1080, True, 60, (3, 10, 0), True),
                (17, 0, 540, 1080, False, 60, (1, 10, 0), True),
                (16, 59, 540, 1080, False, 60, (0, 17, 59), False),
                (8, 30, 540, 1080, True, 60, (0, 10, 0), True),
                (23, 30, 1320, 360, True, 60, (1, 0, 30), False),
                (23, 30, 0, 0, True, 60, (3, 1, 0), True),
                (23, 30, 0, 0, False, 60, (1, 0, 30), False),
                (11, 55, 721, 720, False, 15, (0, 12, 16), True)):
            with self.subTest(hour=hour, start=start, end=end, weekdays=weekdays):
                local = friday.replace(hour=hour, minute=minute)
                options = ReminderOptions(schedule_enabled=True, weekdays_only=weekdays,
                                          start_minute=start, end_minute=end, water_minutes=length,
                                          toilet_enabled=False)
                model = ReminderScheduler(0, local.timestamp(), options)
                model.advance(0, local.timestamp(), local)
                before = model.snapshot(0, local.timestamp()), model.revision
                due, restarted = options.interval_forecast(local, model.remaining("water", 0), length*60)
                self.assertEqual((due, restarted), (friday + timedelta(days=expected[0], hours=expected[1],
                                                                       minutes=expected[2]), reset))
                self.assertEqual((model.snapshot(0, local.timestamp()), model.revision), before)
                for tick in range(30, 3*86400+30, 30):
                    current = local + timedelta(seconds=tick)
                    if model.advance(tick, current.timestamp(), current):
                        self.assertEqual(current, due)
                        self.assertEqual(model.pending, ("water",))
                        break
                else:
                    self.fail("forecast did not produce an offer")

    def test_short_schedule_keeps_a_live_snooze_but_cannot_fit_a_full_interval(self):
        options = ReminderOptions(schedule_enabled=True, start_minute=540, end_minute=570)
        local = datetime(2026, 12, 25, 9, 20)
        self.assertEqual(options.interval_forecast(local, 300, 3600), (local+timedelta(minutes=5), False))
        for interval in (1800, 3600):
            self.assertEqual(options.interval_forecast(local, 600, interval), (None, True))
        self.assertEqual(options.interval_forecast(local, 900, 300), (datetime(2026, 12, 26, 9, 5), True))

    def test_return_to_active_hours_starts_new_cycle(self):
        self.scheduler.configure(replace(ReminderOptions(), schedule_enabled=True), 0)
        self.scheduler.advance(1, self.wall+1, datetime(2026, 10, 23, 20))
        self.scheduler.advance(10000, self.wall+10000, datetime(2026, 10, 24, 9))
        self.assertEqual(self.scheduler.next_due("water"), 13600)
        self.assertEqual(self.scheduler.pending, ())

    def test_disabling_one_item_closes_only_its_pending_row(self):
        options = replace(ReminderOptions(), toilet_minutes=60)
        self.scheduler.configure(options, 0)
        self.advance_to(3600)
        self.scheduler.configure(replace(options, water_enabled=False), 3601)
        self.assertEqual(self.scheduler.pending, ("toilet",))
        self.assertIsNone(self.scheduler.next_due("water"))

    def test_snapshot_validation_rejects_invalid_values_and_defaults_old_data(self):
        self.assertEqual(ReminderSnapshot.from_dict(None), ReminderSnapshot())
        for value in (True, -1, float("nan"), "yesterday"):
            with self.assertRaises(ValueError):
                ReminderSnapshot.from_dict({"water_due": value})
        for value in (True, 0, 241, 1.5):
            with self.assertRaises(ValueError):
                ReminderOptions(water_minutes=value)

    def test_pending_offer_cannot_be_revived_after_display_timeout(self):
        self.advance_to(3600)
        self.assertFalse(self.scheduler.presented(3630))
        self.assertEqual(self.scheduler.pending, ())

    def test_same_settings_and_unmute_are_idempotent(self):
        self.advance_to(100)
        before, revision = self.scheduler.next_due("water"), self.scheduler.revision
        self.scheduler.configure(ReminderOptions(), 100)
        self.scheduler.mute_until(None)
        self.assertEqual(self.scheduler.next_due("water"), before)
        self.assertEqual(self.scheduler.revision, revision)

    def test_short_restart_deducts_only_elapsed_time_and_pause_snapshot_is_frozen(self):
        self.advance_to(100)
        snapshot = self.scheduler.snapshot(100, self.wall+100)
        restarted = ReminderScheduler(0, self.wall+110, ReminderOptions(), snapshot)
        self.assertEqual(restarted.next_due("water"), 3490)
        self.advance_to(110, paused=True)
        self.advance_to(210, paused=True)
        snapshot = self.scheduler.snapshot(210, self.wall+210)
        self.assertEqual(snapshot.water_due-snapshot.saved_at, 3490)

    def test_response_skip_does_not_touch_other_due_and_unknown_action_rejected(self):
        self.advance_to(3600)
        self.scheduler.respond("water", "skip", 3601)
        self.assertEqual(self.scheduler.next_due("water"), 7201)
        self.assertEqual(self.scheduler.next_due("toilet"), 5400)
        with self.assertRaises(ValueError):
            self.scheduler.respond("water", "other", 3602)
        self.assertFalse(self.scheduler.mark_done("unknown", 3602))

    def test_reenable_starts_new_interval_and_options_validate_all_fields(self):
        disabled = replace(ReminderOptions(), water_enabled=False)
        self.scheduler.configure(disabled, 100)
        self.assertIsNone(self.scheduler.remaining("water", 100))
        self.scheduler.configure(ReminderOptions(), 200)
        self.assertEqual(self.scheduler.remaining("water", 200), 3600)
        for options in ({"private_toilet": 1}, {"end_minute": -1}, {"weekdays_only": "yes"}):
            with self.assertRaises(ValueError):
                ReminderOptions.from_dict(options)
        for minutes in (True, -1, 181):
            with self.assertRaises(ValueError):
                self.scheduler.configure(ReminderOptions(), 0, rest_minutes=minutes)
        with self.assertRaises(ValueError):
            self.scheduler.configure(ReminderOptions(), 0, rest_enabled=1)
        with self.assertRaises(ValueError):
            self.scheduler.mute_until(float("inf"))

    def test_all_day_and_daytime_boundaries(self):
        options = ReminderOptions(schedule_enabled=True)
        self.assertTrue(options.is_active(datetime(2026, 10, 23, 9)))
        self.assertFalse(options.is_active(datetime(2026, 10, 23, 18)))
        self.assertTrue(replace(options, start_minute=0, end_minute=0).is_active(self.local))

    def test_wall_clock_change_does_not_extend_active_dnd(self):
        self.advance_to(30)
        self.scheduler.mute_until(self.wall+3630)
        self.scheduler.advance(60, self.wall-3540, self.local)
        self.assertEqual(self.scheduler.muted_until-(self.wall-3540), 3570)

    def test_quit_before_a_wall_clock_correction_preserves_remaining_mute_time(self):
        for jump in (-3600, 3600):
            with self.subTest(jump=jump):
                model = ReminderScheduler(0, self.wall, ReminderOptions())
                model.mute_until(self.wall+1800)
                wall = self.wall+jump+1
                saved = model.snapshot(1, wall)
                self.assertEqual(saved.mute_until-wall, 1799)
                self.assertEqual(model.muted_until, self.wall+1800)
                model.advance(1, wall, self.local)
                self.assertEqual(saved.mute_until, model.muted_until)

    def test_quit_before_the_wake_tick_matches_paused_and_muted_period_recovery(self):
        friday = datetime(2026, 12, 25, 17, 55)
        monday = datetime(2026, 12, 28, 9)
        options = ReminderOptions(water_minutes=1, schedule_enabled=True, weekdays_only=True)
        for paused in (False, True):
            for muted in (False, True):
                with self.subTest(paused=paused, muted=muted):
                    model = ReminderScheduler(0, friday.timestamp(), options)
                    if muted:
                        model.mute_until(friday.timestamp()+1800)
                    model.advance(0, friday.timestamp(), friday, paused=paused)
                    gap = monday.timestamp()-friday.timestamp()
                    before = model.snapshot(gap, monday.timestamp())
                    model.advance(gap, monday.timestamp(), monday, paused=paused)
                    after = model.snapshot(gap, monday.timestamp())
                    self.assertEqual(before, after)
                    self.assertIsNone(before.mute_until)
                    self.assertEqual(before.water_due, None if paused else monday.timestamp()+60)

    def test_restart_in_the_same_second_respects_the_exact_end_of_do_not_disturb(self):
        noon = datetime(2026, 12, 28, 12)
        slot = noon.timestamp()
        options = ReminderOptions(meal_enabled=True, meal_minute=720, work_end_enabled=True, work_end_minute=720)
        for offset in (-.025, 0, .025):
            with self.subTest(offset=offset):
                model = ReminderScheduler(0, slot-10, options)
                model.mute_until(slot+offset)
                model.advance(0, slot-10, noon-timedelta(seconds=10))
                revision = model.revision
                saved = model.snapshot(10.05, slot+.05)
                self.assertIsNone(saved.mute_until)
                self.assertEqual(model.revision, revision)
                self.assertIsNone(model.snapshot(0, slot-10).meal_calendar)
                reopened = ReminderScheduler(0, slot+.85, options, saved)
                due = reopened.advance(0, slot+.85, noon+timedelta(seconds=.85))
                self.assertEqual(due, ("meal", "work_end") if offset <= 0 else None)
                self.assertAlmostEqual(reopened.remaining("water", 0), 3599.2, places=5)

    def test_restart_after_clock_rollback_keeps_bounded_dnd_remaining(self):
        self.scheduler.mute_until(self.wall+3700)
        snapshot = self.scheduler.snapshot(100, self.wall+100)
        restarted = ReminderScheduler(0, self.wall-3500, ReminderOptions(), snapshot)
        self.assertEqual(restarted.muted_until-(self.wall-3500), 3600)

    def test_restart_preserves_ten_minute_snooze_for_short_intervals(self):
        options = ReminderOptions(water_minutes=1, toilet_minutes=1)
        self.scheduler.configure(options, 0, rest_minutes=1, rest_enabled=True)
        self.advance_to(60)
        for kind in ("water", "toilet", "rest"):
            self.assertTrue(self.scheduler.respond(kind, "later", 61))
        snapshot = self.scheduler.snapshot(62, self.wall+62)
        short = ReminderScheduler(0, self.wall+67, options, snapshot, rest_minutes=1, rest_enabled=True)
        long = ReminderScheduler(0, self.wall+10000, options, snapshot, rest_minutes=1, rest_enabled=True)
        for kind in ("water", "toilet", "rest"):
            self.assertEqual(short.remaining(kind, 0), 594)
            self.assertEqual(long.remaining(kind, 0), 599)

    def test_restart_preserves_five_and_fifteen_minute_snooze_without_clamping(self):
        options = ReminderOptions(water_minutes=1, toilet_minutes=1)
        self.scheduler.configure(options, 0, rest_minutes=1, rest_enabled=True)
        self.advance_to(60)
        self.assertTrue(self.scheduler.respond("water", "later5", 61))
        self.assertTrue(self.scheduler.respond("toilet", "later15", 61))
        self.assertTrue(self.scheduler.respond("rest", "later", 61))
        snapshot = self.scheduler.snapshot(62, self.wall+62)
        short = ReminderScheduler(0, self.wall+67, options, snapshot, rest_minutes=1, rest_enabled=True)
        long = ReminderScheduler(0, self.wall+10000, options, snapshot, rest_minutes=1, rest_enabled=True)
        self.assertEqual(short.remaining("water", 0), 294)
        self.assertEqual(short.remaining("toilet", 0), 894)
        self.assertEqual(short.remaining("rest", 0), 594)
        self.assertEqual(long.remaining("water", 0), 299)
        self.assertEqual(long.remaining("toilet", 0), 899)
        self.assertEqual(long.remaining("rest", 0), 599)

    def test_restart_from_outside_hours_starts_a_fresh_cycle(self):
        options = ReminderOptions(water_minutes=1, toilet_minutes=1, schedule_enabled=True)
        self.scheduler.configure(options, 0)
        self.scheduler.advance(30, self.wall+30, datetime(2026, 10, 23, 20))
        saved = self.scheduler.snapshot(30, self.wall+30)
        restarted = ReminderScheduler(0, self.wall+10000, options, saved)
        self.assertEqual(restarted.remaining("water", 0), 60)
        self.assertEqual(restarted.remaining("toilet", 0), 60)
        self.assertIsNone(restarted.advance(1, self.wall+10001, datetime(2026, 10, 24, 9)))

    def test_missing_all_outside_ticks_still_respects_the_active_window(self):
        friday = datetime(2026, 12, 25)
        workdays = ReminderOptions(schedule_enabled=True, weekdays_only=True)
        nights = replace(workdays, start_minute=22*60, end_minute=6*60)
        cases = (
            (workdays, friday.replace(hour=17, minute=55), friday+timedelta(days=3, hours=9), True),
            (workdays, friday.replace(hour=10), friday.replace(hour=15), False),
            (nights, friday.replace(hour=23), friday+timedelta(days=1, hours=4), False),
            (nights, friday.replace(hour=23), friday+timedelta(days=3, hours=22), True),
            (replace(workdays, start_minute=0, end_minute=0),
             friday.replace(hour=23), friday+timedelta(days=3, hours=7), True),
            (ReminderOptions(), friday.replace(hour=23), friday+timedelta(days=3, hours=7), False),
        )
        for options, start, end, restart in cases:
            for mode in ("sleep", "paused", "reopen", "wall"):
                with self.subTest(start=start, end=end, mode=mode):
                    wall = start.timestamp()
                    saved = ReminderSnapshot(saved_at=wall, water_due=wall+300, toilet_due=wall+2100)
                    model = ReminderScheduler(0, wall, options, saved)
                    model.advance(0, wall, start, paused=mode == "paused")
                    now = 0 if mode in ("reopen", "wall") else end.timestamp()-wall
                    if mode == "reopen":
                        model = ReminderScheduler(0, end.timestamp(), options, model.snapshot(0, wall))
                    self.assertIsNone(model.advance(now, end.timestamp(), end))
                    self.assertEqual(model.remaining("water", now), 3600 if restart else 300)
                    self.assertEqual(model.remaining("toilet", now), 5400 if restart else 2100)
                    model.advance(now+1, end.timestamp()+1, end+timedelta(seconds=1))
                    self.assertEqual(model.remaining("water", now+1), 3599 if restart else 299)

    def test_pause_across_outside_hours_also_restarts_the_cycle(self):
        self.scheduler.configure(ReminderOptions(water_minutes=1, schedule_enabled=True), 0)
        self.scheduler.advance(10, self.wall+10, datetime(2026, 10, 23, 17, 59), paused=True)
        self.scheduler.advance(20, self.wall+20, datetime(2026, 10, 23, 20), paused=True)
        self.scheduler.advance(30, self.wall+30, datetime(2026, 10, 24, 9))
        self.assertEqual(self.scheduler.remaining("water", 30), 60)

    def test_saving_before_the_first_wake_tick_matches_interval_recovery_without_issuing_prompts(self):
        day = datetime(2026, 12, 25)
        normal = ReminderOptions(schedule_enabled=True, weekdays_only=True, meal_enabled=True, meal_minute=540)
        night = replace(normal, start_minute=1320, end_minute=360)
        cases = (
            (normal, day.replace(hour=17, minute=55), day+timedelta(days=3, hours=9), True),
            (night, day.replace(hour=23, minute=20), day+timedelta(days=1, hours=3), False),
            (ReminderOptions(), day.replace(hour=17), day+timedelta(days=1, hours=12), False),
        )
        for options, start, end, fresh in cases:
            for monotonic_runs in (True, False):
                with self.subTest(start=start, end=end, monotonic_runs=monotonic_runs):
                    wall = start.timestamp()
                    resume = end.timestamp()
                    at = resume-wall if monotonic_runs else 0
                    seed = ReminderSnapshot(saved_at=wall, water_due=wall+300, toilet_due=wall+450, rest_due=wall+600)
                    model = ReminderScheduler(0, wall, options, seed, rest_enabled=True, rest_minutes=50)
                    model.advance(0, wall, start)
                    original_meal = model.snapshot(0, wall).meal_calendar
                    before = model.last_tick, model.last_wall, model.last_local, model.revision, model.offer_token
                    saved = model.snapshot(at, resume)
                    self.assertEqual(before, (model.last_tick, model.last_wall, model.last_local,
                                              model.revision, model.offer_token))
                    self.assertEqual(saved.meal_calendar, original_meal)
                    restarted = ReminderScheduler(0, resume+1, options, saved, rest_enabled=True, rest_minutes=50)
                    remaining = tuple(restarted.remaining(k, 0) for k in ("water", "toilet", "rest"))
                    self.assertEqual(remaining, (3599, 5399, 2999) if fresh else (299, 449, 599))
