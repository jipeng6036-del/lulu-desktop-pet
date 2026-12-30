import ctypes
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.companion import Action, begin, sleep
from lulu_pet.displays import Rect
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.minigames import Hoop
from lulu_pet.movement import Motion, Point
from lulu_pet.pet_window import PetWindow
from lulu_pet.window_styles import NativeMouseState
from window_test_support import capture_callback_errors


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"


class OrangeRelayWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, ASSETS)
        self.root.deiconify()
        self.root.update_idletasks()
        self.errors = capture_callback_errors(self.root)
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

    def test_late_hover_uses_the_painted_toy_and_delays_neither_score_nor_escape(self):
        w = self.window
        with patch("time.monotonic", return_value=100):
            w._start_fetch()
        game = w.fetch_game
        game.delivered = True
        game._enter(FetchPhase.DELIVER, 101)
        w._advance_fetch(103.2, 1/30)
        self.root.update()
        toy = w.toy_window
        center = game.ball_position
        outside = Point(toy.label.winfo_rootx(), toy.label.winfo_rooty())
        self.assertFalse(toy.over_orange(outside))
        self.assertTrue(toy.over_orange(center))
        self.assertIsNone(toy.over_orange(None))
        self.assertEqual(w.bond.games, 1)
        for now, pointer in ((103.3, outside), (103.75, center), (103.91, center), (104.15, center)):
            with patch("time.monotonic", return_value=now), patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: pointer):
                w._tick_motion()
            self.root.update_idletasks()
        self.assertIs(w.fetch_game, game)
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        self.assertEqual(w.bond.games, 1)
        self.assertTrue(toy.visible)
        w._cancel_fetch()
        self.assertIsNone(w.fetch_game)
        self.assertFalse(toy.visible)
        self.assertEqual(w.bond.games, 1)

    def test_losing_capture_during_delivery_then_space_accepts_without_another_throw(self):
        self.check_interrupted_delivery(release_first=False)

    def check_interrupted_offer_pose(self, mode, *, reduced=False):
        w = self.window
        w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=reduced))
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._start_fetch(mode)
            game = w.fetch_game
            if mode == "fetch":
                self.assertTrue(w._grab_toy(game.ball_position))
                w._release_toy(game.ball_position)
            now, _ = self.drive_to_delivery(now)
            now += .65
            w._advance_fetch(now, 1/30)
            w._show_current_frame()
            ball = game.ball_position
            shown = w.animator.dense_token
            self.assertEqual(shown[0], "deliver" if reduced else "recovery-offer")
            pose = w.last_actor_pose.tobytes()
            for held in (.10, .43):
                now += .02
                self.assertTrue(w._grab_toy(ball))
                w._drag_toy(Point(ball.x+50, ball.y-20))
                now += held
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.assertEqual(w.animator.dense_token[0], "recovery-game-release")
                self.assertIsNone(w.animator.gesture_exit)
                now += .003
                w._abort_toy_drag()
                self.assertEqual(game.phase, FetchPhase.DELIVER)
                self.assertEqual(game.ball_position, ball)
                self.assertIsNone(w.animator.gesture_exit)
                self.assertEqual(w.animator.dense_token, shown)
                self.assertTrue(w.last_actor_pose.tobytes() == pose)
                self.assertEqual((w.bond.games, game.round_index), (1, 0))

    def test_two_lost_grabs_restore_the_visible_fetch_offer_and_orange_together(self):
        self.check_interrupted_offer_pose("fetch")

    def test_two_lost_grabs_restore_the_visible_roll_offer_and_orange_together(self):
        self.check_interrupted_offer_pose("roll")

    def test_reduced_motion_does_not_lose_the_carry_settle_when_restoring_an_offer(self):
        self.check_interrupted_offer_pose("fetch", reduced=True)

    def test_a_new_throw_starts_from_rest_but_an_interrupted_grip_resumes_the_chase(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._start_fetch()
            game = w.fetch_game
            game._enter(FetchPhase.CHASE, now)
            moving = w.motion = Motion(game.origin.x, game.origin.y, 240, 50)
            ball = game.ball_position
            self.assertTrue(w._grab_toy(ball))
            now += .12
            w._abort_toy_drag()
            self.assertEqual(w.motion, moving)
            self.assertTrue(w._grab_toy(ball))
            now += .1
            w._release_toy(Point(ball.x-90, ball.y-20))
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertLess(game.body.velocity.x, 0)
            self.assertEqual(w.motion, Motion(moving.x, moving.y))

    def test_simplified_pickup_drops_the_previous_chase_velocity_before_turning_back(self):
        w = self.window
        w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=True))
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._start_fetch()
            game = w.fetch_game
            self.assertIsNone(game.recovery)
            position = game.pet_area.clamp(Point(game.origin.x-110, game.origin.y), *game.pet_size)
            self.assertLess(position.x, game.origin.x)
            w._place(position)
            self.root.update_idletasks()
            w.motion = Motion(position.x, position.y, -240, 0)
            game.pickup_start = game.ball_position
            game._enter(FetchPhase.PICKUP, now)
            now += .85
            w._advance_fetch(now, 1/30)
            self.assertEqual(game.phase, FetchPhase.CARRY)
            self.assertGreater(w.motion.x, position.x)
            self.assertGreater(w.motion.vx, 0)

    def test_lost_basket_drag_returns_the_ball_and_ready_pose_in_the_same_callback(self):
        self.check_basket_reset(lost=True)

    def test_short_basket_drag_returns_the_ball_and_ready_pose_before_the_next_tick(self):
        self.check_basket_reset(lost=False)

    def check_basket_reset(self, *, lost):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._start_fetch("basket")
            game = w.fetch_game
            w._advance_fetch(now, 1/30)
            self.root.update()
            ball = game.ball_position
            self.assertTrue(w._grab_toy(ball))
            now += .15
            point = Point(ball.x-75, ball.y-30) if lost else Point(ball.x+2, ball.y)
            w._drag_toy(point)
            w._advance_fetch(now, 1/30)
            w._show_current_frame()
            self.root.update_idletasks()
            self.assertEqual(w.animator.last_action, "recovery-tracking")
            if lost:
                w._abort_toy_drag()
            else:
                w._release_toy(point)
            self.assertEqual(game.phase, FetchPhase.READY)
            self.assertEqual(game.ball_position, ball)
            self.assertEqual(game.basket.shots, 0)
            self.assertEqual(w.animator.last_action, "recovery-ready")
            if sys.platform == "win32":
                self.assertTrue(w.toy_window.over_orange(ball))

    def shrink_work_area(self):
        w = self.window
        w._place(Point(80, 200))
        self.root.update()
        self.assertTrue(w.label.winfo_viewable())
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w.motion = Motion(x, y)
        area = Rect(x+44, y-100, 1100, 740)
        w.region = replace(w.region, displays=(replace(w.region.primary, work=area),))
        return Point(area.x, y)

    def test_basket_layout_uses_the_current_work_area_before_placing_the_hoop(self):
        w = self.window
        corrected = self.shrink_work_area()
        with patch("time.monotonic", new=lambda: 100.):
            w._start_fetch("basket")
            self.root.update_idletasks()
        self.assertEqual(w.fetch_game.origin, corrected)
        self.assertEqual(w.basket_game.hoop, Hoop.on_display(w.region.primary.work, corrected, w.render_scale))
        self.assertEqual((w.game_card.actor.x, w.game_card.actor.y), (corrected.x, corrected.y))

    def test_the_invited_orange_moves_with_its_owner_if_the_work_area_shrinks(self):
        w = self.window
        corrected = self.shrink_work_area()
        w.companion = begin(w.companion, Action.INVITE_PLAY, 100.)
        with patch("time.monotonic", new=lambda: 102.15):
            w._show_current_frame()
            left, top, side = w.animator.invite_orange_box()
            self.assertGreater(side, 0)
            w._start_fetch()
            self.root.update()
        self.assertEqual(w.fetch_game.origin, corrected)
        self.assertEqual(w.fetch_game.initial_ball, Point(
            w.label.winfo_rootx()+round((left+side/2)*w.render_scale),
            w.label.winfo_rooty()+round((top+side/2)*w.render_scale)))

    def check_leaving_the_bottom_edge(self, *, expire):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now), patch("lulu_pet.pet_window.desktop_pointer", new=lambda *_: None):
            w._start_fetch()
            game = w.fetch_game
            self.assertGreater(game.canvas_gutter, 0)
            game._enter(FetchPhase.CHASE, now)
            work = game.pet_area
            floor = work.bottom-game.pet_size[1]
            actor = Point(game.origin.x, floor+game.canvas_gutter)
            w.motion = Motion(actor.x, actor.y, 0, 90)
            w._place(game.window_position(actor))
            self.root.update_idletasks()
            if expire:
                now = game.deadline+.1
                w._advance_fetch(now, 1/30)
            else:
                w._cancel_fetch()
            self.assertIsNone(w.fetch_game)
            self.assertEqual(w.motion, Motion(actor.x, floor))
            for _ in range(5):
                now += 1/30
                w._tick_motion()
                self.root.after_cancel(w.motion_job)
                self.root.update_idletasks()
                self.assertLessEqual(self.root.winfo_y()+game.pet_size[1], work.bottom)

    def test_cancelling_a_floor_pickup_never_moves_the_window_under_the_taskbar(self):
        self.check_leaving_the_bottom_edge(expire=False)

    def test_expiring_at_the_floor_does_not_keep_the_inner_sprite_offset(self):
        self.check_leaving_the_bottom_edge(expire=True)

    def check_handoff_before_idle(self, native):
        w = self.window
        now = 100.
        w._now = lambda: now
        w._start_fetch()
        game, toy = w.fetch_game, w.toy_window
        game.delivered = True
        game._enter(FetchPhase.DELIVER, 101.)
        now = 103.2
        w._advance_fetch(now, 1/30)
        self.root.update()
        ball = game.ball_position
        abandoned = Point(ball.x-65, ball.y)
        for now, cursor in ((103.4, abandoned), (103.76, ball), (103.94, ball)):
            w._advance_fetch(now, 1/30, cursor)
        self.assertIsNotNone(game.handoff.entered_at)
        self.assertFalse(game.handoff.confirmed)
        event = SimpleNamespace(x=toy.image.width()//2, y=toy.image.height()//2, x_root=ball.x, y_root=ball.y)
        with patch("lulu_pet.toy_window.native_mouse_state", return_value=NativeMouseState(ball, True, 1, None)):
            toy._press(event)
            toy._drag(SimpleNamespace(x_root=abandoned.x, y_root=abandoned.y))
        self.root.update_idletasks()
        self.assertEqual(game.ball_position, abandoned)
        if not native:
            toy._move_native = None
        now = 104.1
        # A timer can run immediately after the release, before the next Map
        # / Configure. The abandoned pointer must not extend the new offer.
        with patch("lulu_pet.toy_window.native_mouse_state", return_value=NativeMouseState(abandoned, False, 2, None)):
            toy._release(SimpleNamespace(x_root=abandoned.x, y_root=abandoned.y))
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        self.assertEqual(game.ball_position, ball)
        self.assertFalse(toy.over_orange(abandoned))
        if native:
            self.assertTrue(toy.over_orange(ball))
        now += .08
        w._advance_fetch(now, .08, abandoned)
        self.assertFalse(game.handoff.confirmed)
        self.assertFalse(game.active)
        self.assertTrue(game.success)
        self.assertEqual(w.bond.games, 1)

    @unittest.skipUnless(sys.platform == "win32", "Win32 immediate window move")
    def test_aborted_offer_reaches_the_original_hand_before_the_next_timer(self):
        self.check_handoff_before_idle(native=True)

    def test_pending_tk_geometry_cannot_extend_a_cancelled_offer_at_the_old_position(self):
        self.check_handoff_before_idle(native=False)

    def test_queued_release_after_foreground_change_does_not_start_another_round(self):
        self.check_interrupted_delivery(release_first=True)

    def check_interrupted_delivery(self, *, release_first):
        w = self.window
        self.root.update()
        with patch("time.monotonic", return_value=100):
            w._start_fetch()
        game, toy = w.fetch_game, w.toy_window
        game.advance(101.3, game.origin)
        self.release_orange(101.4)
        now, _ = self.drive_to_delivery(101.6)
        self.assertEqual(w.bond.games, 1)
        self.root.update()
        self.assertTrue(toy.label.winfo_viewable())
        ball = game.ball_position
        event = SimpleNamespace(x=toy.image.width()//2, y=toy.image.height()//2, x_root=ball.x, y_root=ball.y)
        with patch("time.monotonic", return_value=now+.1), patch(
            "lulu_pet.toy_window.native_mouse_state", return_value=NativeMouseState(ball, True, 1, None)
        ):
            toy._press(event)
            self.assertTrue(toy.dragging)
            toy._drag(SimpleNamespace(x_root=ball.x-65, y_root=ball.y))
            self.assertNotEqual(game.ball_position, ball)
            if not release_first:
                toy.window.after_cancel(toy._drag_job)
        with patch("time.monotonic", return_value=now+.2), patch(
            "lulu_pet.toy_window.native_mouse_state", return_value=NativeMouseState(ball, not release_first, 2, None)
        ):
            if release_first:
                toy._release(SimpleNamespace(x_root=ball.x-65, y_root=ball.y))
            else:
                toy._poll_drag(toy._gesture)
            self.assertFalse(toy.dragging)
            self.assertEqual(game.phase, FetchPhase.DELIVER)
            self.assertEqual(game.ball_position, ball)
            self.assertTrue(w._orange_space())
        self.assertEqual(game.round_index, 0)
        self.assertTrue(game.success)
        self.assertIsNone(w.fetch_game)
        self.assertEqual(w.bond.games, 1)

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

    def test_losing_capture_in_midair_restores_the_toy_and_recovers_without_space(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now), patch("lulu_pet.pet_window.choose_variant", new=lambda *_: "plain"):
            w.games_menu.invoke("玩丢橘子")
            game, toy = w.fetch_game, w.toy_window
            now += 1.3
            w._advance_fetch(now, 1/30)
            self.assertTrue(w._grab_toy(game.ball_position))
            now += .12
            point = game.ball_position
            w._release_toy(Point(point.x-75, point.y-44))
            for _ in range(8):
                now += 1/30
                w._advance_fetch(now, 1/30)
            self.root.update()
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            shown = game.ball_position
            mid = toy.image.width()//2
            press = SimpleNamespace(x=mid, y=mid, x_root=shown.x, y_root=shown.y, time=500)
            with patch("lulu_pet.toy_window.native_mouse_state",
                       return_value=NativeMouseState(shown, True, 4, None)):
                toy._press(press)
            self.assertTrue(toy.dragging)
            now += .1
            moved = SimpleNamespace(x_root=shown.x-80, y_root=shown.y-15, time=590)
            toy._drag(moved)
            self.assertNotEqual(game.ball_position, shown)
            now += .1
            toy.window.after_cancel(toy._drag_job)
            with patch("lulu_pet.toy_window.native_mouse_state",
                       return_value=NativeMouseState(shown, True, 6, None)):
                toy._poll_drag(toy._gesture)
            self.root.update_idletasks()
            self.assertFalse(toy.dragging)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertEqual(Point(toy.window.winfo_rootx()+mid, toy.window.winfo_rooty()+mid), shown)
            self.assertIsNone(w.game_card)
            self.assertEqual(w.bond.games, 0)
            toy._release(moved)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
        _, phases = self.drive_to_delivery(now)
        self.assertTrue({"chase", "pickup", "carry", "deliver"} <= phases)
        self.assertEqual(game.last_pet, game.origin)
        self.assertEqual(game.round_index, 0)
        self.assertEqual(w.bond.games, 1)

    def test_regrabbing_a_grounded_orange_never_replays_a_handoff_during_the_chase(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w.games_menu.invoke("玩滚橘子")
            game = w.fetch_game
            for _ in range(100):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.root.update_idletasks()
                if game.phase == FetchPhase.CHASE and now-game.phase_at > .12:
                    break
            self.assertEqual(game.phase, FetchPhase.CHASE)
            self.assertTrue(w.animator.dense_token[0].startswith("gait-"))
            self.assertTrue(w._grab_toy(game.ball_position))
            now += .04
            w._advance_fetch(now, .04)
            w._show_current_frame()
            first = self.root.winfo_x()
            now += .03
            w._abort_toy_drag()
            for _ in range(6):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.root.update_idletasks()
                self.assertIsNone(w.animator.gesture_exit)
                self.assertTrue(w.animator.dense_token[0].startswith("gait-"))
            self.assertNotEqual(self.root.winfo_x(), first)

    def test_losing_a_second_grab_cannot_rewind_the_displayed_release(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w.games_menu.invoke("玩滚橘子")
            game = w.fetch_game
            game.delivered = True
            game._enter(FetchPhase.DELIVER, now)
            now += .6
            w._advance_fetch(now, 1/30)
            w._show_current_frame()
            ball = game.ball_position
            self.assertTrue(w._grab_toy(ball))
            now += .05
            w._release_toy(Point(ball.x+game.roll_direction*40, ball.y))
            now += .05
            w._advance_fetch(now, .05)
            w._show_current_frame()
            point = game.ball_position
            self.assertTrue(w._grab_toy(point))
            for _ in range(15):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
            shown = w.animator.dense_token
            self.assertEqual(shown, ("recovery-game-release", 15))
            w._abort_toy_drag()
            self.assertEqual(w.animator.dense_token, shown)
            self.assertEqual(game.ball_position, point)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            for _ in range(7):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                if game.phase == FetchPhase.FLIGHT:
                    self.assertEqual(w.animator.dense_token, shown)
            self.assertEqual(game.phase, FetchPhase.CHASE)
            self.assertIsNone(w.animator.gesture_exit)

    def test_fast_second_roll_still_lowers_the_paws_before_running(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w.games_menu.invoke("玩滚橘子")
            game = w.fetch_game
            game.delivered = True
            game._enter(FetchPhase.DELIVER, now)
            now += .6
            w._advance_fetch(now, 1/30)
            w._show_current_frame()
            ball = game.ball_position
            self.assertTrue(w._grab_toy(ball))
            w._show_current_frame()
            self.assertEqual(w.animator.dense_token, ("recovery-game-release", 0))
            now += .05
            w._release_toy(Point(ball.x+game.roll_direction*40, ball.y))
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertEqual(game.round_index, 1)
            for _ in range(20):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.root.update_idletasks()
                if game.phase == FetchPhase.CHASE:
                    break
            self.assertEqual(game.phase, FetchPhase.CHASE)
            self.assertIsNone(w.animator.gesture_exit)
            self.assertTrue(w.animator.dense_token[0].startswith("gait-"))

    def test_interrupted_push_immediately_restores_the_displayed_paw_and_orange_together(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w.games_menu.invoke("玩滚橘子")
            game = w.fetch_game
            seen = []
            for _ in range(96):
                now += 1/30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.root.update_idletasks()
                if game.phase not in {FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH,
                                      FetchPhase.ROLL_PUSH, FetchPhase.FLIGHT}:
                    break
                if now-game.phase_at < .14 or game.phase in seen:
                    continue
                phase = game.phase
                before = w.animator.dense_token
                point = game.ball_position
                self.assertEqual(before[0], game.roll_presentation()[0])
                self.assertTrue(w._grab_toy(point))
                now += .07
                w._show_current_frame()
                w._abort_toy_drag()
                self.assertEqual(game.phase, phase)
                self.assertEqual(game.ball_position, point)
                self.assertFalse(w.animator.exit_segments)
                self.assertEqual(w.animator.dense_token, before)
                seen.append(phase)
        self.assertEqual(seen, [FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH,
                                FetchPhase.ROLL_PUSH, FetchPhase.FLIGHT])

    def test_lost_capture_mid_roll_restores_the_toy_then_delivers_once_without_more_input(self):
        w = self.window
        now = 100.
        with patch("lulu_pet.pet_window.time.monotonic", side_effect=lambda: now):
            w.games_menu.invoke("玩滚橘子")
            game, toy = w.fetch_game, w.toy_window
            for tick in range(90):
                now = 100 + tick / 30
                w._advance_fetch(now, 1/30)
                w._show_current_frame()
                self.root.update_idletasks()
                if game.phase == FetchPhase.FLIGHT and now-game.phase_at > .14:
                    break
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.root.update()
            self.assertTrue(toy.free_drag)
            self.assertTrue(toy.label.winfo_viewable())
            shown = game.ball_position
            previous = game.roll_presentation()
            size = toy.image.width() // 2
            event = SimpleNamespace(x=size, y=size, x_root=shown.x, y_root=shown.y)
            with patch("lulu_pet.toy_window.native_mouse_state",
                       return_value=NativeMouseState(shown, True, 17, None)):
                toy._press(event)
            self.assertTrue(toy.dragging)
            self.assertIsNotNone(toy._drag_job)
            now += .1
            moved = SimpleNamespace(x_root=shown.x-game.roll_direction*90, y_root=shown.y-30)
            toy._drag(moved)
            self.assertNotEqual(game.ball_position, shown)
            now += .1
            toy.window.after_cancel(toy._drag_job)
            with patch("lulu_pet.toy_window.native_mouse_state",
                       return_value=NativeMouseState(shown, True, 29, None)):
                toy._poll_drag(toy._gesture)
            self.assertFalse(toy.dragging)
            self.assertIsNone(toy._drag_job)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertEqual(game.ball_position, shown)
            self.assertEqual(game.roll_presentation(), previous)
            self.root.update_idletasks()
            self.assertEqual(Point(toy.window.winfo_rootx()+size, toy.window.winfo_rooty()+size), shown)
            self.assertEqual(w.bond.games, 0)
            toy._release(moved)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertEqual(game.round_index, 0)
        _, phases = self.drive_to_delivery(now)
        self.assertTrue({"chase", "pickup", "carry", "deliver"} <= phases)
        self.assertEqual(game.last_pet, game.origin)
        self.assertEqual(w.bond.games, 1)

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
