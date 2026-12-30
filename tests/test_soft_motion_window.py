from dataclasses import replace
import hashlib
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.companion import Action, Companion, begin
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow
from lulu_pet.session_presence import SessionPresence
from lulu_pet.work_buddy import WorkBuddy
from lulu_pet.fetch_game import FetchPhase
from window_test_support import capture_callback_errors


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"


class SoftMotionWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = capture_callback_errors(self.root)
        self.window = PetWindow(self.root, ASSETS)
        self.root.deiconify()
        self.root.update_idletasks()
        for job in (self.window.frame_job, self.window.state_job, self.window.motion_job):
            self.root.after_cancel(job)

    def tearDown(self):
        self.window.close()
        self.assertEqual(self.errors, [])

    def event(self, x, y):
        return SimpleNamespace(x_root=self.window.label.winfo_rootx() + x,
                               y_root=self.window.label.winfo_rooty() + y)

    def tick_state(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)

    def test_held_drag_keeps_rendering_without_more_mouse_motion(self):
        press = self.event(112, 160)
        moved = SimpleNamespace(x_root=press.x_root - 60, y_root=press.y_root - 25)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._on_press(press)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
            self.window._on_drag(moved)
        original_frame = self.window.frame_index
        pixels = set()
        for tick in range(20):
            with patch("lulu_pet.pet_window.time.monotonic", return_value=100.13 + tick / 30):
                self.window._advance_frame()
            self.root.after_cancel(self.window.frame_job)
            pixels.add(hashlib.sha256(self.window.animator.alpha.tobytes()).digest())
        self.assertGreater(len(pixels), 10, "Drag still freezes the presentation clock")
        self.assertEqual(self.window.frame_index, original_frame)
        self.window._on_release(moved)
        self.assertIsNone(self.window.label.grab_current())

    def test_work_mode_suppresses_neglect_but_allows_manual_play(self):
        self.window.work_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_work()
        self.window.companion = Companion.new(100)
        self.window.work_buddy = WorkBuddy.new(100000)
        home = self.window.home_position
        self.tick_state(10000)
        self.assertEqual(self.window.state.mood, PetMood.IDLE)
        self.assertIsNone(self.window.return_target)
        self.assertEqual(self.window.home_position, home)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=10001):
            self.window._play_from_menu(Action.DANCE)
        self.assertEqual(self.window.companion.action, Action.DANCE)
        self.assertTrue(self.window.state.work_mode)

    def test_quiet_has_priority_over_work_and_manual_touch_cancels_work_pose(self):
        self.window.work_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_work()
        self.tick_state(166)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.window.ambient_motion.look(188, 600, 500, "work", allowed=True, crown=False)
        with patch.object(self.window.director, 'choose', return_value=Action.IDLE_DOZE):
            self.tick_state(191)
        self.assertEqual(self.window.companion.action, Action.IDLE_DOZE)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=192):
            self.window._pat_from_menu()
        self.assertEqual(self.window.companion.action, Action.PET)
        self.window.companion = Companion.new(194)
        self.window.quiet_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=195):
            self.window._toggle_quiet()
        self.tick_state(10000)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertTrue(self.window.state.work_mode)

    def test_leaving_quiet_delays_work_action_and_resumes_remaining_break_time(self):
        self.window.life.presence = SessionPresence(lambda: True)
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_buddy = replace(self.window.work_buddy, break_minutes=25,
                                         next_action_at=0, next_break_at=5000)
        self.window.quiet_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_quiet()
        self.assertTrue(self.window.life.model.paused)
        self.assertEqual(self.window.work_buddy.next_break_at, 5000)
        self.window.quiet_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=1000):
            self.window._toggle_quiet()
        self.assertEqual(self.window.work_buddy.next_action_at, 1000+self.window.frequency.work)
        self.assertFalse(self.window.life.model.paused)
        self.assertEqual(self.window.work_buddy.next_break_at, 5900)
        self.tick_state(1000.1)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_enabling_work_while_paused_resumes_consistently(self):
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_paused()
        self.window.work_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=200):
            self.window._toggle_work()
        self.assertIsNone(self.window.paused_at)
        self.assertFalse(self.window.paused_var.get())
        self.assertFalse(self.window.state.paused)

    def test_work_menu_and_reminder_are_real_controls(self):
        menu = self.window.modes_menu
        index = next(i for i in range(menu.index("end") + 1)
                     if menu.type(i) == "checkbutton" and menu.entrycget(i, "label") == "陪我工作")
        menu.invoke(index)
        self.assertTrue(self.window.state.work_mode)
        self.assertEqual(self.window.work_buddy.break_minutes, 0)
        self.window.break_var.set(25)
        self.window._change_break_interval()
        self.assertEqual(self.window.work_buddy.break_minutes, 25)

    def test_reminder_waits_for_meal_then_fires_only_once(self):
        from lulu_pet.life_controller import LifeReminderController
        self.window.state = replace(self.window.state, work_mode=True, mood=PetMood.IDLE)
        self.window.work_buddy = WorkBuddy.new(0, 25)
        self.window.life.close()
        self.window.life = LifeReminderController(self.window, 0, 1800000000, SessionPresence(lambda: True))
        self.window.companion = Companion.new(0)
        for now in range(30, 1500, 30):
            self.window.life.tick(now, 1800000000+now)
        self.window.companion = begin(self.window.companion, Action.FEED, 1500)
        self.tick_state(1501)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.tick_state(1505.3)
        self.assertEqual(self.window.companion.action, Action.FEED)
        for tick in range(15054, 15201):
            now = tick/10
            self.tick_state(now)
            if self.window.companion.action == Action.REST_OFFER:
                break
        self.assertEqual(self.window.companion.action, Action.REST_OFFER)
        issued = self.window.companion.started_at
        self.assertLessEqual(issued-1505.4, 15)
        self.assertEqual(self.window.work_buddy.next_break_at, issued+1500)
        self.tick_state(issued+5.5)
        self.assertEqual(self.window.companion.action, Action.REST_OFFER)
        self.assertTrue(self.window.life.prompt.visible)
        self.assertEqual(self.window.life.model.pending, ("rest",))
        self.assertIsNone(self.window.rest_window)
        self.tick_state(issued+21)
        self.assertEqual(self.window.companion.action, Action.REST_CLOSE)
        self.assertFalse(self.window.life.prompt.visible)
        self.tick_state(issued+22)
        self.assertEqual(self.window.companion.action, Action.WORK_BREATHE)
        self.assertEqual(self.window.work_buddy.next_break_at, issued+1500)
        self.tick_state(issued+26.1)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertEqual(self.window.work_buddy.next_break_at, issued+1500)

    def test_each_variation_completes_at_the_default_screen_corner(self):
        for index, variant in enumerate(("plain", "inspect", "fumble")):
            with self.subTest(variant=variant):
                start = 100 + index * 100
                self.window.companion = Companion.new(start)
                with patch("lulu_pet.pet_window.time.monotonic", return_value=start), \
                        patch("lulu_pet.pet_window.choose_variant", return_value=variant):
                    self.window._start_fetch()
                game = self.window.fetch_game
                home = self.window.home_position
                game.advance(start+1.4, game.origin)
                point = game.ball_position
                game.grab(start+1.5, point)
                game.drag(start+1.7, Point(point.x-120, point.y-100))
                game.release(start+1.8, Point(point.x-120, point.y-100))
                seen = set()
                for tick in range(700):
                    now = start+1.8+tick/30
                    with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
                        self.window._advance_fetch(now, 1/30)
                    self.root.update_idletasks()
                    seen.add(game.phase.value)
                    if self.window.fetch_game is None:
                        break
                self.assertTrue(game.success, (variant, game.phase, game.last_pet, game.target, seen))
                self.assertEqual(self.window.bond.games, index+1)
                self.assertEqual(self.window.home_position, home)
                if variant != "plain":
                    self.assertIn(variant, seen)
