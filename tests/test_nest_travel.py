from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.companion import Action, Companion, advance, begin, greet, sleep
from lulu_pet.movement import Point
from lulu_pet.pet_window import PetWindow


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"


class NestTravelTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, ASSETS)
        self.root.geometry("+650+360")
        self.root.deiconify()
        self.root.update()
        for job in (self.window.state_job, self.window.motion_job, self.window.frame_job):
            self.root.after_cancel(job)
        self.window.home_position = Point(650, 360)
        self.window.nest_position = Point(400, 360)
        self.window.nest_enabled = True
        self.window.last_motion_at = 100
        self.window.nest_graphics_failed = False

    def tearDown(self):
        self.window.close()

    def center_press(self, y):
        label = self.window.label
        return SimpleNamespace(x_root=label.winfo_rootx() + label.winfo_width() // 2,
                               y_root=label.winfo_rooty() + round(y * label.winfo_height() / 208))

    def tick(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._advance_state()
            self.root.after_cancel(self.window.state_job)
            self.window._advance_motion()
            self.root.after_cancel(self.window.motion_job)
            self.window._show_current_frame()
        self.root.update_idletasks()

    def test_rest_walks_to_nest_sits_wakes_and_returns_without_changing_home(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._rest_from_menu()
        phases = set()
        seated = False
        planted_before_sit = False
        stepped = {"going": False, "returning": False}
        nest_target = self.window.return_target
        for tick in range(1, 1100):
            self.tick(100 + tick / 30)
            phase, action = self.window.nest_phase, self.window.companion.action
            position = Point(self.root.winfo_x(), self.root.winfo_y())
            phases.add(phase)
            if phase in stepped and abs(self.window.animator.gait.yaw) > .68:
                stepped[phase] = True
            if phase == "going" and self.window.return_target is None:
                self.assertEqual(position, nest_target)
                self.assertEqual(action, Action.NONE)
                planted_before_sit = True
            if phase == "resting" and action == Action.SLEEP:
                seated |= self.window.animator.sleep_family == "nest"
                self.assertEqual(position, nest_target)
            if action == Action.WAVE:
                self.assertEqual(position, nest_target)
                self.assertEqual(phase, "resting")
            if phase is None:
                break
        self.assertTrue({"going", "resting", "returning", None} <= phases)
        self.assertTrue(seated)
        self.assertTrue(planted_before_sit)
        self.assertTrue(all(stepped.values()))
        self.assertEqual(self.window.home_position, Point(650, 360))
        self.assertEqual(position, self.window.home_position)

    def test_manual_touch_cancels_the_nest_route_without_teleporting(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._rest_from_menu()
        self.tick(100.1)
        position = self.root.winfo_x(), self.root.winfo_y()
        event = self.center_press(65)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.2):
            self.window._on_press(event)
        self.assertIsNone(self.window.nest_phase)
        self.assertIsNone(self.window.return_target)
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position)

    def test_work_mode_uses_walking_frames_when_going_to_the_nest(self):
        self.window.state = replace(self.window.state, work_mode=True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._rest_from_menu()
        gait = self.window.animator.gait
        observed = []
        for tick in range(1, 38):
            self.tick(100 + tick / 30)
            if self.window.nest_phase == "going":
                observed.append((gait.yaw, gait.phase))
        self.assertTrue(any(abs(yaw) > .45 for yaw, _ in observed))
        self.assertGreater(len({round(phase, 2) for _, phase in observed}), 4)

    def test_due_work_gesture_does_not_interrupt_the_nest_departure(self):
        window = self.window
        window.nest_phase = "resting"
        window.nest_return_position = window.home_position
        window.state = replace(window.state, work_mode=True)
        window.work_buddy = replace(window.work_buddy, next_action_at=100)
        window.companion = begin(window.companion, Action.WAVE, 100)
        self.tick(101.5)
        self.assertEqual(window.companion.action, Action.NONE)
        self.assertEqual(window.work_buddy.next_action_at, 100)

    def test_touch_can_interrupt_the_post_wake_wave_at_the_nest(self):
        window = self.window
        window.nest_phase = "resting"
        window.nest_return_position = window.home_position
        window.companion = begin(window.companion, Action.WAVE, 100)
        position = (self.root.winfo_x(), self.root.winfo_y())
        event = self.center_press(75)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.35):
            window._show_current_frame()
            self.assertEqual(window.animator.dense_token[0], "friendly-wave")
            window._on_press(event)
        self.assertEqual(window.companion.action, Action.PET)
        self.assertIsNone(window.nest_phase)
        self.assertIsNone(window.return_target)
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position)

    def test_rest_menu_can_restart_the_trip_during_the_post_wake_wave(self):
        window = self.window
        window.nest_phase = "resting"
        window.nest_return_position = window.home_position
        window.companion = begin(window.companion, Action.WAVE, 100)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.35):
            window._rest_from_menu()
        self.assertEqual(window.nest_phase, "going")
        self.assertEqual(window.return_target, window._nest_target())
        self.assertEqual(window.companion.action, Action.NONE)

    def test_seated_pouch_and_hat_queue_their_actions_after_waking(self):
        for y, expected in ((163, Action.FEED), (59, Action.CAP_GUARD)):
            with self.subTest(action=expected):
                self.window.nest_phase = "resting"
                self.window.nest_return_position = self.window.home_position
                self.window.companion = sleep(self.window.companion, 100, 20)
                with patch("lulu_pet.pet_window.time.monotonic", return_value=101):
                    self.window._show_current_frame()
                    event = self.center_press(y)
                    self.window._on_press(event)
                    self.window._on_release(event)
                self.assertEqual(self.window.companion.action, Action.WAKE)
                self.assertEqual(self.window.companion.wake_into, expected)

    def test_seated_drag_uses_current_pose_then_lands_without_restarting_sleep(self):
        self.window.nest_phase = "resting"
        self.window.companion = sleep(self.window.companion, 100, 20)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101):
            self.window._show_current_frame()
            event = self.center_press(110)
            self.window._on_press(event)
        moved = SimpleNamespace(x_root=event.x_root - 70, y_root=event.y_root - 30)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.05):
            self.window._on_drag(moved)
        self.assertTrue(self.window.drag_active)
        self.assertIsNotNone(self.window.animator.lift_bridge)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.2):
            self.window._on_release(moved)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertIsNone(self.window.nest_phase)
        self.assertEqual(self.window.animator.last_action, "land")

    def test_cushion_hides_with_pet_and_nest_target_clamps_to_current_screen(self):
        self.window._sync_nest_window()
        self.assertIsNotNone(self.window.nest_window)
        self.assertTrue(self.window.nest_window.visible)
        self.window._toggle_hidden()
        self.assertFalse(self.window.nest_window.visible)
        self.window._toggle_hidden()
        self.window.nest_position = Point(-100000, -100000)
        target = self.window._nest_target()
        self.assertTrue(self.window.region.contains_window(target, self.root.winfo_width(), self.root.winfo_height()))

    def test_pause_preserves_rest_deadline_and_manual_mode_change_cancels_travel(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._rest_from_menu()
        for tick in range(1, 120):
            self.tick(100 + tick / 30)
            if self.window.companion.action == Action.SLEEP:
                break
        deadline = self.window.companion.sleep_until
        now = self.window.companion.started_at + 0.2
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window.paused_var.set(True)
            self.window._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 100):
            self.window.paused_var.set(False)
            self.window._toggle_paused()
        self.assertAlmostEqual(self.window.companion.sleep_until, deadline + 100)
        self.window._toggle_chase()
        self.assertIsNone(self.window.nest_phase)

    def test_explicit_resize_cancels_travel_and_resizes_the_cushion(self):
        self.window._sync_nest_window()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._rest_from_menu()
            self.window._apply_desktop_options(60, self.window.display_id, True, False)
        self.assertIsNone(self.window.nest_phase)
        self.assertIsNone(self.window.return_target)
        display = self.window.region.display(self.window.display_id)
        self.assertEqual(self.window.nest_window.image.width(), round(160 * display.render_scale(60)))


class CompanionRhythmTests(unittest.TestCase):
    def test_reminder_stretches_before_looking_and_waving_once(self):
        state = begin(Companion.new(0), Action.BREAK_STRETCH, 0)
        self.assertEqual(advance(state, 3.1).action, Action.GREET)
        self.assertEqual(advance(state, 4.3).action, Action.WAVE)
        self.assertEqual(advance(state, 5.5).action, Action.NONE)

    def test_familiar_greetings_vary_but_keep_the_preferred_invitation(self):
        starts = set()
        for variant in range(3):
            state = greet(Companion.new(0), 0, "pet", variant)
            starts.add(state.action)
            self.assertEqual(state.after, (Action.NUZZLE,))
        self.assertEqual(starts, {Action.GREET, Action.WAVE, Action.NOD})
