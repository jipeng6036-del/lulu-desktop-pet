"""Exercise Tk's real idle queue while a state or motion callback is running."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop
from lulu_pet.companion import Action, action_duration, begin
from lulu_pet.displays import Display, Rect
from lulu_pet.life_reminders import ReminderOptions, ReminderScheduler, ReminderSnapshot
from lulu_pet.movement import Point
from lulu_pet.preferences import load_preferences
from lulu_pet.work_buddy import WorkBuddy


class NestedTimerTests(unittest.TestCase):
    event = desktop.DesktopWindowV3Tests.event

    def setUp(self):
        desktop.DesktopWindowV3Tests.setUp(self)
        self.addCleanup(self.window.close)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.now = self.window._now()
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.now))
        self.window.companion = begin(self.window.companion, Action.FEED, self.now)

    def tearDown(self):
        self.assertFalse(self.errors)

    def jobs(self, callback):
        return [job for job in self.root.tk.call("after", "info")
                if self.root.tk.call("after", "info", job)[0].endswith(callback)]

    def queue_tray(self, command):
        pending = [command]
        self.window.tray = SimpleNamespace(ready=True, drain=lambda: [pending.pop()] if pending else [],
                                           stop=lambda: None)

    def test_nest_geometry_does_not_start_a_second_state_loop_at_a_meal_boundary(self):
        w = self.window
        w.nest_enabled = True
        w.nest_position = Point(420, 330)
        w._sync_nest_window()
        self.now += action_duration(w.companion) + .05
        w._queue_frame()
        # The state callback measures the nest geometry, which flushes
        # queued idle paints before it has advanced the expired meal.
        w._advance_state()
        self.assertFalse(w.companion.meal_in_progress)
        self.assertIsNotNone(w.nest_window)
        self.assertEqual(self.jobs("_advance_state"), [w.state_job])
        self.assertEqual(self.jobs("_queue_frame"), [w.frame_job])

    def test_hiding_at_a_presentation_boundary_freezes_the_last_base_frame(self):
        w = self.window
        self.now += action_duration(w.companion) + .05
        w.frame_index = 1
        w.base_frame_at = self.now - .45
        before = w.frame_index, w.base_frame_at
        self.queue_tray("toggle")
        w._advance_frame()
        self.assertTrue(w.state.paused and w.hidden)
        self.assertEqual((w.frame_index, w.base_frame_at), before)
        self.assertIsNone(w.frame_job)
        self.assertIsNone(w.motion_job)
        self.assertEqual(self.jobs("_advance_state"), [w.state_job])

    def drag_with_idle_frame_at_meal_end(self, command):
        w = self.window
        w._on_press(self.event(112, 154))
        self.now += action_duration(w.companion) + .05
        w._on_drag(self.event(70, 126))
        self.assertTrue(w.drag_active and w.companion.meal_in_progress)
        self.root.after_cancel(w.frame_job)
        w._queue_frame()
        self.queue_tray(command)

    def lose_grip_at_meal_end(self, command):
        self.drag_with_idle_frame_at_meal_end(command)
        w = self.window
        with patch.object(w.pointer_press, "lost", return_value=True):
            w._advance_motion()

    def test_hiding_during_capture_loss_never_resurrects_a_motion_job(self):
        self.lose_grip_at_meal_end("toggle")
        w = self.window
        self.assertTrue(w.hidden)
        self.assertTrue(w.state.paused)
        self.assertIsNone(w.motion_job)
        self.assertIsNone(w.frame_job)
        self.assertEqual(self.jobs("_advance_motion"), [])
        self.assertEqual(self.jobs("_advance_state"), [w.state_job])
        w._restore_interaction()
        self.assertEqual(self.jobs("_advance_motion"), [w.motion_job])
        self.assertEqual(self.jobs("_advance_frame"), [w.frame_job])

    def test_quitting_during_capture_loss_stops_using_the_destroyed_window(self):
        self.lose_grip_at_meal_end("quit")
        self.assertTrue(self.window.closed)

    def interrupt_grip(self, command, *, right):
        w = self.window
        self.drag_with_idle_frame_at_meal_end(command)
        event = self.event(106, 130)
        self.assertTrue(w._opaque_at(106, 130))
        with patch.object(w, "_post_context_menu") as menu:
            if right:
                w._on_context_menu(event)
            else:
                w._on_press(event)
            menu.assert_not_called()
        self.assertIsNone(w.drag_offset)
        if command == "quit":
            self.assertTrue(w.closed)
        else:
            self.assertTrue(w.hidden and w.state.paused)
            self.assertIsNone(w.frame_job)
            self.assertIsNone(w.motion_job)

    def test_second_press_does_not_reactivate_a_hidden_pet(self):
        self.interrupt_grip("toggle", right=False)

    def test_second_press_stops_when_the_tray_closes_lulu(self):
        self.interrupt_grip("quit", right=False)

    def test_context_click_does_not_open_a_menu_on_a_hidden_pet(self):
        self.interrupt_grip("toggle", right=True)

    def test_context_click_stops_when_the_tray_closes_lulu(self):
        self.interrupt_grip("quit", right=True)

    def edit_desktop_at_meal_end(self):
        w = self.window
        w._open_settings()
        self.root.update()
        settings = w.settings_window
        settings.size_var.set(80)
        settings.display_box.current(settings.ids.index("left"))
        settings.reminders.water_minutes.set("38")
        w.companion = begin(w.companion, Action.FEED, self.now)
        self.now += action_duration(w.companion) + .1
        w.next_display_check = self.now
        w._queue_frame()
        return settings

    def test_apply_reconciles_a_monitor_removed_by_an_idle_frame(self):
        settings = self.edit_desktop_at_meal_end()
        w = self.window
        self.region = type(self.region)((self.region.primary,))
        settings.apply()
        self.root.update()
        self.assertEqual(settings.ids, ["main"])
        self.assertEqual(w.display_id, "main")
        self.assertEqual(settings.current_desktop[1], w.display_id)
        self.assertEqual(settings.display_box.current(), 0)
        self.assertEqual(w.size_percent, 80)
        self.assertEqual(w.life.model.options.water_minutes, 38)
        self.assertFalse(settings.dirty)
        settings.size_var.set(120)
        settings.revert()
        self.assertEqual(settings.size_var.get(), 80)

    def test_applying_desktop_options_stops_when_an_idle_frame_quits(self):
        settings = self.edit_desktop_at_meal_end()
        self.queue_tray("quit")
        with patch.object(settings, "on_reminders") as apply_reminders:
            settings.apply()
            self.assertTrue(self.window.closed)
            self.assertTrue(settings.closed)
            apply_reminders.assert_not_called()
            self.assertFalse(self.window._defer_preference_write)

    def test_a_missing_target_does_not_move_the_pet_off_its_still_connected_monitor(self):
        w = self.window
        right = Rect(1707, 0, 1440, 960)
        self.region = type(self.region)((*self.region.displays, Display("right", right, right, 1.0)))
        w.next_display_check = self.now
        w._refresh_displays(self.now)
        w._apply_desktop_options(100, "right", True, False)
        self.root.update_idletasks()
        settings = self.edit_desktop_at_meal_end()
        self.region = type(self.region)((self.region.primary, self.region.display("right")))
        settings.apply()
        self.root.update()
        self.assertEqual(w.display_id, "right")
        self.assertTrue(right.contains(w.home_position))
        self.assertEqual(settings.current_desktop[1], "right")
        self.assertEqual(settings.ids[settings.display_box.current()], "right")
        self.assertEqual(w.size_percent, 80)

    def test_a_pause_applied_while_the_tray_is_hiding_lulu_survives_restore(self):
        settings = self.edit_desktop_at_meal_end()
        settings.mode_vars["paused"].set(True)
        self.queue_tray("toggle")
        w = self.window
        settings.apply()
        self.assertTrue(w.hidden and w.state.paused)
        self.assertTrue(w.paused_before_hide)
        w._toggle_hidden()
        self.root.update()
        self.assertTrue(w.state.paused)
        self.assertIsNone(w.frame_job)
        self.assertIsNone(w.motion_job)
        self.assertFalse(settings.dirty)

    def test_tray_quit_during_reminder_validation_does_not_focus_a_destroyed_input(self):
        settings = self.edit_desktop_at_meal_end()
        settings.reminders.water_minutes.set("１２a")
        self.queue_tray("quit")
        settings.apply()
        self.assertTrue(settings.closed and self.window.closed)

    def test_tray_quit_during_preference_validation_does_not_focus_a_destroyed_input(self):
        settings = self.edit_desktop_at_meal_end()
        settings.preferred_var.set("整理小物")
        settings.less_var.set("整理小物")
        self.queue_tray("quit")
        with patch.object(settings.less_box, "focus_set") as focus:
            settings.apply()
            focus.assert_not_called()
        self.assertTrue(settings.closed and self.window.closed)

    def test_wake_with_tray_quit_saves_the_new_work_period_before_the_first_tick(self):
        w = self.window
        start = datetime(2026, 12, 25, 17, 55)
        wall = start.timestamp()
        monday = datetime(2026, 12, 28, 9).timestamp()
        w.settings_path = Path(self.enterContext(TemporaryDirectory())) / "settings.json"
        w.state = replace(w.state, work_mode=True)
        w.work_buddy = WorkBuddy.new(self.now, 50)
        w.break_var.set(50)
        options = ReminderOptions(schedule_enabled=True, weekdays_only=True)
        snapshot = ReminderSnapshot(saved_at=wall, water_due=wall+300, toilet_due=wall+420, rest_due=wall+600)
        model = w.life.model = ReminderScheduler(self.now, wall, options, snapshot, rest_enabled=True, rest_minutes=50)
        model.advance(self.now, wall, start)
        self.now += monday-wall
        self.queue_tray("quit")
        with patch("time.time", return_value=monday):
            w._advance_state()
        self.assertTrue(w.closed)
        saved = load_preferences(w.settings_path)
        self.assertEqual(saved.reminder_state.saved_at, monday)
        restored = ReminderScheduler(0, monday+1, saved.life_reminders, saved.reminder_state,
                                     rest_enabled=saved.work_mode, rest_minutes=saved.break_minutes)
        self.assertEqual([restored.remaining(kind, 0) for kind in ("water", "toilet", "rest")],
                         [3599, 5399, 2999])
        self.assertIsNone(restored.advance(31, monday+32, datetime.fromtimestamp(monday+32)))
