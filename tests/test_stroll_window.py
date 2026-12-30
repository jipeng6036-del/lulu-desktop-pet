"""Exercise the regular menu, timer, interruption and preference paths."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_home_position as home
from lulu_pet.companion import Action, begin
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.preferences import load_preferences
from lulu_pet.stroll import StrollPhase


class StrollWindowTests(unittest.TestCase):
    tearDown = home.HomePositionTests.tearDown
    finish_return = home.HomePositionTests.finish_return

    def setUp(self):
        home.HomePositionTests.setUp(self)
        self.root.update()
        self.assertTrue(self.window.label.winfo_ismapped())

    def start(self):
        w = self.window
        w._sync_interaction_menu()
        self.assertEqual(w.interaction_menu.entrycget(w.stroll_menu_index, "label"), "附近走两步")
        w.interaction_menu.invoke(w.stroll_menu_index)
        self.assertIsNotNone(w.stroll)
        self.assertEqual(w.return_target, self.home)
        return w.stroll

    def tick(self, count=1, cursor=None, paint=True):
        w = self.window
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor):
            for i in range(count):
                self.now += 1/30
                w._tick_motion()
                if i % 3 == 0:
                    w._tick_state()
                if paint:
                    w._show_current_frame()
                self.root.update_idletasks()

    def position(self):
        return Point(self.root.winfo_x(), self.root.winfo_y())

    def test_visible_walk_turns_both_ways_glances_and_returns_without_rewards(self):
        w = self.window
        before = w.bond
        trip = self.start()
        clips, glance = set(), []
        for _ in range(240):
            self.tick()
            token = w.animator.gait.last_token
            if token:
                clips.add(token[0])
            if trip.phase == StrollPhase.LOOK:
                self.assertEqual(self.position(), trip.destination)
                ambient = w.last_render_request[12]
                self.assertFalse(ambient.scan)
                glance.append(ambient.head_x * trip.direction)
            self.assertEqual(self.position().y, self.home.y)
            self.assertEqual(w.home_position, self.home)
            if w.stroll is None:
                break
        self.assertEqual(clips, {"gait-left", "gait-right"})
        self.assertGreater(max(glance), 5)
        self.assertLess(min(glance), -3)
        self.assertEqual(self.position(), self.home)
        self.assertIsNone(w.stroll)
        self.assertIsNone(w.return_target)
        self.assertEqual(w.bond, before)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_hover_then_escape_does_not_quit_or_lose_home(self):
        w = self.window
        trip = self.start()
        self.tick(14, Point(0, 0))
        pos = self.position()
        self.tick(13, Point(pos.x+96, pos.y+80))
        self.assertEqual(trip.phase, StrollPhase.NOTICE)
        self.assertTrue(w.ambient_motion.hovering)
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.finish_return()
        self.assertIsNone(w.stroll)

    def test_second_menu_command_recalls_and_a_drag_changes_home(self):
        w = self.window
        self.start()
        self.tick(22)
        w._sync_interaction_menu()
        self.assertEqual(w.interaction_menu.entrycget(w.stroll_menu_index, "label"), "叫噜噜回来")
        w.interaction_menu.invoke(w.stroll_menu_index)
        self.assertEqual(w.stroll.phase, StrollPhase.HOME)
        old = self.position()
        press = SimpleNamespace(x_root=old.x+110, y_root=old.y+140)
        move = SimpleNamespace(x_root=press.x_root-82, y_root=press.y_root-27)
        w._on_press(press)
        self.now += .16
        w._on_drag(move)
        self.assertTrue(w.drag_active)
        self.now += .2
        w._on_release(move)
        self.tick(4)
        self.assertIsNone(w.stroll)
        self.assertIsNone(w.return_target)
        self.assertNotEqual(w.home_position, self.home)
        self.assertEqual(self.position(), w.home_position)
        self.assertEqual(load_preferences(w.settings_path).position, w.home_position)

    def test_pause_freezes_the_route_and_work_switch_calls_it_home(self):
        w = self.window
        self.start()
        self.tick(20)
        pos = self.position()
        self.assertNotEqual(pos, self.home)
        w.paused_var.set(True)
        w._toggle_paused()
        w._on_escape(None)
        self.assertEqual(w.stroll.phase, StrollPhase.OUT)
        self.now += 60
        self.tick(3, paint=False)
        self.assertEqual(self.position(), pos)
        w.paused_var.set(False)
        w._toggle_paused()
        w.work_var.set(True)
        w._toggle_work()
        self.assertIsNone(w.stroll)
        self.finish_return()

    def test_tickle_mid_stroll_waits_for_the_gesture_and_then_returns_home(self):
        w = self.window
        self.start()
        self.tick(55)
        pos = self.position()
        self.assertNotEqual(pos, self.home)
        press = SimpleNamespace(x_root=pos.x+110, y_root=pos.y+140)
        w._on_press(press)
        w._on_release(press)
        self.assertIsNotNone(w.body_tap_at)
        self.tick(4)
        self.assertEqual(self.position(), pos)
        w._on_double_click(press)
        w._on_release(press)
        self.assertEqual(w.companion.action, Action.TICKLE)
        self.assertEqual(w.return_target, self.home)
        self.tick(8)
        self.assertEqual(self.position(), pos)
        self.finish_return()

    def test_menu_gesture_retains_the_way_back(self):
        w = self.window
        self.start()
        self.tick(28)
        self.assertNotEqual(self.position(), self.home)
        w._highfive_from_menu()
        self.assertIsNone(w.stroll)
        self.assertEqual(w.return_target, self.home)
        self.assertEqual(w.companion.action, Action.HIGHFIVE)
        self.finish_return()

    def test_stroll_does_not_expire_a_manual_rest_early_or_lose_the_return(self):
        w = self.window
        self.start()
        self.tick(26)
        pos = self.position()
        self.assertNotEqual(pos, self.home)
        w._rest_from_menu()
        self.assertEqual(w.return_target, self.home)
        self.assertEqual(w.companion.action, Action.SLEEP)
        self.now += 18
        self.tick(5)
        self.assertEqual(w.companion.action, Action.SLEEP)
        self.assertEqual(self.position(), pos)
        self.now += 2
        self.finish_return()

    def test_workspace_and_busy_actions_are_checked_at_invocation(self):
        w = self.window
        for key in ("work_mode", "quiet_mode", "paused"):
            with self.subTest(key=key):
                saved = w.state
                w.state = replace(saved, **{key: True})
                w._stroll_from_menu()
                self.assertIsNone(w.stroll)
                w.state = saved
        for action in (Action.FEED, Action.WAKE, Action.CUP_ENTER):
            w.companion = begin(w.companion, action, self.now)
            w._stroll_from_menu()
            self.assertIsNone(w.stroll)
        w.companion = begin(w.companion, Action.NONE, self.now)
        area = Rect(0, 0, 235, 300)
        w.region = DesktopRegion((Display("main", area, area, 1, True),))
        w._apply_desktop_options(100, "main", True, False)
        self.root.update_idletasks()
        w._sync_interaction_menu()
        self.assertEqual(w.interaction_menu.entrycget(w.stroll_menu_index, "state"), "disabled")
        self.assertIn("空间", w.interaction_menu.entrycget(w.stroll_menu_index, "label"))
        w._stroll_from_menu()
        self.assertIsNone(w.stroll)

    def test_autonomous_walk_is_rare_and_preserves_the_users_inactivity_clock(self):
        w = self.window
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=self.now-45)
        before = w.state.last_interaction_at
        self.tick(1, Point(0, 0), paint=False)
        w.ambient_motion.far_since = self.now-22
        w.companion = replace(w.companion, next_habit_at=self.now, habit_index=2)
        with patch.object(w.director, "choose", return_value=Action.IDLE_LOOK):
            w._tick_state()
        self.assertIsNotNone(w.stroll)
        self.assertEqual(w.state.last_interaction_at, before)
        self.tick(220, Point(0, 0), paint=False)
        self.assertIsNone(w.stroll)
        self.assertEqual(w.state.last_interaction_at, before)
        self.assertEqual(self.position(), self.home)
        self.tick(17*30, Point(0, 0), paint=False)
        self.assertGreater(self.now-w.ambient_motion.far_since, 15)
        w.companion = replace(w.companion, next_habit_at=self.now)
        with patch.object(w.director, "choose", return_value=Action.IDLE_LOOK):
            w._tick_state()
        self.assertIsNone(w.stroll)
        self.assertEqual(w.companion.action, Action.IDLE_LOOK)
