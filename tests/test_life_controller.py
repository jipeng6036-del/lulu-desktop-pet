from dataclasses import replace
from datetime import datetime, timedelta
import time
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, Companion
from lulu_pet.life_controller import LifeReminderController, _countdown
from lulu_pet.life_reminders import ReminderOptions, ReminderScheduler
from lulu_pet.session_presence import SessionPresence


class CountdownTests(unittest.TestCase):
    def test_sleep_across_a_clock_precision_boundary_never_adds_a_display_second(self):
        before = 100 + 2**-33 - 2**-42
        after = 1_100_000 + 2**-32
        elapsed = after-before
        local = datetime(2026, 11, 3, 11)
        wall = local.timestamp()
        model = ReminderScheduler(before, wall, ReminderOptions(), rest_enabled=True, rest_minutes=50)
        model.advance(before, wall, local, paused=True)
        model.advance(after, wall+elapsed, local+timedelta(seconds=elapsed))
        deadline = model.next_due("rest")
        self.assertEqual(_countdown(model.remaining("rest", after)), "50:00")
        self.assertEqual(_countdown(model.remaining("rest", after-.000001)), "50:01")
        self.assertEqual(_countdown(model.remaining("rest", deadline-1e-8)), "00:01")
        self.assertEqual(_countdown(model.remaining("rest", deadline)), "00:00")
        self.assertEqual(model.next_due("rest"), deadline)


class LifeControllerTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def prepare(self):
        self.wall = 1800000000
        # Button callbacks sample the wall clock between controlled ticks.
        self.enterContext(patch("time.time", new=lambda: self.wall + time.monotonic()))
        if getattr(self.window, "life", None):
            self.window.life.close()
        self.window.preferences = replace(self.window.preferences, life_reminders=ReminderOptions(water_minutes=1, toilet_minutes=1))
        self.window.companion = Companion.new(0)
        self.window.life = LifeReminderController(self.window, 0, self.wall, SessionPresence(lambda: True))
        return self.window.life

    def tick(self, at):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=at), patch("lulu_pet.life_controller.time.monotonic", return_value=at):
            self.window.life.tick(at, self.wall+at, datetime(2026, 10, 23, 12))
        self.root.update_idletasks()

    def offer(self):
        life = self.prepare()
        self.tick(30)
        self.tick(60)
        self.tick(62)
        return life

    def test_pet_escape_collapses_light_snooze_then_dismisses_the_offer_without_quitting(self):
        life = self.offer()
        w = self.window
        self.assertFalse(life.prompt.standard)
        with patch("time.monotonic", return_value=63), patch.object(w, "close") as close:
            life.prompt.snooze_buttons["water"].invoke()
            w._on_escape(None)
            close.assert_not_called()
            self.assertIsNone(life.prompt.open_snooze)
            self.assertEqual(life.model.pending, ("water", "toilet"))
            self.assertTrue(life.prompt.visible)
            self.assertTrue(life.respond("toilet", "done", life.model.offer_token))
            w._on_escape(None)
            close.assert_not_called()
            self.assertTrue(life.away)
            self.assertFalse(life.model.pending)
            self.assertFalse(life.prompt.visible)

    def late_offer(self, minute, *, water=False, late=0):
        life = self.prepare()
        start = datetime(2026, 12, 28, 23, minute)-timedelta(minutes=1)
        self.wall = start.timestamp()
        life.model.last_wall = self.wall
        life.model.configure(ReminderOptions(water_enabled=water, water_minutes=1, toilet_enabled=False,
                                             meal_enabled=True, meal_minute=23*60+minute, standard_window=True), 0)
        for t in (0, 30, 59, 60+late, 62+late):
            life.tick(t, self.wall+t, start+timedelta(seconds=t))
            self.root.update()
        self.assertTrue(life.prompt.visible)
        return life

    def test_midnight_filters_calendar_choices_while_a_tray_snooze_still_defers_water(self):
        life = self.late_offer(58, water=True)
        prompt = life.prompt
        self.assertNotIn("meal", prompt.snooze_buttons)
        self.assertIn("water", prompt.snooze_buttons)
        with patch("time.monotonic", return_value=62.2):
            self.assertTrue(life.respond_all("later"))
        self.assertEqual(life.model.next_due("water"), 662.2)
        self.assertTrue(prompt.visible)
        self.assertEqual(life.model.pending, ("meal",))
        self.assertIn(("meal", "skip"), prompt.buttons)

    def test_no_op_unmute_during_clock_rollback_leaves_the_other_row_actionable(self):
        life = self.offer()
        with patch("time.monotonic", return_value=62.1):
            self.assertTrue(life.respond("toilet", "done", life.model.offer_token))
        with patch("time.monotonic", return_value=62.2), patch("time.time", return_value=self.wall+62.2-3600):
            life.set_mute(None)
            self.assertEqual(life.model.pending, ("water",))
            self.assertTrue(life.respond_all("later"))
            self.assertEqual(life.model.remaining("water", 62.2), 600)
            self.assertTrue(life.away)

    def test_dismissing_at_midnight_does_not_redraw_the_remaining_interval_row(self):
        life = self.late_offer(59, water=True, late=55)
        self.assertEqual(life.model.pending, ("water", "meal"))
        with patch("time.monotonic", return_value=120.05), patch.object(life.prompt, "show") as show:
            life.prompt.dismiss()
        show.assert_not_called()
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.model.pending)
        self.assertEqual(life.model.snapshot(120.05, self.wall+120.05).meal_calendar.state, "shown")

    def test_a_two_second_clock_correction_cannot_snooze_a_meal_into_tomorrow(self):
        life = self.late_offer(54, late=56)
        self.assertIn(("meal", "later5"), life.prompt.buttons)
        with patch("time.monotonic", return_value=118.1), patch("time.time", return_value=self.wall+120.1):
            self.assertFalse(life.respond("meal", "later5", life.model.offer_token))
            self.assertEqual(life.model.pending, ("meal",))
            self.assertNotIn(("meal", "later5"), life.prompt.buttons)
            self.assertTrue(life.respond("meal", "done", life.model.offer_token))

    def test_a_snooze_that_just_expired_never_records_skip_on_the_users_behalf(self):
        life = self.late_offer(54, late=55)
        prompt = life.prompt
        self.assertIn(("meal", "later5"), prompt.buttons)
        token = life.model.offer_token
        with patch("time.monotonic", return_value=120.01):
            self.assertFalse(life.respond("meal", "later5", token))
            self.assertEqual(life.model.pending, ("meal",))
            self.assertNotIn("meal", prompt.snooze_buttons)
            self.assertTrue(life.respond("meal", "done", token))
        self.assertEqual(life.model.snapshot(121, self.wall+121).meal_calendar.state, "done")

    def test_one_combined_window_and_independent_buttons(self):
        life = self.offer()
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("water", "toilet"))
        with patch("lulu_pet.life_controller.time.monotonic", return_value=62.1):
            life.prompt.buttons["water", "done"].invoke()
        self.assertEqual(life.model.pending, ("toilet",))
        self.assertEqual(life.model.next_due("water"), 122.1)
        self.assertIsNone(self.window.rest_window)

    def test_standard_prompt_uses_the_same_scheduler_and_close_is_skip(self):
        life = self.prepare()
        life.model.configure(replace(life.model.options, standard_window=True), 0)
        self.tick(30)
        self.tick(60)
        self.tick(62)
        self.assertTrue(life.prompt.standard)
        before = self.window.bond
        with patch("lulu_pet.life_controller.time.monotonic", return_value=63):
            life.prompt.dismiss()
        self.assertEqual(life.model.pending, ())
        self.assertFalse(life.away)
        self.assertEqual(self.window.bond, before)
        self.assertEqual(life.model.next_due("water"), 123)
        self.assertEqual(life.model.next_due("toilet"), 123)

    def test_closing_a_combined_reminder_does_not_redraw_or_reopen_its_remaining_rows(self):
        life = self.offer()
        with (patch("time.monotonic", return_value=63),
              patch.object(life.prompt, "show", side_effect=OSError("lost screen")) as show,
              patch.object(self.window, "_persist_preferences") as save):
            life.prompt.dismiss()
        show.assert_not_called()
        save.assert_called_once()
        self.assertEqual(life.model.pending, ())
        self.assertEqual(life.model.next_due("water"), 123)
        self.assertEqual(life.model.next_due("toilet"), 123)
        self.tick(66)
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.away)

    def noon_offer(self, *, expiry=False, movement=False):
        life = self.prepare()
        life.model.configure(replace(life.model.options, schedule_enabled=not expiry, end_minute=720,
                                     meal_enabled=True, meal_minute=720,
                                     move_enabled=movement, move_minutes=1), 0)
        self.origin = datetime(2026, 11, 30, 11, 58, 43 if expiry else 50)
        for at in (30, 60, 62):
            self.local_tick(at)
        self.assertTrue(life.prompt.visible)
        self.assertIn("toilet", life.model.pending)
        return life

    def local_tick(self, now):
        with patch("time.monotonic", return_value=now):
            self.window.life.tick(now, self.wall+now, self.origin+timedelta(seconds=now))
        self.root.update_idletasks()

    def confirmed_departure_with_rest_remaining(self):
        from lulu_pet.work_buddy import WorkBuddy

        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.work_buddy = WorkBuddy.new(0, 1)
        w.break_var.set(1)
        life = self.prepare()
        self.origin = datetime(2026, 11, 30, 11, 58, 50)
        self.wall = self.origin.timestamp()
        life.model.last_wall = self.wall
        life.model.configure(replace(life.model.options, water_enabled=False,
                                     meal_enabled=True, meal_minute=720), 0)
        for at in (0, 30, 60, 63):
            self.local_tick(at)
        self.assertTrue(life.prompt.visible)
        with patch("time.monotonic", return_value=63.1):
            life.prompt.buttons["toilet", "done"].invoke()
        self.assertTrue(life.requested_away)
        self.assertEqual(life.model.pending, ("rest",))
        return life

    def test_disabling_last_rest_row_from_menu_settles_before_deferred_meal(self):
        life = self.confirmed_departure_with_rest_remaining()
        token = life.model.offer_token
        self.local_tick(70)
        self.assertEqual(life.model.snapshot(70, self.wall+70).meal_calendar.state, "deferred")
        with patch("time.monotonic", return_value=71):
            self.window.reminders_menu.invoke("关闭提醒")
        self.assertFalse(life.model.pending)
        self.local_tick(71.1)
        self.assertTrue(life.away)
        self.assertFalse(life.offering)
        self.assertEqual(life.model.offer_token, token)

    def test_pausing_last_rest_row_from_menu_while_editing_honors_departure(self):
        life = self.confirmed_departure_with_rest_remaining()
        with patch("time.monotonic", return_value=64):
            life.open_panel()
            self.root.update()
            self.window._sync_break_menu()
            self.window.reminders_menu.invoke("暂停工作休息计时")
        self.assertTrue(self.window.rest_pause_var.get())
        self.assertFalse(life.model.pending)
        self.local_tick(64.1)
        self.assertTrue(life.away)
        self.assertFalse(life.offering)

    def test_interval_end_and_meal_at_noon_honor_an_already_confirmed_departure(self):
        life = self.noon_offer()
        old_token = life.model.offer_token
        with patch("time.monotonic", return_value=63):
            life.prompt.buttons["toilet", "done"].invoke()
        self.assertEqual(life.model.pending, ("water",))
        self.local_tick(70)
        self.assertTrue(life.away)
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.offering)
        self.assertNotEqual(self.window.companion.action, Action.WATER_OFFER)
        self.local_tick(70.1)
        self.assertEqual(life.model.pending, ())
        self.assertEqual(life.model.offer_token, old_token)
        self.assertEqual(life.model.snapshot(70.1, self.wall+70.1).meal_calendar.state, "skipped")

    def test_old_offer_expiry_and_meal_do_not_discard_a_requested_movement_break(self):
        from lulu_pet.rest_session import RestPhase

        life = self.noon_offer(expiry=True, movement=True)
        with patch("time.monotonic", return_value=63):
            life.prompt.buttons["move", "done"].invoke()
        self.assertEqual(life.model.expires_at, 77)
        self.local_tick(77)
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)
        self.assertFalse(self.window.rest_session.work_break)
        self.assertFalse(life.prompt.visible)
        self.local_tick(78)
        meal = life.model.snapshot(78, self.wall+78).meal_calendar
        self.assertEqual(meal.state, "deferred")
        self.assertEqual(meal.deadline, self.wall+77+life.model.presentation_grace_seconds)

    def test_calendar_waits_for_the_previous_cup_reply_and_preserves_its_original_deadline(self):
        life = self.noon_offer()
        token = life.model.offer_token
        with patch("time.monotonic", return_value=63):
            life.prompt.buttons["water", "done"].invoke()
        self.local_tick(70)
        self.assertEqual(self.window.companion.action, Action.WATER_THANKS)
        self.assertFalse(life.prompt.visible)
        self.local_tick(71)
        meal = life.model.snapshot(71, self.wall+71).meal_calendar
        self.assertEqual(meal.state, "deferred")
        self.assertEqual(meal.deadline, self.wall+70+life.model.presentation_grace_seconds)
        self.window.companion = Companion.new(75)
        self.local_tick(75)
        self.assertEqual(life.model.pending, ("meal",))
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.offer_token, token+1)
        self.assertEqual(life.model.presented_at, 75)
        self.assertFalse(life.respond("meal", "done", token))

    def test_ending_an_inactive_mute_preserves_the_remaining_row_and_confirmed_departure(self):
        life = self.offer()
        token = life.model.offer_token
        with patch("time.monotonic", return_value=63), patch("time.time", return_value=self.wall+63):
            life.respond("toilet", "done", token)
            life.set_mute(None)
            self.assertTrue(life.prompt.visible)
            self.assertTrue(life.offering)
            self.assertEqual(life.model.pending, ("water",))
            self.assertTrue(life.respond("water", "skip", token))
        self.assertTrue(life.away)

    def test_finishing_an_offer_keeps_pause_state_and_the_frozen_clock_together(self):
        life = self.offer()
        w = self.window
        with patch("time.monotonic", return_value=63), patch("time.time", return_value=self.wall+63):
            w.paused_var.set(True)
            w._toggle_paused()
        self.assertTrue(w.state.paused)
        self.assertEqual(w.paused_at, 63)
        self.assertTrue(w.paused_var.get())
        self.assertFalse(life.prompt.visible)
        remaining = life.model.remaining("water", 63)
        self.tick(98)
        self.assertEqual(life.model.remaining("water", 98), remaining)
        with patch("time.monotonic", return_value=99), patch("time.time", return_value=self.wall+99):
            w.paused_var.set(False)
            w._toggle_paused()
        self.assertFalse(w.state.paused)
        self.assertIsNone(w.paused_at)

    def test_manual_touch_cancels_offer_without_resetting_upcoming_cycles(self):
        life = self.offer()
        due = life.model.next_due("water")
        with patch("lulu_pet.pet_window.time.monotonic", return_value=62.2):
            self.window._on_press(self.event(96, 75))
            self.window._on_release(self.event(96, 75))
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.model.pending)
        self.assertEqual(life.model.next_due("water"), due)

    def test_quiet_and_lock_pause_and_hide_prompt(self):
        life = self.offer()
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.tick(63)
        self.assertFalse(life.prompt.visible)
        before = life.model.remaining("water", 63)
        self.tick(83)
        self.assertEqual(life.model.remaining("water", 83), before)
        self.window.state = replace(self.window.state, quiet_mode=False)
        life.presence = SessionPresence(lambda: False)
        self.tick(90)
        self.assertEqual(life.model.remaining("water", 90), before)

    def test_toilet_departure_waits_without_guessing_return(self):
        life = self.offer()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=62.1):
            life.respond("toilet", "done", life.model.offer_token)
            self.assertFalse(life.away)
            self.assertEqual(life.model.pending, ("water",))
            life.respond("water", "later", life.model.offer_token)
        self.assertTrue(life.away)
        self.assertFalse(life.model.pending)
        self.assertEqual(life.model.next_due("water"), 662.1)
        self.tick(65)
        remaining = life.model.remaining("water", 65)
        self.tick(90)
        self.assertEqual(life.model.remaining("water", 90), remaining)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=91):
            self.window._on_press(self.event(96, 75))
            self.window._on_release(self.event(96, 75))
        self.assertFalse(life.away)

    def test_toilet_waiting_reaches_nest_and_stays_until_explicit_return(self):
        from lulu_pet.movement import Point
        life = self.offer()
        self.root.geometry("+650+360")
        self.root.update_idletasks()
        self.window.home_position = Point(650, 360)
        self.window.nest_position = Point(420, 360)
        self.window.nest_enabled = True
        self.window.last_motion_at = 62.1
        with patch("lulu_pet.life_controller.time.monotonic", return_value=62.1):
            life.respond("toilet", "done", life.model.offer_token)
            life.respond("water", "skip", life.model.offer_token)
        before_bond = self.window.bond
        phases = set()
        for frame in range(300):
            now = 62.2 + frame/30
            with patch("time.monotonic", return_value=now), patch("time.time", return_value=self.wall+now):
                self.window._advance_state()
                self.root.after_cancel(self.window.state_job)
                self.window._advance_motion()
                self.root.after_cancel(self.window.motion_job)
                self.window._show_current_frame()
            self.root.update_idletasks()
            phases.add(self.window.nest_phase)
        self.assertTrue({"going", "resting"} <= phases)
        self.assertEqual(self.window.companion.action, Action.SLEEP)
        self.assertEqual(self.window.animator.sleep_family, "nest")
        self.assertIsNone(self.window.companion.sleep_until)
        self.assertTrue(life.away)
        self.assertEqual(self.window.bond, before_bond)
        with patch("time.monotonic", return_value=73):
            life.return_from_away()
        self.assertFalse(life.away)
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.assertIsNone(self.window.nest_phase)

    def test_stale_token_cannot_complete_new_offer(self):
        life = self.offer()
        before = life.model.pending
        self.assertFalse(life.respond("water", "done", life.model.offer_token-1))
        self.assertEqual(life.model.pending, before)

    def test_rest_item_reuses_countdown_without_losing_cup_close(self):
        from lulu_pet.work_buddy import WorkBuddy
        from lulu_pet.rest_session import RestPhase
        life = self.prepare()
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_buddy = WorkBuddy.new(0, 1)
        life.model.configure(replace(life.model.options, water_enabled=False, toilet_enabled=False), 0)
        self.tick(30)
        self.tick(60)
        self.tick(66)
        self.assertEqual(life.model.pending, ("rest",))
        with patch("lulu_pet.pet_window.time.monotonic", return_value=66.1), patch("lulu_pet.life_controller.time.monotonic", return_value=66.1):
            life.respond("rest", "done", life.model.offer_token)
        self.assertFalse(life.prompt.visible)
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)
        self.assertEqual(self.window.companion.action, Action.REST_START)
        self.assertEqual(self.window.rest_session.settle_after, 3.9)

    def test_mixed_move_and_work_rest_open_one_session_after_independent_choices(self):
        from lulu_pet.rest_session import RestPhase
        from lulu_pet.work_buddy import WorkBuddy

        life = self.prepare()
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_buddy = WorkBuddy.new(0, 1)
        life.model.configure(replace(life.model.options, toilet_enabled=False, move_enabled=True, move_minutes=1), 0)
        self.tick(30)
        self.tick(60)
        self.tick(62)
        self.assertEqual(life.model.pending, ("water", "rest", "move"))
        with patch("time.monotonic", return_value=62.2), patch.object(
                self.window, "_start_rest_now", new=Mock(wraps=self.window._start_rest_now)) as rest:
            life.prompt.buttons["rest", "done"].invoke()
            life.prompt.buttons["move", "done"].invoke()
            self.assertEqual(life.model.pending, ("water",))
            self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
            life.prompt.buttons["water", "later"].invoke()
            rest.assert_called_once_with()
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)
        self.assertAlmostEqual(life.model.next_due("water"), 662.2)

    def movement_with_snoozed_rest(self, *, reverse=False):
        from lulu_pet.rest_session import RestPhase
        from lulu_pet.work_buddy import WorkBuddy

        life = self.prepare()
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_buddy = WorkBuddy.new(0, 1)
        life.model.configure(replace(life.model.options, water_enabled=False, toilet_enabled=False,
                                     move_enabled=True, move_minutes=1), 0)
        self.tick(30)
        self.tick(60)
        self.tick(63)
        self.assertEqual(life.model.pending, ("rest", "move"))
        with patch("time.monotonic", return_value=63.2):
            replies = [("rest", "later"), ("move", "done")]
            for reply in reversed(replies) if reverse else replies:
                life.prompt.buttons[reply].invoke()
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)
        self.assertAlmostEqual(life.model.next_due("rest"), 663.2)
        return life

    def test_move_done_does_not_replace_work_rest_snooze(self):
        life = self.movement_with_snoozed_rest()
        with patch("time.monotonic", return_value=68.2):
            self.window.rest_window.buttons[1].invoke()
        self.assertAlmostEqual(life.model.next_due("rest"), 663.2)
        self.assertAlmostEqual(self.window.work_buddy.next_break_at, 663.2)

    def test_movement_expiry_preserves_and_presents_work_snooze(self):
        from lulu_pet.rest_session import RestPhase

        life = self.movement_with_snoozed_rest(reverse=True)
        w = self.window
        w.companion = Companion.new(70)
        for now in (80, 100, 120, 140, 160, 180, 183.2):
            self.tick(now)
            w._tick_rest(now)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertAlmostEqual(life.model.next_due("rest"), 663.2)
        self.assertAlmostEqual(w.work_buddy.next_break_at, 663.2)
        life.model.configure(replace(life.model.options, move_enabled=False), 184)
        w.companion = Companion.new(190)
        for now in range(190, 664, 20):
            self.tick(now)
        self.tick(663.1)
        self.assertEqual(life.model.pending, ())
        self.tick(663.3)
        self.assertEqual(life.model.pending, ("rest",))

    def test_calendar_only_card_acknowledgement_leaves_companion_idle(self):
        life = self.prepare()
        life.model.configure(replace(life.model.options, water_enabled=False, toilet_enabled=False,
                                     meal_enabled=True), 0)
        start = datetime(2026, 10, 23, 11, 59)
        for now in (30, 60):
            life.tick(now, self.wall+now, start+timedelta(seconds=now))
        self.root.update_idletasks()
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("meal",))
        self.assertIsNone(life.offer_action)
        self.assertEqual(self.window.companion.action, Action.NONE)
        with patch("time.monotonic", return_value=61):
            life.prompt.buttons["meal", "done"].invoke()
        self.assertFalse(life.prompt.visible)
        self.assertEqual(life.model.snapshot(61, self.wall+61).meal_calendar.state, "done")

    def test_calendar_card_waits_for_manual_interaction_menu_or_settings(self):
        start = datetime(2026, 10, 23, 11, 59)
        for interaction in ("manual", "menu", "settings"):
            with self.subTest(interaction=interaction):
                life = self.prepare()
                life.model.configure(replace(life.model.options, water_enabled=False, toilet_enabled=False,
                                             meal_enabled=True), 0)
                life.tick(30, self.wall+30, start+timedelta(seconds=30))
                if interaction == "manual":
                    life.on_manual_interaction(59)
                with patch.object(self.window.menu, "winfo_ismapped", return_value=interaction == "menu"), \
                        patch.object(self.window, "_settings_visible", return_value=interaction == "settings"):
                    life.tick(60, self.wall+60, start+timedelta(seconds=60))
                self.assertIsNone(life.prompt)
                self.assertEqual(life.model.snapshot(60, self.wall+60).meal_calendar.state, "deferred")
                release = 62
                life.tick(release, self.wall+release, start+timedelta(seconds=release))
                self.root.update_idletasks()
                self.assertTrue(life.prompt.visible)
                self.assertEqual(life.model.pending, ("meal",))

    def test_automatic_sleep_can_be_woken_for_reminder(self):
        from lulu_pet.companion import sleep, advance
        life = self.prepare()
        self.window.companion = sleep(self.window.companion, 0)
        self.tick(30)
        self.tick(60)
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.window.companion = advance(self.window.companion, 62)
        self.tick(64)
        self.assertTrue(life.prompt.visible)

    def test_panel_shows_wall_time_only_while_the_timer_is_running(self):
        life = self.prepare()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=10), \
             patch("lulu_pet.life_controller.time.monotonic", return_value=10), \
             patch("lulu_pet.life_controller.time.time", return_value=self.wall+10):
            life.open_panel()
        due = datetime.fromtimestamp(self.wall+60).strftime("%H:%M")
        self.assertEqual(life.panel.remaining["water"].get(), "00:50 · 约 " + due)
        self.window.state = replace(self.window.state, quiet_mode=True)
        life.refresh_panel(10, self.wall+10, datetime(2026, 10, 23, 12))
        self.assertEqual(life.panel.remaining["water"].get(), "00:50")

    def test_overview_uses_the_next_active_period_without_a_misleading_countdown(self):
        life = self.prepare()
        friday = datetime(2026, 12, 25)
        with patch("time.monotonic", return_value=0), patch("time.time", return_value=friday.timestamp()):
            life.open_panel()
        water = life.panel.remaining["water"]
        for local, start, end, weekdays, expected in (
                (friday.replace(hour=17, minute=55), 540, 1080, True, "下周一 · 约 10:00"),
                (friday.replace(hour=17), 540, 1080, False, "明天 · 约 10:00"),
                (friday.replace(hour=8), 540, 1080, True, "今天 · 约 10:00"),
                (friday.replace(hour=9), 540, 600, True, "间隔过长"),
                (friday.replace(hour=23, minute=30), 1320, 360, True, "60:00 · 明天 00:30"),
                (friday.replace(hour=23), 1320, 1320, True, "下周一 · 约 01:00")):
            with self.subTest(local=local, start=start, end=end):
                life.model.configure(replace(life.model.options, schedule_enabled=True, water_minutes=60,
                                             weekdays_only=weekdays, start_minute=start, end_minute=end), 0)
                life.refresh_panel(0, local.timestamp(), local)
                self.assertEqual(water.get(), expected)
        self.window.state = replace(self.window.state, paused=True)
        life.refresh_panel(0, local.timestamp(), local)
        self.assertEqual(water.get(), "60:00")

    def test_manual_done_shows_brief_confirmation_without_a_new_timer(self):
        life = self.prepare()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=10), \
             patch("lulu_pet.life_controller.time.monotonic", return_value=10), \
             patch("lulu_pet.life_controller.time.time", return_value=self.wall+10):
            life.open_panel()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=20), \
             patch("lulu_pet.life_controller.time.time", return_value=self.wall+20):
            life.manual_done("water")
        self.assertEqual(life.panel.status.get(), "已记录喝水")
        life.refresh_panel(26, self.wall+26, datetime(2026, 10, 23, 12))
        self.assertEqual(life.panel.status.get(), "设置已打开，计时继续，到期后暂缓展示")

    def test_panel_shows_dnd_instead_of_a_misleading_countdown(self):
        life = self.prepare()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=10), patch("lulu_pet.life_controller.time.time", return_value=self.wall+10):
            life.open_panel()
            life.set_mute(30)
        self.assertEqual(life.panel.remaining["water"].get(), "免打扰中")
        self.assertEqual(life.panel.remaining["toilet"].get(), "免打扰中")
        self.assertEqual(life.panel.remaining["rest"].get(), "关闭")
        with patch("lulu_pet.pet_window.time.monotonic", return_value=20), patch("lulu_pet.life_controller.time.time", return_value=self.wall+20):
            life.set_mute(None)
        self.assertEqual(life.model.next_due("water"), 80)

    def test_rest_interval_changed_during_global_pause_does_not_double_shift(self):
        from lulu_pet.work_buddy import WorkBuddy
        life = self.prepare()
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_buddy = WorkBuddy.new(0, 25)
        self.tick(30)
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=40):
            self.window._toggle_paused()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=70):
            life.apply_options(life.model.options, 75, 2)
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_paused()
        self.assertEqual(life.model.next_due("rest"), 100+75*60)
