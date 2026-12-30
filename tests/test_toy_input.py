from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from lulu_pet.movement import Point
from lulu_pet.toy_window import ToyWindow
from lulu_pet.window_styles import NOACTIVATE, NativeMouseState, native_mouse_state, noactivate_mover


class ToyInputTests(unittest.TestCase):
    def setUp(self):
        self.window = Mock()
        self.label = Mock()
        self.label.winfo_id.return_value = 42
        self.label.tk.getboolean.return_value = False
        self.label.grab_current.return_value = None
        self.image = Mock()
        self.image.width.return_value = self.image.height.return_value = 48
        self.grab, self.move, self.release, self.cancel = (Mock() for _ in range(4))
        self.native = self.enterContext(patch("lulu_pet.toy_window.native_mouse_state"))
        self.desktop = self.enterContext(patch("lulu_pet.toy_window.desktop_available", return_value=True))
        with (patch("lulu_pet.window_styles.MACOS", False),
              patch("lulu_pet.toy_window.tk.Toplevel", return_value=self.window),
              patch("lulu_pet.toy_window.tk.Label", return_value=self.label)):
            self.toy = ToyWindow(Mock(), self.image, "transparent", self.grab, self.move,
                                 self.release, self.cancel, free_drag=True)

    def press(self, *, capture=None, primary_down=True, at=None, foreground=1):
        self.native.return_value = NativeMouseState(Point(500, 600), primary_down, foreground, capture)
        self.toy._press(SimpleNamespace(x=24, y=24, x_root=500, y_root=600, time=at))
        self.assertTrue(self.toy.dragging)

    def poll(self, state):
        self.native.return_value = state
        _, callback, gesture = self.window.after.call_args.args
        callback(gesture)

    def test_cross_window_release_is_completed_once_by_fallback(self):
        self.press()
        edge = Point(-1350, 50)
        self.poll(NativeMouseState(edge, True, 1, None))
        self.move.assert_called_once_with(edge)
        self.poll(NativeMouseState(edge, False, 1, None))
        self.release.assert_not_called()
        self.poll(NativeMouseState(Point(-1390, 70), False, 1, None))
        self.toy._release(SimpleNamespace(x_root=edge.x, y_root=edge.y))
        self.release.assert_called_once_with(edge)
        self.cancel.assert_not_called()
        self.label.grab_set.assert_not_called()
        self.label.grab_release.assert_not_called()
        self.assertFalse(self.toy.dragging)

    def test_tk_release_beats_the_fallback_and_stale_poll_is_ignored(self):
        self.press()
        edge = Point(1700, 90)
        self.poll(NativeMouseState(edge, False, 1, None))
        _, callback, old_gesture = self.window.after.call_args.args
        self.toy._release(SimpleNamespace(x_root=edge.x, y_root=edge.y))
        self.press()
        callback(old_gesture)
        self.release.assert_called_once_with(edge)
        self.assertTrue(self.toy.dragging)
        self.cancel.assert_not_called()

    def test_lost_native_capture_cancels_without_releasing(self):
        self.press(capture=self.label.winfo_id())
        self.poll(NativeMouseState(Point(537, 630), True, 1, None))
        self.cancel.assert_called_once()
        self.release.assert_not_called()
        self.label.grab_release.assert_not_called()
        self.assertFalse(self.toy.dragging)

    def test_foreign_capture_is_never_adopted_at_press_or_on_a_later_poll(self):
        foreign = NativeMouseState(Point(811, 400), True, 1, 99)
        self.native.return_value = foreign
        self.toy._press(SimpleNamespace(x=24, y=24, x_root=500, y_root=600))
        self.assertFalse(self.toy.dragging)
        self.assertIsNone(self.toy._native_capture)
        self.cancel.assert_called_once()
        self.press()
        self.poll(foreign)
        self.assertFalse(self.toy.dragging)
        self.assertEqual(self.cancel.call_count, 2)
        self.move.assert_not_called()
        self.release.assert_not_called()

    def test_a_poll_that_ends_its_own_gesture_leaves_no_timer(self):
        self.press()
        self.move.side_effect = lambda _point: self.toy.hide()
        self.poll(NativeMouseState(Point(550, 625), True, 1, None))
        self.assertFalse(self.toy.dragging)
        self.assertIsNone(self.toy._drag_job)
        self.assertEqual(self.window.after.call_count, 1)

    def test_missing_foreground_at_press_and_during_handoff_preserves_drag(self):
        self.press(foreground=0)
        self.poll(NativeMouseState(Point(505, 600), True, 0, None))
        self.poll(NativeMouseState(Point(520, 590), True, 1, None))
        self.poll(NativeMouseState(Point(540, 580), True, 0, None))
        self.toy._release(SimpleNamespace(x_root=550, y_root=570))
        self.release.assert_called_once_with(Point(550, 570))
        self.cancel.assert_not_called()

    def test_delayed_motion_cannot_pull_orange_off_current_cursor(self):
        self.press(capture=42)
        latest = Point(905, 475)
        self.native.return_value = NativeMouseState(latest, True, 1, 42)
        self.toy._drag(SimpleNamespace(x_root=530, y_root=600))
        self.move.assert_called_once_with(latest)
        self.native.return_value = NativeMouseState(Point(1200, 720), False, 1, None)
        self.toy._drag(SimpleNamespace(x_root=905, y_root=475))
        self.move.assert_called_once_with(latest)
        self.toy.close()
        self.release.assert_not_called()
        self.label.grab_release.assert_not_called()
        self.assertFalse(self.toy.dragging)

    def test_release_from_an_older_press_does_not_finish_new_drag(self):
        self.press(at=0xFFFFFFFE)
        self.toy._release(SimpleNamespace(x_root=900, y_root=550, time=0xFFFFFFFD))
        self.release.assert_not_called()
        self.assertTrue(self.toy.dragging)
        self.toy._release(SimpleNamespace(x_root=910, y_root=560, time=1))
        self.release.assert_called_once_with(Point(910, 560))

    def test_delayed_motion_before_regrab_cannot_contaminate_the_new_throw(self):
        self.press(at=8)
        self.toy._drag(SimpleNamespace(x_root=1300, y_root=50, time=0xFFFFFFF0))
        self.move.assert_not_called()
        self.toy._drag(SimpleNamespace(x_root=504, y_root=605, time=12))
        self.move.assert_called_once_with(Point(504, 605))

    def test_capture_stolen_before_a_queued_release_cannot_spend_a_shot(self):
        self.press(capture=42, at=40)
        self.native.return_value = NativeMouseState(Point(905, 475), True, 1, 43)
        self.toy._release(SimpleNamespace(x_root=1200, y_root=200, time=80))
        self.release.assert_not_called()
        self.cancel.assert_called_once_with()
        self.assertFalse(self.toy.dragging)

    def test_capture_released_on_button_up_keeps_the_actual_release_point(self):
        self.press(capture=42, at=40)
        self.native.return_value = NativeMouseState(Point(905, 475), False, 1, None)
        self.toy._release(SimpleNamespace(x_root=900, y_root=470, time=80))
        self.release.assert_called_once_with(Point(900, 470))
        self.cancel.assert_not_called()

    def test_button_up_with_new_owner_cancels_even_before_first_capture_poll(self):
        self.press(at=40)
        self.native.return_value = NativeMouseState(Point(730, 420), False, 1, 71)
        self.toy._release(SimpleNamespace(x_root=745, y_root=423, time=75))
        self.release.assert_not_called()
        self.cancel.assert_called_once_with()

    def test_confirmed_up_survives_one_failed_cursor_read_on_tk_release(self):
        self.press(capture=42, at=40)
        self.poll(NativeMouseState(Point(730, 420), False, 1, None))
        self.native.return_value = None
        self.toy._release(SimpleNamespace(x_root=745, y_root=423, time=75))
        self.release.assert_called_once_with(Point(745, 423))
        self.cancel.assert_not_called()

    def test_failed_poll_after_confirmed_up_preserves_a_queued_tk_release(self):
        self.press(capture=42, at=40)
        self.poll(NativeMouseState(Point(730, 420), False, 1, None))
        self.poll(None)
        self.toy._release(SimpleNamespace(x_root=745, y_root=423, time=75))
        self.release.assert_called_once_with(Point(745, 423))
        self.cancel.assert_not_called()
        self.assertIsNone(self.toy._drag_job)

    def test_a_prior_button_up_cannot_authorize_a_throw_after_a_desktop_switch(self):
        self.press(capture=42, at=40)
        self.poll(NativeMouseState(Point(730, 420), False, 1, None))
        self.desktop.return_value = False
        self.native.return_value = None
        self.toy._release(SimpleNamespace(x_root=745, y_root=423, time=75))
        self.release.assert_not_called()
        self.cancel.assert_called_once_with()

    def test_missing_initial_sample_does_not_abandon_release_detection(self):
        self.native.return_value = None
        self.toy._press(SimpleNamespace(x=24, y=24, x_root=500, y_root=600, time=200))
        self.assertTrue(self.toy.dragging)
        self.assertIsNotNone(self.toy._drag_job)
        self.poll(None)
        self.assertTrue(self.toy.dragging)
        self.poll(NativeMouseState(Point(550, 620), True, 1, self.label.winfo_id()))
        self.move.assert_called_once_with(Point(550, 620))
        self.poll(NativeMouseState(Point(560, 630), False, 1, None))
        self.poll(NativeMouseState(Point(600, 660), False, 1, None))
        self.release.assert_called_once_with(Point(560, 630))
        self.assertIsNone(self.toy._drag_job)
        self.assertFalse(self.toy.dragging)

    def test_secure_desktop_is_not_a_button_release(self):
        self.press()
        self.desktop.return_value = False
        self.poll(NativeMouseState(Point(537, 630), False, 1, None))
        self.cancel.assert_called_once()
        self.release.assert_not_called()
        self.assertFalse(self.toy.dragging)

    def test_hold_never_observed_down_cancels_instead_of_throwing(self):
        self.press(primary_down=False)
        state = NativeMouseState(Point(537, 630), False, 1, None)
        self.poll(state)
        self.poll(state)
        self.cancel.assert_called_once()
        self.release.assert_not_called()

    def test_hidden_window_ignores_pending_release(self):
        self.press()
        _, callback, gesture = self.window.after.call_args.args
        self.toy.hide()
        callback(gesture)
        self.toy._release(SimpleNamespace(x_root=1000, y_root=610))
        self.window.after_cancel.assert_called_once()
        self.label.grab_release.assert_not_called()
        self.release.assert_not_called()
        self.cancel.assert_not_called()

    def test_cancel_dismisses_the_game_while_native_capture_tracks_until_release(self):
        self.press(capture=42)
        self.toy.hide()
        self.assertFalse(self.toy.dragging)
        self.assertFalse(self.toy.visible)
        self.window.attributes.assert_called_with("-alpha", 0.04)
        self.window.withdraw.assert_called_once()
        self.window.withdraw.reset_mock()

        point = Point(923, 471)
        self.native.return_value = NativeMouseState(point, True, 1, 42)
        self.window.after.call_args.args[1]()
        self.window.geometry.assert_called_with("48x48+899+447")
        self.window.withdraw.assert_not_called()

        self.native.return_value = NativeMouseState(point, False, 1, None)
        self.window.after.call_args.args[1]()
        self.window.withdraw.assert_called_once()
        self.assertIsNone(self.toy._dismiss_job)
        self.move.assert_not_called()
        self.release.assert_not_called()
        self.label.grab_release.assert_not_called()

    def test_loss_of_capture_finishes_a_pending_dismissal_without_releasing(self):
        self.press(capture=42)
        self.toy.hide()
        self.window.withdraw.reset_mock()
        self.native.return_value = NativeMouseState(Point(900, 500), True, 1, None)
        self.window.after.call_args.args[1]()
        self.window.withdraw.assert_called_once()
        self.release.assert_not_called()

    def test_close_removes_a_pending_dismissal_and_destroys_the_window(self):
        self.press(capture=42)
        self.toy.hide()
        self.toy.close()
        self.assertTrue(self.toy.closed)
        self.assertIsNone(self.toy._dismiss_job)
        self.window.destroy.assert_called_once()
        self.release.assert_not_called()

    def test_transparent_pixel_does_not_start_drag(self):
        self.label.tk.getboolean.return_value = True
        self.toy._press(SimpleNamespace(x=0, y=0, x_root=476, y_root=576))
        self.grab.assert_not_called()
        self.native.assert_not_called()

    def test_native_mouse_sample_uses_the_swapped_primary_and_current_state_bit(self):
        with (patch("lulu_pet.window_styles.MACOS", False),
              patch("lulu_pet.window_styles._mouse_api") as api):
            api.return_value.GetForegroundWindow.return_value = 1
            api.return_value.GetCursorPos.return_value = True
            api.return_value.GetSystemMetrics.return_value = 1
            api.return_value.GetAsyncKeyState.return_value = 1
            self.assertFalse(native_mouse_state().primary_down)
            api.return_value.GetAsyncKeyState.assert_called_once_with(0x02)
            api.return_value.GetAsyncKeyState.return_value = -32768
            self.assertTrue(native_mouse_state().primary_down)

    def test_native_move_preserves_activation_size_and_z_order(self):
        user = Mock()
        getter = Mock(side_effect=[0, NOACTIVATE])
        setter = Mock(return_value=1)
        with (patch("lulu_pet.window_styles.MACOS", False),
              patch("lulu_pet.window_styles.ctypes.set_last_error", create=True),
              patch("lulu_pet.window_styles._native", return_value=(user, 1234, getter, setter))):
            move = noactivate_mover(self.window)
        move(-820, 72)
        setter.assert_called_once_with(1234, -20, NOACTIVATE)
        user.SetWindowPos.assert_called_once_with(1234, None, -820, 72, 0, 0, 0x0215)
