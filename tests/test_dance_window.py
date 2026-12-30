from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, begin
from lulu_pet.movement import Point


class DanceWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def start(self, now=100):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._play_from_menu(Action.DANCE)
        return self.window.dance_session

    def show(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._show_current_frame()

    def test_repeated_menu_and_body_click_keep_session_and_queue_cheer(self):
        session = self.start()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
            self.window._play_from_menu(Action.DANCE)
        self.assertIs(session, self.window.dance_session)
        press = self.event(112, 150)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.2):
            self.window._on_press(press)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.25):
            self.window._on_release(press)
        self.assertIs(session, self.window.dance_session)
        self.assertIsNotNone(session.cheer_at)
        self.assertEqual(self.window.companion.started_at, 100)
        self.show(100.6)
        self.assertEqual(self.window.animator.dense_token[0], "dance-routine-clap")

    def test_head_touch_and_larger_body_drag_take_over(self):
        session = self.start()
        self.show(100.67)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.68):
            self.window._on_press(self.event(96, 75))
        self.assertFalse(session.active)
        self.assertIsNone(self.window.dance_session)
        self.assertEqual(self.window.companion.action, Action.PET)
        self.assertLessEqual(self.window.animator.exit_finishes_at, 100.94)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.9):
            self.window._on_release(self.event(96, 75))
        session = self.start(102)
        press = self.event(112, 150)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.1):
            self.window._on_press(press)
        moved = SimpleNamespace(x_root=press.x_root + 80, y_root=press.y_root + 20)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.2):
            self.window._on_drag(moved)
        self.assertTrue(self.window.drag_active)
        self.assertFalse(session.active)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.3):
            self.window._on_release(moved)
        self.assertIsNone(self.window.dance_session)
        self.assertIsNone(self.window.label.grab_current())

    def test_pause_resumes_same_authored_frame_and_manual_dance_works_in_quiet_work(self):
        self.window.state = replace(self.window.state, quiet_mode=True, work_mode=True)
        session = self.start()
        self.show(100.9)
        before = self.window.display_frame
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.9):
            self.window._toggle_paused()
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=200.9):
            self.window._toggle_paused()
        self.assertIs(self.window.display_frame, before)
        self.assertEqual(session.started_at, 200)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=207.1):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.assertIsNone(self.window.dance_session)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertTrue(self.window.state.quiet_mode)
        self.assertTrue(self.window.state.work_mode)

    def test_pointer_crossing_does_not_reorder_the_alternating_feet(self):
        session = self.start()
        x = self.window.label.winfo_rootx() + 50
        y = self.window.label.winfo_rooty() + 80
        before = session.advance(100.62)
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(x, y)):
            with patch.object(self.window.menu, "winfo_ismapped", return_value=False):
                with patch("lulu_pet.pet_window.time.monotonic", return_value=100.62):
                    self.window._advance_motion()
                self.root.after_cancel(self.window.motion_job)
        self.assertEqual(session.advance(100.62), before)

    def test_dance_invitation_uses_one_nod_then_body_click_starts_the_full_dance(self):
        self.window.companion = begin(self.window.companion, Action.INVITE_DANCE, 100)
        self.show(100.35)
        self.assertEqual(self.window.animator.dense_token[0], "dance-routine-gentle")
        self.show(102)
        at_rest = self.window.animator.dense_token
        self.show(103)
        self.assertEqual(self.window.animator.dense_token, at_rest)
        press = self.event(112, 150)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=103.05):
            self.window._on_press(press)
            self.window._on_release(press)
        self.assertEqual(self.window.companion.action, Action.DANCE)
        self.show(103.55)
        self.assertEqual(self.window.animator.dense_token[0], "dance-routine")

    def test_reduced_motion_profile_uses_the_gentle_manual_dance(self):
        preferences = self.window.preferences
        self.window.preferences = replace(preferences, behavior=replace(preferences.behavior, reduced_motion=True))
        self.start()
        self.show(100.43)
        self.assertEqual(self.window.animator.dense_token[0], "dance-routine-gentle")
        self.show(101.1)
        self.assertIsNone(self.window.dance_session)
        self.assertEqual(self.window.bond.dances, 1)
