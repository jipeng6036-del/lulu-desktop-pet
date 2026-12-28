import ctypes
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.companion import Action, sleep
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.movement import Point
from lulu_pet.pet_window import PetWindow
from lulu_pet.window_styles import NativeMouseState


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"


class OrangeRelayWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, ASSETS)
        self.root.deiconify()
        self.root.update_idletasks()
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(error)
        for job in (self.window.frame_job, self.window.motion_job, self.window.state_job):
            self.root.after_cancel(job)

    def tearDown(self):
        self.window.close()
        self.assertEqual(self.errors, [])

    def release_orange(self, now, distance=100):
        game = self.window.fetch_game
        point = game.ball_position
        toy = self.window.toy_window
        side = toy.image.width()
        event = SimpleNamespace(x=side // 2, y=side // 2, x_root=point.x, y_root=point.y)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            toy._press(event)
        self.assertTrue(toy.dragging)
        moved = SimpleNamespace(x_root=point.x - distance, y_root=point.y - 40)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 0.1):
            toy._drag(moved)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 0.2):
            toy._release(moved)
        self.assertIsNone(toy.label.grab_current())

    def drive_to_delivery(self, now):
        game = self.window.fetch_game
        phases = set()
        for tick in range(700):
            timestamp = now + tick / 30
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp):
                self.window._advance_fetch(timestamp, 1 / 30)
                self.window._show_current_frame()
            self.root.update_idletasks()
            phases.add(game.phase.value)
            if game.phase == FetchPhase.DELIVER:
                return timestamp, phases
            if not game.active:
                break
        self.fail(f"Round never delivered: {phases}")

    def test_actual_toy_callbacks_relay_two_fetch_rounds_and_award_each_once(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch()
        game = self.window.fetch_game
        home = self.window.home_position
        game.advance(101.3, game.origin)
        self.release_orange(101.4)
        now, _ = self.drive_to_delivery(101.6)
        self.assertEqual(self.window.bond.games, 1)
        self.release_orange(now + 0.1)
        self.assertIs(self.window.fetch_game, game)
        self.assertFalse(self.window.fetch_awarded)
        self.assertEqual(game.round_index, 1)
        now, _ = self.drive_to_delivery(now + 0.3)
        self.assertEqual(self.window.bond.games, 2)
        for tick in range(5):
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now + tick / 30):
                self.window._advance_fetch(now + tick / 30, 1 / 30)
        self.assertEqual(self.window.bond.games, 2)
        self.assertEqual(self.window.home_position, home)

    def test_fetch_space_follows_the_short_arc_and_waits_for_a_fresh_press_at_delivery(self):
        w = self.window
        w.companion = sleep(w.companion, 100)
        now = 100.2
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch()
            self.assertTrue(w.pending_fetch)
            self.assertIsNone(w.fetch_game)
            w.label.focus_force()
            self.root.update()
            w.label.event_generate("<KeyPress-space>")
            now = 102
            w._advance_state()
            self.root.after_cancel(w.state_job)
            game = w.fetch_game
            w._advance_fetch(now, 1/30)
            self.assertEqual(game.phase, FetchPhase.READY)
            self.assertIn("空格", w.game_card.key[1])
            w.label.event_generate("<KeyPress-space>")
            self.assertEqual(game.phase, FetchPhase.READY)
            w.label.event_generate("<KeyRelease-space>")
            now += 4.2
            w._advance_fetch(now, 1/30)
            self.assertIsNone(w.game_card)
            w.label.event_generate("<KeyPress-space>")
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertAlmostEqual(abs(game.body.velocity.x), 260*game.scale)
            self.assertAlmostEqual(game.body.velocity.y, -210*game.scale)
            self.assertFalse(w.toy_window.dragging)
            self.assertIsNone(w.toy_window.label.grab_current())
            now, phases = self.drive_to_delivery(now)
            self.assertTrue({"chase", "pickup", "carry", "deliver"} <= phases)
            self.assertIn("空格", w.game_card.key[1])
            w.label.event_generate("<KeyPress-space>")
            self.assertEqual(game.phase, FetchPhase.DELIVER)
            w.label.event_generate("<KeyRelease-space>")
            w.label.event_generate("<KeyPress-space>")
            w.label.event_generate("<KeyRelease-space>")
            self.assertIsNone(w.fetch_game)
            self.assertTrue(game.success)
            self.assertEqual(w.bond.games, 1)
            self.assertIsNone(w.game_card)

    def test_fetch_key_never_takes_over_a_mouse_drag_or_an_expired_offer(self):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch()
            game = w.fetch_game
            w.label.focus_force()
            self.root.update()
            now += 1.3
            w._advance_fetch(now, 1/30)
            self.assertTrue(w._grab_toy(game.ball_position))
            self.assertTrue(w._game_key("space"))
            self.assertEqual(game.phase, FetchPhase.DRAGGING)
            w._abort_toy_drag()
            self.assertEqual(game.phase, FetchPhase.READY)
            now = game.deadline+.01
            self.assertTrue(w._game_key("space"))
            self.assertIsNone(w.fetch_game)
            self.assertIsNone(w.game_card)
            self.assertEqual(w.bond.games, 0)

    def test_pause_cancels_an_active_throw_drag_and_ignores_late_release(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch()
        game = self.window.fetch_game
        self.window._advance_fetch(101.3, 1 / 30)
        self.root.update_idletasks()
        toy = self.window.toy_window
        point = game.ball_position
        center = toy.image.width() // 2
        event = SimpleNamespace(x=center, y=center, x_root=point.x, y_root=point.y)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.4), \
                patch("lulu_pet.toy_window.native_mouse_state",
                      return_value=NativeMouseState(point, True, 1, None)):
            toy._press(event)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        self.window.paused_var.set(True)
        self.window._toggle_paused()
        toy._release(SimpleNamespace(x_root=point.x - 100, y_root=point.y - 80))
        self.window.paused_var.set(False)
        self.window._toggle_paused()
        self.assertIsNone(self.window.fetch_game)
        self.assertFalse(game.success)
        self.assertFalse(toy.dragging)
        self.assertIsNone(toy.label.grab_current())

    @unittest.skipUnless(sys.platform == "win32", "Win32 native orange movement")
    def test_fast_cross_window_motion_moves_the_native_orange_before_next_frame(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch()
        game = self.window.fetch_game
        self.window._advance_fetch(101.3, 1 / 30)
        self.root.update_idletasks()
        toy = self.window.toy_window
        start = game.ball_position
        side = toy.image.width()
        event = SimpleNamespace(x=side // 2, y=side // 2, x_root=start.x, y_root=start.y)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.4), \
                patch("lulu_pet.toy_window.native_mouse_state",
                      return_value=NativeMouseState(start, True, 1, None)):
            toy._press(event)
        work = self.window.region.for_point(start).work
        end = Point(work.x + work.width // 4, work.y + work.height // 3)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.5):
            toy._drag(SimpleNamespace(x_root=end.x, y_root=end.y))

        get_rect = ctypes.WinDLL("user32", use_last_error=True).GetWindowRect
        get_rect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        get_rect.restype = wintypes.BOOL
        rect = wintypes.RECT()
        self.assertTrue(get_rect(int(toy.window.wm_frame(), 16), ctypes.byref(rect)))
        self.assertEqual(game.ball_position, end)
        self.assertEqual(Point(rect.left + side // 2, rect.top + side // 2), end)

    def test_roll_menu_pushes_then_chases_and_carries_without_input_in_work_mode(self):
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.work_var.set(True)
        menu = self.window.games_menu
        index = next(i for i in range(menu.index("end") + 1)
                     if menu.type(i) == "command" and menu.entrycget(i, "label") == "玩滚橘子")
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            menu.invoke(index)
        self.assertEqual(self.window.fetch_game.mode, "roll")
        home = self.window.home_position
        game = self.window.fetch_game
        phases = set()
        initial = game.ball_position
        last_ball = initial
        carry_x = []
        travelled = 0
        for tick in range(500):
            now = 100 + tick / 30
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
                self.window._advance_fetch(now, 1 / 30)
                self.window._show_current_frame()
            self.root.update_idletasks()
            phases.add(game.phase)
            if game.phase in {FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH}:
                self.assertEqual(game.ball_position, initial)
            elif game.phase in {FetchPhase.ROLL_PUSH, FetchPhase.FLIGHT, FetchPhase.CHASE}:
                self.assertGreaterEqual((game.ball_position.x - last_ball.x) * game.roll_direction, 0)
                last_ball = game.ball_position
                travelled = max(travelled, abs(game.last_pet.x - game.origin.x))
            elif game.phase == FetchPhase.CARRY:
                self.assertFalse(game.delivered)
                self.assertFalse(self.window.toy_window.visible)
                carry_x.append(game.last_pet.x)
            if game.delivered:
                break
        self.assertTrue({FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH, FetchPhase.ROLL_PUSH,
                         FetchPhase.FLIGHT, FetchPhase.CHASE, FetchPhase.PICKUP, FetchPhase.CARRY,
                         FetchPhase.DELIVER} <= phases)
        self.assertGreater(travelled, 100 * game.scale)
        self.assertEqual(last_ball, game.pickup_start)
        self.assertGreater(len(set(carry_x)), 3)
        self.assertEqual(game.last_pet, game.origin)
        self.assertTrue(self.window.toy_window.visible)
        self.assertEqual(self.window.bond.games, 1)
        self.assertTrue(self.window.state.work_mode)
        self.assertEqual(self.window.home_position, home)
        self.window.games_menu.invoke(self.window.cancel_fetch_index)
        self.assertIsNone(self.window.fetch_game)

    def test_roll_pauses_in_place_then_cancel_allows_a_new_menu_round(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch("roll")
        game = self.window.fetch_game
        for tick in range(84):
            self.window._advance_fetch(100 + tick / 30, 1 / 30)
            self.root.update_idletasks()
        self.assertEqual(game.phase, FetchPhase.CHASE)
        paused_ball = game.ball_position
        paused_pet = game.last_pet
        paused_deadline = game.deadline
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.8):
            self.window.paused_var.set(True)
            self.window._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=200):
            self.window._advance_motion()
            self.assertIsNone(self.window.motion_job)
        self.assertEqual(game.ball_position, paused_ball)
        self.assertEqual(game.last_pet, paused_pet)
        self.assertEqual(game.phase, FetchPhase.CHASE)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=202.8):
            self.window.paused_var.set(False)
            self.window._toggle_paused()
            self.assertIn(self.window.motion_job, self.root.tk.call("after", "info"))
            self.assertAlmostEqual(game.deadline, paused_deadline + 100)
            self.window.games_menu.invoke(self.window.cancel_fetch_index)
            self.assertFalse(game.success)
            self.assertFalse(self.window.toy_window.visible)
            self.window._start_fetch("roll")
        if self.window.pending_fetch:
            for tick in range(1, 15):
                with patch("lulu_pet.pet_window.time.monotonic", return_value=202.8 + tick / 30):
                    self.window._show_current_frame()
                    self.root.after_cancel(self.window.state_job)
                    self.window._advance_state()
                if self.window.fetch_game is not None:
                    break
        self.assertIsNotNone(self.window.fetch_game)
        self.assertIsNot(self.window.fetch_game, game)
        self.assertEqual(self.window.fetch_game.phase, FetchPhase.ROLL_LOOK)
        self.assertEqual(self.window.bond.games, 0)

    def test_rolling_request_wakes_first_and_does_not_turn_into_fetch(self):
        self.window.companion = sleep(self.window.companion, 100)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.2):
            self.window._start_fetch("roll")
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.assertIsNone(self.window.fetch_game)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.assertEqual(self.window.fetch_game.mode, "roll")

    def test_ball_rotation_uses_fixed_size_cached_frames_and_keeps_opaque_center(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch("roll")
        toy = self.window.toy_window
        first = toy.image
        toy.show(self.window.fetch_game.ball_position, 1.0)
        self.assertIsNot(toy.image, first)
        self.assertEqual((toy.image.width(), toy.image.height()), (first.width(), first.height()))
        center = toy.image.width() // 2
        self.assertFalse(toy.label.tk.getboolean(toy.label.tk.call(str(toy.image), "transparency", "get", center, center)))
        self.assertEqual(len(toy.rotation_frames), 18)
