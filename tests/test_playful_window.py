from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.bond import Bond
from lulu_pet.companion import Action, begin
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow
from lulu_pet.movement import Point
from lulu_pet.preferences import Preferences, load_preferences, save_preferences
from window_test_support import capture_callback_errors


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"


class PlayfulWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = capture_callback_errors(self.root)
        self.window = PetWindow(self.root, ASSETS)
        self.root.update_idletasks()

    def tearDown(self):
        self.window.close()
        self.assertEqual(self.errors, [])

    def start(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0), \
                patch("lulu_pet.pet_window.choose_variant", return_value="plain"):
            self.window._start_fetch()
        game = self.window.fetch_game
        game.advance(101.4, game.origin)
        self.window._advance_fetch(101.4, 0.033)
        return game

    def test_mapped_toy_callbacks_drive_a_complete_round_without_changing_home(self):
        # Withdrawn Tk windows retain old winfo coordinates even after geometry().
        self.root.deiconify()
        self.root.update_idletasks()
        for job in (self.window.frame_job, self.window.state_job, self.window.motion_job):
            self.root.after_cancel(job)
        game = self.start()
        home = self.window.home_position
        toy = self.window.toy_window
        center = game.ball_position
        press = SimpleNamespace(x=24, y=28, x_root=center.x, y_root=center.y)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.5):
            toy._press(press)
        moved = SimpleNamespace(x_root=center.x - 120, y_root=center.y - 100)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.7):
            toy._drag(moved)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.8):
            toy._release(moved)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        phases = {game.phase}
        for step in range(650):
            now = 101.8 + step / 30
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
                self.window._advance_fetch(now, 1 / 30)
                self.window._show_current_frame()
            self.root.update()
            phases.add(game.phase)
            if self.window.fetch_game is None:
                break
        self.assertTrue({FetchPhase.CHASE, FetchPhase.PICKUP, FetchPhase.CARRY, FetchPhase.DELIVER} <= phases)
        self.assertTrue(game.success)
        self.assertEqual(self.window.bond.games, 1)
        self.assertEqual(self.window.home_position, home)
        self.assertFalse(toy.visible)

    def test_pause_freezes_round_deadline_and_cancel_releases_toy(self):
        game = self.start()
        original_deadline = game.deadline
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102):
            self.window._toggle_paused()
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=202):
            self.window._toggle_paused()
        self.assertEqual(game.deadline, original_deadline + 100)
        self.window._cancel_fetch()
        self.assertIsNone(self.window.fetch_game)
        self.assertFalse(self.window.toy_window.dragging)
        self.assertFalse(self.window.toy_window.visible)
        self.assertEqual(self.window.games_menu.entrycget(self.window.cancel_fetch_index, "state"), "disabled")

    def test_end_game_marks_the_trip_home_as_a_walk(self):
        game = self.start()
        position = Point(game.origin.x - 140, game.origin.y)
        self.window.motion = replace(self.window.motion, x=float(position.x), y=float(position.y))
        self.window._place(position)
        self.window._cancel_fetch()
        self.assertEqual(self.window.return_target, game.origin)
        self.assertTrue(self.window.ambient_motion.returning_home)

    def test_framed_window_places_ball_at_the_real_label_hand(self):
        self.root.overrideredirect(False)
        self.root.deiconify()
        self.root.update()
        for job in (self.window.frame_job, self.window.state_job, self.window.motion_job):
            self.root.after_cancel(job)
        game = self.start()
        scale = self.window.render_scale
        x, y = game.recovery["offer"][-1] if game.recovery else (96, 130)
        expected = Point(round(self.window.label.winfo_rootx() + x * scale),
                         round(self.window.label.winfo_rooty() + y * scale))
        self.assertEqual(game.ball_position, expected)

    def test_explicit_toy_grab_resumes_pause_without_losing_round_time(self):
        game = self.start()
        before = game.deadline
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102):
            self.window._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=202):
            self.assertTrue(self.window._grab_toy(game.ball_position))
        self.assertFalse(self.window.state.paused)
        self.assertEqual(game.deadline, before + 100)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)

    def test_game_does_not_interrupt_a_meal_and_wakes_before_starting(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._feed_from_menu()
            self.window._start_fetch()
        self.assertIsNone(self.window.fetch_game)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110):
            self.window._advance_state()
            self.window._rest_from_menu()
            self.window._start_fetch()
        self.assertTrue(self.window.pending_fetch)
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.root.after_cancel(self.window.state_job)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=111.7):
            self.window._advance_state()
        self.assertIsNotNone(self.window.fetch_game)

    def test_clicking_an_invited_orange_accepts_even_over_the_head_hit_zone(self):
        self.window.companion = begin(self.window.companion, Action.INVITE_PLAY, 100)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.15):
            self.window._show_current_frame()
            left, top, side = self.window.animator.invite_orange_box()
            self.assertEqual(side, 48)
            self.assertLess(top + side / 2, 115)
            invite_token = self.window.animator.dense_token
            scale = self.window.render_scale
            x = self.window.label.winfo_rootx() + round((left + side / 2) * scale)
            y = self.window.label.winfo_rooty() + round((top + side / 2) * scale)
            event = SimpleNamespace(x_root=x, y_root=y - round(4 * scale))
            self.window._on_press(event)
        self.assertIsNotNone(self.window.fetch_game)
        self.assertEqual(self.window.fetch_game.phase, FetchPhase.READY)
        self.assertEqual(self.window.fetch_game.initial_ball, Point(x, y))
        self.assertEqual(self.window.animator.dense_token, invite_token)
        self.assertEqual(self.window.bond.games, 0)

    @patch("lulu_pet.pet_window.time.monotonic", return_value=101.5)
    def test_manual_pet_drag_cancels_game_without_teleporting_home(self, _clock):
        game = self.start()
        event = SimpleNamespace(x_root=self.window.label.winfo_rootx() + 112,
                                y_root=self.window.label.winfo_rooty() + 160)
        self.window._on_press(event)
        self.assertIs(self.window.fetch_game, game)
        self.window._on_drag(SimpleNamespace(x_root=event.x_root - 35, y_root=event.y_root - 20))
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.return_target)
        self.window._on_release(SimpleNamespace(x_root=event.x_root - 35, y_root=event.y_root - 20))
        self.assertEqual(self.window.bond.games, 0)

    def test_close_destroys_the_toy_window_and_timers(self):
        self.start()
        toy = self.window.toy_window
        self.window.close()
        self.assertTrue(toy.closed)

    def test_familiarity_survives_reopening_and_selects_a_special_greeting(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_preferences(path, Preferences(bond=Bond(games=9)))
            second_root = tk.Tk()
            second_root.withdraw()
            second_root.update_idletasks()
            other = PetWindow(second_root, ASSETS, path)
            try:
                self.assertEqual(other.companion.action, Action.GREET)
                self.assertEqual(other.companion.after, (Action.INVITE_PLAY,))
                self.assertEqual(other.bond.games, 9)
                other._record_bond("pet", 100)
                self.assertEqual(load_preferences(path).bond.pets, 1)
                self.assertEqual(load_preferences(path).bond.games, 9)
            finally:
                other.close()

    def test_familiar_story_is_reachable_before_neglect_and_quiet_suppresses_it(self):
        self.window.bond = Bond(pets=3)
        self.window.state = replace(self.window.state, last_interaction_at=0, mood=PetMood.IDLE)
        self.window.companion = begin(self.window.companion, Action.NONE, 0)
        self.window.companion = replace(self.window.companion, next_story_at=90, next_habit_at=90, story_index=0)
        self.window.director.pools={**self.window.director.pools,"story":{"hat_tilt":1}}
        self.root.after_cancel(self.window.state_job)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=95):
            self.window._advance_state()
        self.assertEqual(self.window.companion.action, Action.HAT_TILT)
        self.window.quiet_var.set(True)
        self.window._toggle_quiet()
        self.assertEqual(self.window.companion.action, Action.NONE)
