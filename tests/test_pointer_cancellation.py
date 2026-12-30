"""Interrupt a live press through the pet's window, tray and keyboard."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop
from lulu_pet.companion import Action, advance, sleep
from lulu_pet.movement import Point
from lulu_pet.window_styles import NativeMouseState


class PointerCancellationTests(TestCase):
    tearDown = desktop.DesktopWindowV3Tests.tearDown
    event = desktop.DesktopWindowV3Tests.event

    def setUp(self):
        desktop.DesktopWindowV3Tests.setUp(self)
        self.now = self.window._now()
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        self.root.focus_force()
        self.root.update()

    def lift(self):
        w = self.window
        press = self.event(112, 145)
        w._on_press(press)
        self.now += .04
        moved = SimpleNamespace(x_root=press.x_root-80, y_root=press.y_root-40)
        w._on_drag(moved)
        self.assertTrue(w.drag_active)
        self.assertIs(w.label.grab_current(), w.label)
        return moved

    def assert_released(self):
        w = self.window
        self.assertFalse(w.closed)
        self.assertIsNone(w.label.grab_current())
        self.assertIsNone(w.drag_offset)
        self.assertIsNone(w.drag_start)
        self.assertFalse(w.drag_active)
        self.assertIsNone(w.drag_started_at)
        self.assertIsNone(w.press_zone)
        self.assertIsNone(w.head_pointer)
        self.assertFalse(w.companion.touching_head)
        self.assertEqual(w.label.cget("cursor"), "hand2")
        self.assertIsNone(w.pet_toss)

    def test_escape_during_drag_places_without_throwing_or_exiting(self):
        w = self.window
        w.allow_throw = True
        moved = self.lift()
        position = Point(w.root.winfo_x(), w.root.winfo_y())
        with patch.object(w, "close") as close:
            self.root.event_generate("<Escape>")
            self.root.update()
            close.assert_not_called()
            self.assert_released()
            self.assertEqual(w.home_position, position)
            w._on_release(moved)
            self.assert_released()
            self.root.event_generate("<Escape>")
            close.assert_not_called()
            self.root.event_generate("<KeyRelease-Escape>")
            self.root.event_generate("<Escape>")
            close.assert_called_once_with()

    def test_pause_cancels_pouch_press_without_charging_a_meal(self):
        w = self.window
        press = self.event(60, 145)
        w._on_press(press)
        self.assertIsNotNone(w.press_zone)
        w.paused_var.set(True)
        w._toggle_paused()
        w._on_release(press)
        self.assertTrue(w.state.paused)
        self.assertNotEqual(w.companion.action, Action.FEED)
        self.assertEqual(w.companion.feed_available_at, 0.0)
        self.assert_released()

    def test_observation_ends_head_contact_without_waiting_for_mouse_up(self):
        w = self.window
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = []
        press = self.event(96, 75)
        w._on_press(press)
        self.assertTrue(w.companion.touching_head)
        with patch("lulu_pet.window_styles.set_passthrough", new=Mock(return_value=None)):
            w._set_observation(True)
            self.assert_released()
            w._set_observation(False)
        self.now += 5
        w._advance_state()
        self.root.after_cancel(w.state_job)
        self.assertNotEqual(w.companion.action, Action.PET)

    def test_hidden_during_lift_never_leaves_grab_or_drag_on_restore(self):
        w = self.window
        moved = self.lift()
        w._toggle_hidden()
        self.assertTrue(w.hidden)
        self.assert_released()
        w._toggle_hidden()
        self.root.update()
        self.assert_released()
        w._on_release(moved)
        self.assert_released()

    def test_settings_during_press_discards_late_release(self):
        w = self.window
        press = self.event(60, 145)
        w._on_press(press)
        w._open_settings("companion")
        self.assert_released()
        w._on_release(press)
        self.assertEqual(w.companion.feed_available_at, 0.0)
        self.assertTrue(w._settings_visible())

    def test_context_keys_open_the_local_pet_menu_away_from_mouse(self):
        w = self.window
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Windows menu keys")
        with patch.object(w.menu, "tk_popup") as popup:
            for key in ("<Shift-F10>", "<App>"):
                self.root.event_generate(key)
                self.root.update()
                popup.assert_called_once()
                self.assertEqual(popup.call_args.kwargs.get("entry"), 0)
                x, y = popup.call_args.args[:2]
                self.assertTrue(w.label.winfo_rootx() <= x < w.label.winfo_rootx()+w.label.winfo_width())
                self.assertTrue(w.label.winfo_rooty() <= y < w.label.winfo_rooty()+w.label.winfo_height())
                popup.reset_mock()
            self.lift()
            self.root.event_generate("<Shift-F10>")
            popup.assert_not_called()
            w._on_release(self.event(112, 145))

    def test_right_click_while_pouch_held_cancels_the_left_click(self):
        w = self.window
        press = self.event(60, 145)
        w._on_press(press)
        with patch.object(w.menu, "tk_popup") as popup:
            w._on_context_menu(press)
            popup.assert_called_once()
        w._on_release(press)
        self.assertEqual(w.companion.feed_available_at, 0.0)
        self.assert_released()

    def test_escape_cancels_both_waking_stories_instead_of_exiting(self):
        w = self.window
        for story, queued in ((w._start_cup_story, Action.CUP_ENTER), (w._start_gift_story, Action.GIFT_INVITE)):
            with self.subTest(story=queued), patch.object(w, "close") as close:
                w.companion = sleep(w.companion, self.now-10)
                story()
                self.assertEqual(w.companion.wake_into, queued)
                self.now += .09
                self.root.event_generate("<Escape>")
                self.root.event_generate("<KeyRelease-Escape>")
                self.root.update()
                close.assert_not_called()
                self.assertFalse(w.story_manual)
                self.assertEqual(w.companion.wake_into, Action.NONE)
                self.assertEqual(advance(w.companion, self.now+3).action, Action.WAVE)
                self.now += 6

    def test_cancelled_head_strokes_do_not_award_bond_or_count_as_pokes(self):
        w = self.window
        bond = w.bond
        w._on_press(self.event(96, 75))
        for x in (100, 96):
            self.now += .12
            w._on_drag(self.event(x, 75))
        self.assertEqual(w.companion.strokes, 2)
        self.root.event_generate("<Escape>")
        self.root.event_generate("<KeyRelease-Escape>")
        self.root.update()
        self.assertEqual(w.bond, bond)
        self.assertEqual(w.companion.head_clicks, ())
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.assert_released()
        for _ in range(2):
            self.now += .25
            press = self.event(96, 75)
            w._on_press(press)
            w._on_release(press)
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.assertEqual(len(w.companion.head_clicks), 2)

    def test_tray_home_retires_left_press_and_lift_before_relocation(self):
        w = self.window
        original = w.home_position
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = ["home"]
        press = self.event(60, 145)
        w._on_press(press)
        w._poll_tray()
        w._on_release(press)
        self.assertFalse(w.companion.meal_in_progress)
        self.assert_released()
        w.allow_throw = True
        moved = self.lift()
        self.now += .02
        w._poll_tray()
        self.root.update_idletasks()
        self.assertEqual(w.home_position, original)
        self.assert_released()
        w._on_release(moved)
        self.root.update_idletasks()
        self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), original)
        self.assert_released()

    def test_late_release_and_motion_from_before_regrab_cannot_activate_new_pouch(self):
        w = self.window
        press = self.event(60, 145)
        press.time = 0xFFFFFFE0
        w._on_press(press)
        w._cancel_pointer_press()
        next_press = self.event(60, 145)
        next_press.time = 8
        w._on_press(next_press)
        old_drag = self.event(112, 145)
        old_drag.time = 0xFFFFFFE6
        w._on_drag(old_drag)
        self.assertFalse(w.drag_active)
        w._on_release(press)
        self.assertIsNotNone(w.drag_offset)
        self.assertFalse(w.companion.meal_in_progress)
        next_press.time = 22
        w._on_release(next_press)
        self.assertTrue(w.companion.meal_in_progress)
        self.assert_released()

    def native_press(self, x=60, y=145):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Windows implicit mouse capture")
        w = self.window
        press = self.event(x, y)
        press.time = 5000
        native = self.enterContext(patch("lulu_pet.window_styles.native_mouse_state"))
        native.return_value = NativeMouseState(Point(press.x_root, press.y_root), True, 1, w.label.winfo_id())
        w._on_press(press)
        self.assertIsNotNone(w.drag_offset)
        return press, native

    def motion_tick(self):
        self.now += .034
        self.window._advance_motion()
        self.root.after_cancel(self.window.motion_job)
        self.root.update_idletasks()

    def test_lost_capture_cancels_pressed_pouch_before_any_late_release(self):
        w = self.window
        press, native = self.native_press()
        native.return_value = NativeMouseState(Point(-400, 30), True, 2, None)
        self.motion_tick()
        self.assert_released()
        w._on_release(press)
        self.assertFalse(w.companion.meal_in_progress)
        self.assertEqual(w.capture_diagnostics()["outcome"], "cancelled")

    def test_capture_diagnostics_distinguish_a_cancelled_lift_from_a_drop(self):
        w = self.window
        moved = self.lift()
        self.assertTrue(w.capture_diagnostics()["grabbed"])
        self.assertIsNone(w.capture_diagnostics()["outcome"])
        w._on_escape(None)
        w._on_release(moved)
        self.assertEqual(w.capture_diagnostics()["outcome"], "cancelled")
        self.now += 2
        w._show_current_frame()
        moved = self.lift()
        self.assertIsNone(w.capture_diagnostics()["outcome"])
        w._on_release(moved)
        self.assertEqual(w.capture_diagnostics()["outcome"], "released")
        self.assertFalse(w.capture_diagnostics()["grabbed"])

    def test_capture_loss_beats_a_queued_jump_before_the_motion_timer(self):
        w = self.window
        press, native = self.native_press(112, 145)
        old = Point(w.root.winfo_x(), w.root.winfo_y())
        native.return_value = None
        event = SimpleNamespace(x_root=-3, y_root=0, time=press.time+10)
        w._on_drag(event)
        self.root.update_idletasks()
        self.assert_released()
        self.assertEqual(Point(w.root.winfo_x(), w.root.winfo_y()), old)
        w._on_release(event)
        self.assertEqual(w.home_position, old)

    def test_a_valid_negative_monitor_coordinate_is_still_accepted(self):
        w = self.window
        w.confine_screen = False
        press, native = self.native_press(112, 145)
        target = self.event(112, 145)
        target.time = press.time+20
        target.x_root, target.y_root = -3, 0
        native.return_value = NativeMouseState(Point(-3, 0), True, 1, w.label.winfo_id())
        w._on_drag(target)
        self.assertTrue(w.drag_active)
        self.assertEqual(w.root.winfo_x(), -3-w.drag_offset[0])
        w._cancel_pointer_press()
        self.assert_released()

    def test_queued_mouse_up_has_priority_but_missing_mouse_up_never_feeds(self):
        w = self.window
        press, native = self.native_press()
        native.return_value = NativeMouseState(Point(40, 40), False, 1, None)
        self.motion_tick()
        self.assertIsNotNone(w.drag_offset)
        self.motion_tick()
        self.motion_tick()
        self.assert_released()
        self.assertFalse(w.companion.meal_in_progress)
        press, native = self.native_press()
        native.return_value = NativeMouseState(Point(40, 40), False, 1, None)
        self.motion_tick()
        press.time += 75
        w._on_release(press)
        self.assertTrue(w.companion.meal_in_progress)
        self.assert_released()

    def start_with_tk_grab(self, first):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 button samples")
        w = self.window
        press = self.event(112, 145)
        press.time = 2000
        native = self.enterContext(patch("lulu_pet.window_styles.native_mouse_state", return_value=first))
        w._on_press(press)
        self.now += .04
        move = SimpleNamespace(x_root=press.x_root-75, y_root=press.y_root-10, time=2040)
        w._on_drag(move)
        self.assertTrue(w.drag_active)
        self.assertIs(w.label.grab_current(), w.label)
        return native, move

    def test_lost_up_after_initial_sample_failure_cancels_only_after_a_grace_period(self):
        w = self.window
        w.allow_throw = True
        native, move = self.start_with_tk_grab(None)
        for _ in range(4):
            self.motion_tick()
        self.assertTrue(w.drag_active)
        position = Point(w.root.winfo_x(), w.root.winfo_y())
        native.return_value = NativeMouseState(Point(1, 1), False, 1, None)
        self.motion_tick()
        self.assertTrue(w.drag_active)
        self.motion_tick()
        self.motion_tick()
        self.assert_released()
        self.assertEqual(w.pointer_press.outcome, "cancelled")
        self.assertEqual(w.home_position, position)
        w._on_release(move)
        self.assert_released()

    def test_missing_up_before_drag_threshold_never_latches_a_tap(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 button samples")
        w = self.window
        for x, y in ((96, 75), (60, 145), (112, 145)):
            with self.subTest(x=x), patch("lulu_pet.window_styles.native_mouse_state") as sample:
                press = self.event(x, y)
                press.time = 8000
                sample.return_value = None
                w._on_press(press)
                self.assertIsNotNone(w.drag_offset)
                self.assertFalse(w.drag_active)
                sample.return_value = NativeMouseState(Point(0, 0), False, 1, None)
                self.motion_tick()
                self.assertIsNotNone(w.drag_offset)
                self.motion_tick()
                self.motion_tick()
                self.assert_released()
                self.assertEqual(w.pointer_press.outcome, "cancelled")
                w._on_release(press)
                self.assertFalse(w.companion.meal_in_progress)
                self.assertIsNone(w.body_tap_at)
                self.now += 2

    def test_missing_sample_on_press_does_not_lose_a_real_queued_pouch_tap(self):
        w = self.window
        press = self.event(60, 145)
        press.time = 120
        with patch("lulu_pet.window_styles.native_mouse_state", return_value=None) as sample:
            w._on_press(press)
            sample.return_value = NativeMouseState(Point(0, 0), False, 1, None)
            self.motion_tick()
            press.time += 30
            w._on_release(press)
        self.assertEqual(w.pointer_press.outcome, "released")
        self.assertTrue(w.companion.meal_in_progress)
        self.assert_released()

    def test_initially_missing_capture_still_allows_a_queued_release(self):
        w = self.window
        native, move = self.start_with_tk_grab(NativeMouseState(Point(20, 20), True, 1, None))
        native.return_value = NativeMouseState(Point(1, 1), False, 1, None)
        self.motion_tick()
        w._on_release(move)
        self.assertEqual(w.pointer_press.outcome, "released")
        self.assert_released()

    def test_grab_can_recover_native_ownership_but_never_adopts_a_foreign_capture(self):
        w = self.window
        native, move = self.start_with_tk_grab(None)
        native.return_value = NativeMouseState(Point(1, 1), True, 1, w.label.winfo_id()+1)
        self.motion_tick()
        self.assertIsNone(w.pointer_press.capture)
        native.return_value = NativeMouseState(Point(1, 1), True, 1, w.label.winfo_id())
        self.motion_tick()
        self.assertEqual(w.pointer_press.capture, w.label.winfo_id())
        native.return_value = NativeMouseState(Point(1, 1), True, 1, None)
        self.motion_tick()
        self.assert_released()
        w._on_release(move)
        self.assert_released()

    def test_unavailable_desktop_ends_only_a_confirmed_native_drag(self):
        w = self.window
        press, native = self.native_press(112, 145)
        self.now += .03
        moved = SimpleNamespace(x_root=press.x_root-55, y_root=press.y_root-20, time=5040)
        w._on_drag(moved)
        self.assertTrue(w.drag_active)
        self.assertIsNone(w.label.grab_current())
        position = Point(self.root.winfo_x(), self.root.winfo_y())
        native.return_value = None
        self.motion_tick()
        self.assert_released()
        self.assertEqual(w.home_position, position)
        self.assertIsNone(w.pet_toss)
        w._on_press(self.event(112, 145))
        self.motion_tick()
        self.assertIsNotNone(w.drag_offset)
