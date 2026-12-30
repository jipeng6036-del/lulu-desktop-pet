"""Rest controls must retire the trip and preserve the user's reminder clock."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import test_desktop_window_v3 as desktop
from lulu_pet.companion import Action, advance, begin, sleep
from lulu_pet.life_reminders import ReminderScheduler
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.preferences import load_preferences
from lulu_pet.rest_session import RestPhase
from lulu_pet.session_presence import SessionPresence
from window_test_support import fail_call


class RestInterruptionTests(TestCase):
    tearDown = desktop.DesktopWindowV3Tests.tearDown

    def setUp(self):
        desktop.DesktopWindowV3Tests.setUp(self)
        w = self.window
        w.life.presence = SessionPresence(lambda: True)
        self.now = w.life.model.last_tick + 1
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        w.state = replace(w.state, work_mode=True)
        w.break_var.set(50)
        w._change_break_interval()
        w.life.tick(self.now)

    def local(self, paused):
        self.window.rest_pause_var.set(paused)
        self.window._toggle_rest_pause()
        self.window.life.tick(self.now)

    def global_pause(self, paused):
        self.window.paused_var.set(paused)
        self.window._toggle_paused()

    def dismiss_frozen_offer(self, elapsed, pause_reminders):
        w = self.window
        self.assertTrue(w.rest_session.invite(self.now))
        w.companion = begin(w.companion, Action.REST_OFFER, self.now)
        self.now += elapsed
        w._show_current_frame()
        self.global_pause(True)
        self.assertEqual(w.companion.action, Action.REST_OFFER)
        self.now += 30
        if pause_reminders:
            self.local(True)
        else:
            w.break_var.set(0)
            w._change_break_interval()
        self.assertTrue(w.state.paused)
        self.assertLessEqual(w.companion.started_at, w.paused_at)
        self.now += .1
        self.global_pause(False)
        self.assertLessEqual(w.companion.started_at, self.now+.01)
        self.assertLess(w.animator.exit_finishes_at, self.now+2)

    def test_turning_off_reminders_during_global_pause_keeps_the_frozen_cup_clock(self):
        self.dismiss_frozen_offer(.35, False)

    def test_suspending_a_visible_offer_under_global_pause_cannot_double_shift_it(self):
        self.dismiss_frozen_offer(2, True)

    def prepare_clock(self, local, *, schedule=False):
        w = self.window
        anchor = local.timestamp() - self.now
        self.enterContext(patch("time.time", new=lambda: anchor + self.now))
        w.life.model.configure(replace(w.life.model.options, schedule_enabled=schedule,
                                       toilet_enabled=False, water_enabled=False), self.now)
        w.life.tick(self.now)
        w.life.open_panel()
        self.root.update()
        w.life.model.align_rest_deadline(self.now+10)
        w.life.tick(self.now)
        return w.life.panel.remaining["rest"]

    def test_local_rest_pause_during_dnd_uses_a_new_cycle_on_unmute(self):
        w = self.window
        label = self.prepare_clock(datetime(2026, 12, 28, 12))
        w.life.set_mute(30)
        self.now += 20
        w.life.tick(self.now)
        self.local(True)
        self.assertEqual(label.get(), "免打扰中")
        self.assertTrue(w.life.panel.rest_paused)
        w.life.set_mute(None)
        self.assertEqual(label.get(), "暂停 · 50:00")
        self.local(False)
        self.assertEqual(w.life.model.remaining("rest", self.now), 3000)
        self.assertEqual(w.work_buddy.next_break_at, self.now+3000)

    def use_temp_preferences(self):
        self.window.settings_path = Path(self.enterContext(TemporaryDirectory())) / "lulu.json"

    def prepare_night(self):
        w = self.window
        self.wall = datetime(2026, 12, 25, 23, 58, 30).timestamp()
        self.enterContext(patch("time.time", new=lambda: self.wall))
        self.use_temp_preferences()
        options = replace(w.life.model.options, water_minutes=5, schedule_enabled=True, weekdays_only=True,
                          start_minute=1320, end_minute=360, toilet_enabled=False)
        w.life.model = ReminderScheduler(self.now, self.wall, options, rest_minutes=50, rest_enabled=True)
        w.life.tick(self.now)
        return w.life

    def test_manual_water_before_the_wake_tick_starts_one_countdown_at_the_click(self):
        life = self.prepare_night()
        self.now += 3600
        self.wall += 3600
        life.manual_done("water")
        saved = load_preferences(self.window.settings_path).reminder_state
        self.assertEqual(saved.water_due-self.wall, 300)
        life.tick(self.now)
        self.assertEqual(life.model.remaining("water", self.now), 300)
        self.assertEqual(life.model.remaining("rest", self.now), 3000)

    def test_undo_rest_record_restores_snooze_disk_focus_and_unsaved_fields(self):
        life = self.prepare_night()
        w = self.window
        life.model.align_rest_deadline(self.now+270)
        life.open_panel()
        self.root.update()
        panel = life.panel
        panel.water_minutes.set("45")
        button = panel.done_buttons["rest"]
        button.focus_force()
        self.root.update()
        button.invoke()
        self.root.update()
        undo = panel.undo_buttons["rest"]
        self.assertIs(self.root.focus_get(), undo)
        self.assertFalse(button.winfo_ismapped())
        self.assertEqual(life.model.remaining("rest", self.now), 3000)
        self.assertEqual(w.work_buddy.next_break_at, self.now+3000)
        undo.invoke()
        self.assertEqual(life.model.remaining("rest", self.now), 3000)
        self.now += 3
        self.wall += 3
        life.tick(self.now)
        undo.invoke()
        self.root.update()
        self.assertEqual(life.model.remaining("rest", self.now), 267)
        self.assertEqual(w.work_buddy.next_break_at, self.now+267)
        self.assertEqual(life.model.remaining("water", self.now), 297)
        self.assertEqual(panel.status.get(), "已恢复工作休息计时")
        self.assertIs(self.root.focus_get(), button)
        self.assertFalse(undo.winfo_ismapped())
        button.invoke()
        self.assertEqual(life.model.remaining("rest", self.now), 267)
        self.assertTrue(w.settings_window.dirty)
        self.assertEqual(panel.water_minutes.get(), "45")
        saved = load_preferences(w.settings_path)
        self.assertEqual(saved.reminder_state.rest_due, self.wall+267)
        self.assertEqual(saved.life_reminders.water_minutes, 5)

    def test_expired_undo_hands_back_focus_but_does_not_steal_it_from_another_field(self):
        life = self.prepare_night()
        life.open_panel()
        self.root.update()
        panel = life.panel
        for move_focus in (False, True):
            with self.subTest(move_focus=move_focus):
                button = panel.done_buttons["water"]
                button.focus_force()
                self.root.update()
                button.invoke()
                self.root.update()
                self.assertIs(self.root.focus_get(), panel.undo_buttons["water"])
                expected = panel.done_buttons["rest"] if move_focus else button
                if move_focus:
                    expected.focus_force()
                    self.root.update()
                self.now += 10
                self.wall += 10
                life.tick(self.now)
                self.root.update()
                self.assertIs(self.root.focus_get(), expected)
                self.assertFalse(panel.undo_buttons["water"].winfo_ismapped())
                panel.undo_buttons["water"].invoke()
                self.assertEqual(life.model.remaining("water", self.now), 290)

    def test_only_effective_records_are_available_while_muted_or_outside_the_shift(self):
        life = self.prepare_night()
        life.open_panel()
        self.root.update()
        panel = life.panel
        life.set_mute(30)
        old_due = life.model.next_due("water")
        self.assertIn("disabled", panel.done_buttons["water"].state())
        self.assertIn("disabled", panel.done_buttons["rest"].state())
        self.now += 30
        self.wall += 30
        life.manual_done("water")
        self.assertEqual(life.model.next_due("water"), old_due)
        self.assertIsNone(life.model.undoable(self.now))
        self.local(True)
        self.assertNotIn("disabled", panel.resume_rest_button.state())
        panel.resume_rest_button.invoke()
        self.assertFalse(self.window.rest_pause_var.get())
        self.assertIn("disabled", panel.done_buttons["rest"].state())
        life.set_mute(None)
        self.assertNotIn("disabled", panel.done_buttons["water"].state())
        self.now += 7*3600
        self.wall += 7*3600
        life.tick(self.now)
        self.assertIn("disabled", panel.done_buttons["water"].state())
        self.assertIn("disabled", panel.done_buttons["rest"].state())
        self.assertNotIn("disabled", panel.edit_buttons["water"].state())
        self.assertNotIn("disabled", panel.mute_buttons[30].state())

    def test_a_meal_coming_due_does_not_cancel_the_break_undo_or_double_click_guard(self):
        w = self.window
        self.prepare_clock(datetime(2026, 12, 28, 11, 59, 59, 750000))
        life = w.life
        life.model.configure(replace(life.model.options, meal_enabled=True, meal_minute=720), self.now)
        life.model.align_rest_deadline(self.now+265.25)
        life.manual_done("rest")
        self.now += .3
        life.tick(self.now)
        self.assertEqual(life.model.undoable(self.now), "rest")
        self.assertIn("disabled", life.panel.undo_buttons["rest"].state())
        self.now += .7
        life.tick(self.now)
        life.panel.undo_buttons["rest"].invoke()
        self.assertAlmostEqual(life.model.remaining("rest", self.now), 264.25)
        self.assertEqual(life.snapshot(self.now, life.model.last_wall).meal_calendar.state, "deferred")

    def test_disabling_a_just_restored_reminder_clears_the_confirmation(self):
        life = self.prepare_night()
        life.open_panel()
        self.root.update()
        life.manual_done("water")
        self.now += 1
        self.wall += 1
        life.manual_done("water", undo=True)
        self.assertEqual(life.panel.status.get(), "已恢复喝水计时")
        life.apply_options(replace(life.model.options, water_enabled=False), 50, self.window.rest_minutes)
        self.assertEqual(life.panel.remaining["water"].get(), "关闭")
        self.assertNotIn("已恢复", life.panel.status.get())

    def test_retry_with_an_unrelated_draft_preserves_the_break_undo(self):
        life = self.prepare_night()
        w = self.window
        life.model.align_rest_deadline(self.now+270)
        life.open_panel()
        self.root.update()
        panel = life.panel
        panel.water_minutes.set("37")
        with (patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "busy")),
              self.assertLogs("lulu_pet.pet_window", level="WARNING")):
            panel.done_buttons["rest"].invoke()
        self.now += 1
        self.wall += 1
        w.settings_window.apply_button.invoke()
        self.root.update()
        self.assertFalse(w.settings_window.unsaved)
        self.assertEqual(life.model.undoable(self.now), "rest")
        self.assertTrue(panel.undo_buttons["rest"].winfo_ismapped())
        panel.undo_buttons["rest"].invoke()
        saved = load_preferences(w.settings_path)
        self.assertEqual(saved.life_reminders.water_minutes, 37)
        self.assertEqual(saved.reminder_state.rest_due-self.wall, 269)

    def test_closing_time_between_press_and_release_cannot_record_or_undo(self):
        w = self.window
        self.prepare_clock(datetime(2026, 12, 28, 17, 59, 58), schedule=True)
        life = w.life
        life.manual_done("rest")
        due = life.model.next_due("rest")
        self.now += 2.01
        life.manual_done("rest", undo=True)
        self.assertEqual(life.model.next_due("rest"), due)
        self.assertIn("disabled", life.panel.done_buttons["rest"].state())
        self.assertIsNone(life.model.undoable(self.now))
        life.manual_done("rest")
        self.assertEqual(life.model.next_due("rest"), due)

    def test_resuming_a_local_break_before_the_wake_tick_preserves_exactly_one_pause(self):
        life = self.prepare_night()
        life.model.align_rest_deadline(self.now+270)
        self.local(True)
        self.now += 3600
        self.wall += 3600
        life.resume_rest()
        saved = load_preferences(self.window.settings_path).reminder_state
        self.assertEqual(saved.rest_due-self.wall, 270)
        life.tick(self.now)
        self.assertEqual(life.model.remaining("rest", self.now), 270)

    def test_local_pause_keeps_a_snoozed_rest_across_a_restart_in_the_same_shift(self):
        life = self.prepare_night()
        life.model.align_rest_deadline(self.now+31)
        self.now += 31
        self.wall += 31
        life.tick(self.now)
        self.assertIn("rest", life.model.pending)
        self.assertTrue(life.respond("rest", "later5", life.model.offer_token))
        self.now += 30
        self.wall += 30
        self.local(True)
        self.now += 120
        self.wall += 120
        self.window._persist_preferences()
        saved = load_preferences(self.window.settings_path)
        self.assertEqual(saved.reminder_state.rest_due, self.wall+270)
        reopened = ReminderScheduler(0, self.wall+1, saved.life_reminders, saved.reminder_state,
                                     rest_minutes=50, rest_enabled=True)
        self.assertEqual(reopened.remaining("rest", 0), 269)
        self.assertIsNone(life.model.next_due("rest"))
        self.assertTrue(self.window.rest_pause_var.get())

    def test_mute_created_after_a_wall_clock_jump_uses_the_new_clock_once(self):
        life = self.prepare_night()
        local = datetime(2026, 12, 28, 10)
        self.wall = local.timestamp()
        self.now += 1
        life.set_mute(30)
        self.assertEqual(life.model.muted_until, self.wall+1800)
        self.wall += 3601
        self.now += 1
        life.set_mute("today")
        self.assertEqual(life.model.muted_until, datetime(2026, 12, 29).timestamp())

    def test_reply_before_the_first_wake_tick_cannot_snooze_an_old_prompt(self):
        life = self.prepare_night()
        life.model.align_rest_deadline(self.now+31)
        self.now += 31
        self.wall += 31
        life.tick(self.now)
        self.assertEqual(life.model.pending, ("rest",))
        token = life.model.offer_token
        self.now += 1
        self.wall += 3601
        self.assertFalse(life.respond_all("later"))
        self.assertEqual(life.model.pending, ())
        self.assertFalse(life.offering)
        self.assertFalse(life.respond("rest", "done", token))
        self.assertEqual(life.model.remaining("rest", self.now), 3000)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)

    def test_disabling_a_presented_work_break_keeps_the_coincident_meal(self):
        life = self.prepare_night()
        life.model.configure(replace(life.model.options, meal_enabled=True, meal_minute=1439, meal_days=(4,)),
                             self.now)
        life.model.align_rest_deadline(self.now+80)
        self.now += 30
        self.wall += 30
        life.model.advance(self.now, self.wall, datetime.fromtimestamp(self.wall), blocked=True)
        for seconds in (50, 6):
            self.now += seconds
            self.wall += seconds
            life.tick(self.now)
        self.assertEqual(life.model.pending, ("rest", "meal"))
        self.assertTrue(life.prompt.visible)
        end = life.model.expires_at
        life.open_panel(edit_rest=True)
        life.apply_options(life.model.options, 0, self.window.rest_minutes)
        self.now += .1
        self.wall += .1
        life.tick(self.now)
        self.window.settings_window.close()
        self.now += .1
        self.wall += .1
        life.tick(self.now)
        self.assertEqual(life.model.pending, ("meal",))
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.expires_at, end)

    def test_midnight_reply_keeps_the_night_shift_break_but_retires_yesterdays_meal(self):
        life = self.prepare_night()
        life.model.configure(replace(life.model.options, meal_enabled=True, meal_minute=1439, meal_days=(4,)),
                             self.now)
        life.model.align_rest_deadline(self.now+80)
        self.now += 30
        self.wall += 30
        life.model.advance(self.now, self.wall, datetime.fromtimestamp(self.wall), blocked=True)
        for seconds in (50, 6):
            self.now += seconds
            self.wall += seconds
            life.tick(self.now)
        self.assertEqual(life.model.pending, ("rest", "meal"))
        self.assertTrue(life.prompt.visible)
        self.now += 4.1
        self.wall += 4.1
        self.assertFalse(life.respond("meal", "done", life.model.offer_token))
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("rest",))
        self.assertTrue(life.respond_all("later"))
        self.assertEqual(life.model.remaining("rest", self.now), 600)
        self.assertFalse(life.prompt.visible)
        self.assertNotEqual(life.snapshot(self.now, self.wall).meal_calendar.state, "done")

    def test_edit_after_a_time_jump_uses_the_current_day_for_calendar_changes(self):
        life = self.prepare_night()
        options = replace(life.model.options, meal_enabled=True, meal_minute=1439, meal_days=(4,))
        life.model.configure(options, self.now)
        self.now += 30
        self.wall += 30
        life.tick(self.now)
        self.assertIn("meal", life.model.pending)
        self.assertTrue(life.respond("meal", "done", life.model.offer_token))
        self.now += 1
        self.wall += 3601
        life.apply_options(replace(options, water_minutes=8), 50, self.window.rest_minutes)
        self.assertEqual(life.model.last_local, datetime.fromtimestamp(self.wall))
        self.assertEqual(life.model.remaining("water", self.now), 480)
        self.assertEqual(life.model.remaining("rest", self.now), 2970)
        life.tick(self.now)
        self.assertEqual(life.model.remaining("water", self.now), 480)
        self.assertEqual(life.model.remaining("rest", self.now), 2970)

    def test_saving_an_outside_schedule_drops_the_old_deadline_immediately(self):
        w = self.window
        self.prepare_clock(datetime(2026, 12, 28, 20))
        self.use_temp_preferences()
        w.life.apply_options(replace(w.life.model.options, schedule_enabled=True), 50, w.rest_minutes)
        saved = load_preferences(w.settings_path)
        self.assertTrue(saved.life_reminders.schedule_enabled)
        self.assertIsNone(saved.reminder_state.rest_due)
        restarted = ReminderScheduler(100, datetime(2026, 12, 29, 10).timestamp(),
                                      saved.life_reminders, saved.reminder_state, rest_minutes=50, rest_enabled=True)
        self.assertEqual(restarted.remaining("rest", 100), 3000)

    def test_closing_time_is_saved_without_waiting_for_the_next_checkpoint(self):
        w = self.window
        self.prepare_clock(datetime(2026, 12, 28, 17, 59, 58), schedule=True)
        self.use_temp_preferences()
        w.life.persist(self.now)
        self.assertIsNotNone(load_preferences(w.settings_path).reminder_state.rest_due)
        self.now += 3
        w.life.tick(self.now)
        self.assertIsNone(load_preferences(w.settings_path).reminder_state.rest_due)
        with patch.object(w, "_persist_preferences") as save:
            self.now += .1
            w.life.tick(self.now)
            save.assert_not_called()

    def test_a_locally_paused_break_cannot_keep_fridays_last_seconds_after_a_weekend_sleep(self):
        w = self.window
        friday = datetime(2026, 12, 25, 17, 55)
        label = self.prepare_clock(friday, schedule=True)
        self.local(True)
        self.assertEqual(label.get(), "暂停 · 00:10")
        self.now += datetime(2026, 12, 28, 9).timestamp() - friday.timestamp()
        w.life.tick(self.now)
        self.assertEqual(label.get(), "暂停 · 50:00")
        self.local(False)
        self.assertEqual(w.life.model.remaining("rest", self.now), 3000)
        self.assertEqual(w.work_buddy.next_break_at, self.now+3000)

    def test_entering_dnd_while_rest_is_locally_paused_also_clears_old_progress(self):
        w = self.window
        label = self.prepare_clock(datetime(2026, 12, 28, 12))
        self.local(True)
        self.assertEqual(label.get(), "暂停 · 00:10")
        w.life.set_mute(30)
        self.now += 1801
        w.life.tick(self.now)
        self.assertEqual(label.get(), "暂停 · 50:00")
        w.life.resume_rest()
        self.assertEqual(w.life.model.remaining("rest", self.now), 3000)

    def test_local_pause_on_either_side_of_closing_time_uses_the_next_work_period(self):
        w = self.window
        label = self.prepare_clock(datetime(2026, 12, 28, 17, 59, 50), schedule=True)
        for before in (True, False):
            with self.subTest(before=before):
                w.life.model.align_rest_deadline(self.now+10)
                if before:
                    self.local(True)
                self.now += 20
                w.life.tick(self.now)
                if not before:
                    self.local(True)
                self.assertIn("时段外", label.get())
                self.now += 15*3600
                w.life.tick(self.now)
                self.assertEqual(label.get(), "暂停 · 50:00")
                self.local(False)
                self.assertEqual(w.life.model.remaining("rest", self.now), 3000)
                self.now += 9*3600-20
                w.life.tick(self.now)

    def test_globally_frozen_rows_do_not_promise_an_overdue_or_discarded_interval(self):
        w = self.window
        label = self.prepare_clock(datetime(2026, 12, 28, 17, 59, 30), schedule=True)
        self.now += 11
        w.life.tick(self.now)
        self.assertEqual(label.get(), "已到时间")
        self.global_pause(True)
        self.assertEqual(label.get(), "00:00")
        self.now += 20
        w.life.tick(self.now)
        self.assertEqual(label.get(), "时段外")
        self.now += 15*3600
        w.life.tick(self.now)
        self.assertEqual(label.get(), "50:00")
        self.global_pause(False)
        self.assertTrue(label.get().startswith("50:00 · "))

    def begin_walk(self):
        w = self.window
        w.nest_enabled = True
        w.nest_position = Point(170, 180)
        w._start_rest_now()
        self.now += 3.2
        w._tick_rest(self.now)
        self.assertEqual(w.nest_phase, "going")
        self.assertTrue(w.nap_after_return)
        self.assertNotEqual(w.return_target, w.home_position)

    def test_end_during_walk_never_sends_lulu_to_sleep(self):
        w = self.window
        self.begin_walk()
        w.rest_window.buttons[1].invoke()
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertFalse(w.nap_after_return)
        self.assertIsNone(w.nest_phase)
        self.assertIsNone(w.return_target)
        self.assertNotEqual(w.companion.action, Action.SLEEP)

    def test_escape_during_a_rest_trip_ends_the_break_and_brings_lulu_home(self):
        w = self.window
        home = w.home_position
        self.begin_walk()
        for _ in range(8):
            self.now += .05
            w._advance_motion()
            self.root.after_cancel(w.motion_job)
            self.root.update_idletasks()
        self.assertNotEqual(w.root.winfo_x(), home.x)
        self.assertTrue(w.rest_window.visible)
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertFalse(w.nap_after_return)
        self.assertEqual(w.nest_phase, "returning")
        self.assertEqual(w.return_target, home)
        self.assertFalse(w.rest_window.visible)

    def test_one_escape_press_ends_a_visible_break_without_quitting_even_when_held(self):
        w = self.window
        w._start_rest_now()
        self.root.focus_force()
        self.root.update()
        self.assertTrue(w.rest_window.visible)
        with patch.object(w, "close") as close:
            for _ in range(3):
                self.root.event_generate("<KeyPress-Escape>")
                self.root.update()
            close.assert_not_called()
            self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
            self.assertFalse(w.rest_window.visible)
            self.root.event_generate("<KeyRelease-Escape>")
            self.root.event_generate("<KeyPress-Escape>")
            self.root.event_generate("<KeyRelease-Escape>")
            close.assert_called_once_with()

    def test_escape_ends_a_locally_paused_break_and_restarts_the_work_timer(self):
        w = self.window
        w._start_rest_now()
        self.now += 8
        w._on_rest_choice("pause")
        self.assertTrue(w.rest_pause_var.get())
        self.now += 30
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.assertFalse(w.rest_pause_var.get())
        self.assertIsNone(w.rest_session.suspended_at)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertEqual(w.life.model.next_due("rest"), self.now+3000)

    def test_escape_on_a_paused_movement_break_does_not_resume_a_paused_work_reminder(self):
        w = self.window
        self.local(True)
        w._start_rest_now(work_break=False)
        w._on_rest_choice("pause")
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.assertTrue(w.rest_pause_var.get())
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertIsNone(w.life.model.next_due("rest"))

    def test_escape_cancels_the_cup_or_gift_before_ending_a_suspended_break(self):
        w = self.window
        w._start_rest_now()
        w._on_rest_choice("pause")
        remaining = w.rest_session.remaining(self.now)
        for start, expected in ((w._start_cup_story, Action.CUP_ENTER),
                                (w._start_gift_story, Action.GIFT_INVITE)):
            start()
            self.assertEqual(w.companion.action, expected)
            self.assertTrue(w.rest_window.visible)
            self.now += .2
            with patch.object(w, "close") as close:
                w._on_escape(None)
                close.assert_not_called()
            self.assertEqual(w.companion.action, Action.NONE)
            self.assertFalse(w.story_manual)
            self.assertTrue(w.rest_pause_var.get())
            self.assertEqual(w.rest_session.phase, RestPhase.RESTING)
            self.assertEqual(w.rest_session.remaining(self.now), remaining)
        w._on_escape(None)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertFalse(w.rest_pause_var.get())

    def test_escape_retires_a_gift_queued_during_wake_but_keeps_the_countdown(self):
        w = self.window
        w._start_rest_now()
        self.tick_state(4)
        self.assertEqual(w.companion.action, Action.SLEEP)
        deadline = w.rest_session.rest_until
        w._start_gift_story()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.companion.wake_into, Action.GIFT_INVITE)
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.assertEqual(w.companion.wake_into, Action.NONE)
        self.assertEqual(w.rest_session.rest_until, deadline)
        self.assertTrue(w.rest_window.visible)
        self.tick_state(4)
        self.assertIsNone(w.fetch_game)

    def test_expiry_during_walk_turns_back_towards_home(self):
        w = self.window
        self.begin_walk()
        home = w.home_position
        for _ in range(8):
            self.now += .07
            w._advance_motion()
            self.root.after_cancel(w.motion_job)
            self.root.update_idletasks()
        self.assertNotEqual(w.root.winfo_x(), home.x)
        self.now = w.rest_session.rest_until
        w._tick_rest(self.now)
        self.assertFalse(w.nap_after_return)
        self.assertEqual(w.return_target, home)
        self.assertEqual(w.nest_phase, "returning")
        for _ in range(200):
            self.now += .05
            w._advance_motion()
            self.root.after_cancel(w.motion_job)
            if w.nest_phase is None:
                break
        self.assertIsNone(w.nest_phase)
        self.assertIsNone(w.return_target)
        self.assertNotEqual(w.companion.action, Action.SLEEP)

    def test_end_while_waking_retires_queued_stretch(self):
        w = self.window
        w.companion = sleep(w.companion, self.now-10)
        w._start_rest_now()
        self.assertEqual(w.companion.wake_into, Action.REST_STRETCH)
        self.now += .2
        w._on_rest_choice("end")
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.companion.wake_into, Action.NONE)
        self.assertEqual(advance(w.companion, self.now+3).action, Action.WAVE)

    def test_quiet_manual_break_restarts_one_interval_on_thaw(self):
        w = self.window
        w.quiet_var.set(True)
        w._toggle_quiet()
        self.now += 990
        w._start_rest_now()
        self.assertEqual(w.life.model.remaining("rest", self.now), 3000)
        self.now += 8
        w._on_rest_choice("end")
        self.now += 28
        w.quiet_var.set(False)
        w._toggle_quiet()
        self.assertEqual(w.life.model.remaining("rest", self.now), 3000)
        self.assertEqual(w.work_buddy.next_break_at, self.now+3000)

    def test_local_pause_inside_global_pause_retains_time_left(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now + 300)
        self.global_pause(True)
        self.now += 15
        self.local(True)
        self.assertIsNone(w.life.model.next_due("rest"))
        self.now += 25
        self.local(False)
        self.assertEqual(w.life.model.remaining("rest", self.now), 300)
        self.now += 12
        self.global_pause(False)
        self.assertEqual(w.work_buddy.next_break_at, self.now+300)

    def test_local_pause_bracketing_quiet_mode_preserves_progress(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now+300)
        w.life.tick(self.now)
        self.local(True)
        self.now += 10
        w.quiet_var.set(True)
        w._toggle_quiet()
        self.now += 35
        self.local(False)
        self.now += 8
        w.quiet_var.set(False)
        w._toggle_quiet()
        self.assertEqual(w.life.model.remaining("rest", self.now), 300)

    def test_changed_interval_replaces_the_frozen_progress(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now+300)
        w.life.tick(self.now)
        self.local(True)
        self.global_pause(True)
        self.now += 10
        w._apply_rest_settings(25, 3)
        self.local(False)
        self.now += 12
        self.global_pause(False)
        self.assertEqual(w.life.model.remaining("rest", self.now), 1500)

    def test_restarting_work_during_local_pause_starts_one_fresh_interval(self):
        w = self.window
        for minutes in (50, 25):
            with self.subTest(minutes=minutes):
                w.life.model.align_rest_deadline(self.now+300)
                self.local(True)
                for _ in range(29):
                    self.now += 20
                    w.life.tick(self.now)
                self.now += 10
                w.work_var.set(False)
                w._toggle_work()
                w._apply_rest_settings(minutes, 2)
                self.now += 10
                w.work_var.set(True)
                w._toggle_work()
                self.now += 20
                self.local(False)
                self.assertEqual(w.life.model.remaining("rest", self.now), minutes*60)
                self.assertEqual(w.work_buddy.next_break_at, self.now+minutes*60)

    def tick_state(self, seconds):
        self.now += seconds
        self.window.next_display_check = self.now+10
        self.window._advance_state()
        self.root.after_cancel(self.window.state_job)

    def test_full_break_is_not_time_apart(self):
        w = self.window
        w.state = replace(w.state, work_mode=False)
        w.rest_minutes = 5
        w._start_rest_now()
        self.tick_state(4)
        self.assertEqual(w.companion.action, Action.SLEEP)
        self.tick_state(296)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.tick_state(1.7)
        self.tick_state(1.7)
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertIsNone(w.chase_origin)
        self.assertLess(self.now-w.state.last_interaction_at, 5)

    def test_paused_rest_does_not_turn_into_neglect_or_chase(self):
        w = self.window
        w.state = replace(w.state, work_mode=False)
        w._start_rest_now()
        self.tick_state(1)
        self.local(True)
        remaining = w.rest_session.remaining(self.now)
        self.tick_state(4)
        for delta in (180, 130):
            self.tick_state(delta)
            self.assertEqual(w.state.mood, PetMood.IDLE)
            self.assertEqual(w.rest_session.remaining(self.now), remaining)
            self.assertIsNone(w.chase_origin)
        w._on_rest_choice("end")
        self.tick_state(1)
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertLessEqual(self.now-w.state.last_interaction_at, 1)

    def test_overview_resumes_only_the_local_clock_without_touching_the_draft(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now+300)
        self.local(True)
        self.now += 15
        self.global_pause(True)
        w.life.open_panel()
        self.root.update()
        p = w.life.panel
        p.water_minutes.set("45")
        self.assertEqual(p.remaining["rest"].get(), "暂停 · 05:00")
        self.assertFalse(p.done_buttons["rest"].winfo_ismapped())
        self.assertTrue(p.resume_rest_button.winfo_ismapped())
        p.resume_rest_button.focus_force()
        self.root.update()
        p.resume_rest_button.invoke()
        self.root.update()
        self.assertFalse(w.rest_pause_var.get())
        self.assertTrue(w.state.paused)
        self.assertEqual(p.remaining["rest"].get(), "05:00")
        self.assertTrue(p.done_buttons["rest"].winfo_ismapped())
        self.assertIs(p.window.focus_get(), p.done_buttons["rest"])
        self.assertEqual(p.done_buttons["rest"].cget("text"), "已恢复")
        p.done_buttons["rest"].invoke()
        self.assertEqual(w.life.model.remaining("rest", self.now), 300)
        self.assertTrue(w.settings_window.dirty)
        self.assertEqual(p.water_minutes.get(), "45")
        self.now += 10
        self.global_pause(False)
        self.assertEqual(w.life.model.next_due("rest"), self.now+300)
        self.assertEqual(w.life.model.options.water_minutes, 60)
        self.assertEqual(p.done_buttons["rest"].cget("text"), "已休息过")
        p.done_buttons["rest"].invoke()
        self.assertEqual(w.life.model.next_due("rest"), self.now+3000)

    def test_nonzero_fractional_seconds_do_not_show_a_zero_countdown(self):
        w = self.window
        w.life.open_panel()
        self.root.update()
        w.life.model.align_rest_deadline(self.now+.3)
        w.life.refresh_panel(self.now)
        self.assertTrue(w.life.panel.remaining["rest"].get().startswith("00:01"))
        w.life.refresh_panel(self.now+.4)
        self.assertEqual(w.life.panel.remaining["rest"].get(), "已到时间")

    def test_pausing_a_finished_break_never_blocks_other_reminders(self):
        w = self.window
        w._start_rest_now()
        w._open_settings("reminders")
        w.companion = advance(w.companion, self.now+10)
        self.now += 125
        w._tick_rest(self.now)
        self.assertEqual(w.rest_session.phase, RestPhase.FINISH)
        self.local(True)
        w.settings_window.close()
        self.tick_state(.1)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
        self.assertTrue(w.rest_pause_var.get())
        self.assertIsNone(w.life.model.next_due("rest"))
        w.life.model.configure(replace(w.life.model.options, water_minutes=1), self.now)
        for _ in range(4):
            self.tick_state(20)
        self.assertIn("water", w.life.model.pending)

    def test_expired_session_cannot_be_frozen_on_the_last_frame(self):
        w = self.window
        w._start_rest_now()
        deadline = w.rest_session.rest_until
        self.now = deadline
        w._on_rest_choice("pause")
        self.assertIsNone(w.rest_session.suspended_at)
        self.assertFalse(w.rest_pause_var.get())
        self.tick_state(.1)
        self.tick_state(.2)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)

    def test_movement_timer_and_paused_work_reminder_are_independent(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now+300)
        self.local(True)
        w.life.model.configure(replace(w.life.model.options, move_enabled=True, move_minutes=1), self.now)
        for _ in range(3):
            self.tick_state(20)
        self.assertIn("move", w.life.model.pending)
        self.assertTrue(w.life.respond("move", "done", w.life.model.offer_token))
        self.assertEqual(w.rest_session.phase, RestPhase.RESTING)
        self.assertFalse(w.rest_session.work_break)
        self.assertTrue(w.rest_pause_var.get())
        self.assertIsNone(w.rest_session.suspended_at)
        self.now += 8
        w._on_rest_choice("pause")
        remaining = w.rest_session.remaining(self.now)
        self.now += 17
        w._on_rest_choice("resume")
        self.assertEqual(w.rest_session.remaining(self.now), remaining)
        self.assertTrue(w.rest_pause_var.get())
        self.now += 6
        w._on_rest_choice("end")
        self.assertTrue(w.rest_pause_var.get())
        self.assertIsNone(w.life.model.next_due("rest"))
        self.local(False)
        self.assertEqual(w.life.model.remaining("rest", self.now), 300)

    def test_pausing_move_on_its_own_card_does_not_delay_work(self):
        w = self.window
        w.life.model.align_rest_deadline(self.now+300)
        w._start_rest_now(work_break=False)
        w._on_rest_choice("pause")
        self.assertFalse(w.rest_pause_var.get())
        self.now += 24
        self.assertEqual(w.life.model.remaining("rest", self.now), 276)
        w._on_rest_choice("resume")
        w._on_rest_choice("end")
        self.assertEqual(w.life.model.remaining("rest", self.now), 276)
