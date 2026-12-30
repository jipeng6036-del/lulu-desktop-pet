"""A trip to the cursor, an orange or the cushion must not move home."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop
from lulu_pet.companion import Action, begin, sleep
from lulu_pet.ground_geometry import ground_anchor
from lulu_pet.movement import Motion, Point
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import load_preferences
from lulu_pet.session_presence import SessionPresence
from window_test_support import display_provider


class HomePositionTests(unittest.TestCase):
    tearDown = desktop.DesktopWindowV3Tests.tearDown

    def setUp(self):
        desktop.DesktopWindowV3Tests.setUp(self)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        w = self.window
        w.settings_path = Path(folder.name) / "settings.json"
        w.life.presence = SessionPresence(lambda: True)
        self.now = w._now()
        self.enterContext(patch.object(w, "_now", new=lambda: self.now))
        w.next_display_check = self.now + 1000
        w.companion = begin(w.companion, Action.NONE, self.now)
        self.home = w.home_position
        self.anchor = ground_anchor(self.home, w.render_scale, w._mapped_client_offset())

    def move_away(self):
        w = self.window
        point = Point(self.home.x-273, self.home.y-42)
        w.motion = Motion(point.x, point.y)
        w._place(point)
        self.root.update_idletasks()
        return point

    def start_chase(self):
        w = self.window
        w._chase_from_menu()
        self.assertEqual(w.chase_origin, self.home)
        self.assertEqual(w.state.mood, PetMood.CHASE)
        return self.move_away()

    def finish_return(self):
        w = self.window
        self.assertIsNone(w.chase_origin)
        self.assertFalse(w.nap_after_return)
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: None):
            for i in range(360):
                self.now += 1/30
                if i % 3 == 0:
                    w._tick_state()
                    w._show_current_frame()
                w._tick_motion()
                self.root.update_idletasks()
                if w.return_target is None:
                    break
        self.assertIsNone(w.return_target)
        self.assertFalse(w.ambient_motion.returning_home)
        self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), w.home_position)

    def test_resize_during_chase_keeps_home_foot_anchor_even_after_restart(self):
        w = self.window
        self.start_chase()
        w._apply_desktop_options(120, "main", True, False)
        self.root.update_idletasks()
        saved = load_preferences(w.settings_path)
        self.assertEqual(saved.position, w.home_position)
        self.assertEqual(ground_anchor(saved.position, w.render_scale, w._mapped_client_offset()), self.anchor)
        self.finish_return()
        w.close()
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, desktop.ASSETS, settings_path=w.settings_path,
                                display_provider=display_provider(self))
        self.root.update_idletasks()
        self.assertEqual(self.window.home_position, saved.position)
        self.assertEqual(self.window.size_percent, 120)

    def test_changing_only_throw_permission_during_return_does_not_adopt_a_waypoint(self):
        w = self.window
        self.start_chase()
        w.state = w._end_cursor_chase(w.state, self.now)
        w._apply_desktop_options(w.size_percent, w.display_id, True, True)
        self.assertTrue(load_preferences(w.settings_path).allow_throw)
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        self.finish_return()

    def test_unplug_with_a_frozen_chase_drops_the_old_screen_destination(self):
        w = self.window
        w._apply_desktop_options(100, "left", True, False)
        self.root.update_idletasks()
        self.home = w.home_position
        self.start_chase()
        w.paused_var.set(True)
        w._toggle_paused()
        self.region = type(self.region)((self.region.primary,))
        w.next_display_check = 0
        w._refresh_displays(self.now)
        self.assertTrue(w.state.paused)
        self.assertEqual(w.display_id, "main")
        self.assertIsNone(w.chase_origin)
        self.assertIsNone(w.return_target)
        w.paused_var.set(False)
        w._toggle_paused()
        self.finish_return()
        self.assertGreaterEqual(w.home_position.x, 0)
        self.assertEqual(load_preferences(w.settings_path).position, w.home_position)

    def test_display_change_during_a_nap_preserves_home_and_cancels_the_old_trip(self):
        w = self.window
        w.nest_position = self.move_away()
        w.nest_enabled = True
        w.nest_phase = "resting"
        w.nest_return_position = self.home
        w.companion = sleep(w.companion, self.now)
        w._apply_desktop_options(80, "main", True, False)
        self.assertIsNone(w.nest_phase)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(ground_anchor(w.home_position, w.render_scale, w._mapped_client_offset()), self.anchor)
        self.assertEqual(load_preferences(w.settings_path).position, w.home_position)
        self.root.update_idletasks()
        self.assert_still_during_pose()
        self.finish_return()

    def assert_still_during_pose(self):
        w = self.window
        position = Point(self.root.winfo_x(), self.root.winfo_y())
        for _ in range(6):
            self.now += 1/30
            w._tick_motion()
            self.root.update_idletasks()
        self.assertEqual(position, Point(self.root.winfo_x(), self.root.winfo_y()))

    def test_work_switch_finishes_the_greeting_before_walking_back(self):
        w = self.window
        self.start_chase()
        w.work_var.set(True)
        w._toggle_work()
        self.assertEqual(w.companion.action, Action.WORK_BEGIN)
        self.assertEqual(w.return_target, self.home)
        self.assert_still_during_pose()
        self.finish_return()

    def test_observation_during_an_existing_return_keeps_the_destination(self):
        w = self.window
        self.start_chase()
        w.state = w._end_cursor_chase(w.state, self.now)
        with patch.object(w, "tray", Mock(ready=True)), \
                patch("lulu_pet.window_styles.set_passthrough", new=Mock(return_value=None)):
            w._set_observation(True)
        self.assertTrue(w.observation)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_opening_and_cancelling_settings_returns_from_the_cursor(self):
        w = self.window
        self.start_chase()
        w._open_settings()
        self.root.update_idletasks()
        w.settings_window.close()
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def touch_during_chase(self, *, poking, drag=False):
        w = self.window
        self.root.update()
        position = self.start_chase()
        if poking:
            w.state = replace(w.state, mood=PetMood.POKE)
            w.ambient_motion.poke_at = self.now
        w._show_current_frame()
        press = desktop.DesktopWindowV3Tests.event(self, 110, 140)
        w._on_press(press)
        self.assertIsNotNone(w.drag_start)
        self.now += .08
        if drag:
            moved = desktop.DesktopWindowV3Tests.event(self, 65, 125)
            w._on_drag(moved)
            self.assertTrue(w.drag_active)
            self.now += .22
            w._on_release(moved)
            self.root.update_idletasks()
            self.assertIsNone(w.return_target)
            self.assertEqual(w.home_position, Point(position.x-45, position.y-15))
            self.assertEqual(load_preferences(w.settings_path).position, w.home_position)
            return
        w._on_release(press)
        self.assertIsNone(w.chase_origin)
        self.assertEqual(w.return_target, self.home)
        self.assertNotIn(w.state.mood, (PetMood.CHASE, PetMood.POKE))
        # A single body tap is confirmed by the frame timer after the
        # double-click window, independently of motion and state ticks.
        self.assertIsNotNone(w.body_tap_at)
        self.now = w.body_tap_at + .001
        w._advance_frame()
        self.root.after_cancel(w.frame_job)
        self.assertEqual(w.companion.action, Action.BODY_TAP)
        self.assert_still_during_pose()
        self.finish_return()
        self.assertEqual(w.home_position, self.home)
        self.assertNotEqual(w.companion.action, Action.SLEEP)

    def test_tap_during_cursor_chase_responds_then_returns_to_the_start(self):
        self.touch_during_chase(poking=False)

    def test_tap_during_poke_does_not_leave_lulu_at_the_cursor(self):
        self.touch_during_chase(poking=True)

    def test_a_real_drag_during_poke_can_still_change_home(self):
        self.touch_during_chase(poking=True, drag=True)

    def test_disabling_chase_also_brings_lulu_back_during_poke(self):
        w = self.window
        self.start_chase()
        w.state = replace(w.state, mood=PetMood.POKE)
        w.chase_var.set(False)
        w._toggle_chase()
        self.assertNotIn(w.state.mood, {PetMood.CHASE, PetMood.POKE})
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_changing_quiet_while_paused_does_not_erase_the_way_back(self):
        w = self.window
        self.start_chase()
        w.paused_var.set(True)
        w._toggle_paused()
        w.quiet_var.set(True)
        w._toggle_quiet()
        self.assertTrue(w.state.paused)
        self.assert_still_during_pose()
        w.paused_var.set(False)
        w._toggle_paused()
        self.finish_return()

    def test_hide_and_restore_cancels_orange_and_walks_home(self):
        w = self.window
        w._start_fetch("roll")
        self.assertIsNotNone(w.fetch_game)
        self.move_away()
        w._toggle_hidden()
        self.assertIsNone(w.fetch_game)
        self.assertTrue(w.state.paused)
        self.now += 10
        w._toggle_hidden()
        self.assertFalse(w.state.paused)
        self.finish_return()

    def test_gift_taking_over_a_roll_does_not_leave_lulu_out_on_the_lane(self):
        w = self.window
        w._start_fetch("roll")
        self.assertIsNotNone(w.fetch_game)
        spot = self.move_away()
        w._start_gift_story()
        for _ in range(100):
            self.now += .05
            w._tick_state()
            w._tick_motion()
            w._show_current_frame()
            self.root.update_idletasks()
            if w.fetch_game is not None:
                break
        self.assertEqual(w.fetch_game.mode, "gift")
        self.assertEqual(w.fetch_game.origin, spot)
        for _ in range(4):
            self.now += 12
            w._advance_ground(self.now, 0)
            if not w.fetch_game:
                break
        self.assertIsNone(w.fetch_game)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_quiet_while_heading_to_the_cushion_returns_without_a_nap(self):
        w = self.window
        w.nest_position = Point(self.home.x - 420, self.home.y)
        w.nest_enabled = True
        w._begin_nest_rest(self.now, 20)
        self.move_away()
        w.quiet_var.set(True)
        w._toggle_quiet()
        self.assertEqual(w.return_target, self.home)
        self.assertIsNone(w.nest_phase)
        self.finish_return()
        self.assertNotEqual(w.companion.action, Action.SLEEP)

    def test_work_switch_during_cushion_sleep_stands_up_before_returning(self):
        w = self.window
        w.nest_position = self.move_away()
        w.nest_enabled = True
        w.nest_phase = "resting"
        w.nest_return_position = self.home
        w.companion = sleep(w.companion, self.now)
        w.work_var.set(True)
        w._toggle_work()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assert_still_during_pose()
        self.finish_return()

    def test_switching_orange_games_returns_to_the_original_start(self):
        w = self.window
        w._start_fetch("roll")
        self.assertIsNotNone(w.fetch_game)
        spot = self.move_away()
        w._start_fetch("pass")
        for _ in range(120):
            if w.fetch_game:
                break
            self.now += .04
            w._tick_state()
            w._tick_motion()
            w._show_current_frame()
            self.root.update_idletasks()
        self.assertEqual(w.fetch_game.mode, "pass")
        self.assertEqual(w.fetch_game.origin, spot)
        w._on_escape(None)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_a_rhythm_round_keeps_the_interrupted_cursor_return(self):
        w = self.window
        self.start_chase()
        w._start_fetch("rhythm")
        self.assertTrue(w.game_busy or w.pending_fetch)
        w._on_escape(None)
        self.assertFalse(w.game_busy)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_escape_during_gift_introduction_keeps_the_previous_return(self):
        w = self.window
        w._start_fetch("roll")
        self.move_away()
        w._start_gift_story()
        self.assertEqual(w.companion.action, Action.GIFT_INVITE)
        w._on_escape(None)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_settings_cup_then_escape_mid_trip_keeps_home(self):
        w = self.window
        self.start_chase()
        w._open_settings("companion")
        w._play_story_from_settings("cup")
        self.assertEqual(w.companion.action, Action.CUP_ENTER)
        self.assert_still_during_pose()
        w._on_escape(None)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_remove_cushion_during_a_trip_stops_the_nap_and_turns_home(self):
        w = self.window
        w.nest_position = Point(self.home.x-420, self.home.y)
        w.nest_enabled = True
        w._begin_nest_rest(self.now, 20)
        self.move_away()
        w._clear_nest()
        self.assertIsNone(w.nest_position)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_disabling_chase_while_paused_preserves_the_game_until_resume(self):
        w = self.window
        w._start_fetch("roll")
        game = w.fetch_game
        self.assertIsNotNone(game)
        w.paused_var.set(True)
        w._toggle_paused()
        w.chase_var.set(False)
        w._toggle_chase()
        self.assertFalse(w.state.chase_enabled)
        self.assertTrue(w.state.paused)
        self.assertIs(w.fetch_game, game)
        self.now += 15
        w.paused_var.set(False)
        w._toggle_paused()
        self.assertIs(w.fetch_game, game)

    def test_away_nap_survives_quiet_and_chase_preferences(self):
        w = self.window
        w.nest_position = self.move_away()
        w.nest_enabled = True
        w.nest_phase = "resting"
        w.nest_return_position = self.home
        w.companion = sleep(w.companion, self.now)
        w.life.away = w.life.away_settled = True
        for option, value in (("quiet", True), ("chase", False)):
            with self.subTest(option=option):
                w._apply_modes({option: value})
                self.assertTrue(w.life.away)
                self.assertTrue(w.life.away_settled)
                self.assertEqual(w.companion.action, Action.SLEEP)
                self.assertEqual(w.nest_phase, "resting")
                self.assertIsNone(w.return_target)

    def test_resize_or_switch_screens_during_away_preserves_both_nest_and_home(self):
        w = self.window
        w.nest_position = self.move_away()
        w.nest_enabled = True
        w.nest_phase = "resting"
        w.nest_return_position = self.home
        w.companion = sleep(w.companion, self.now-12)
        w.life.away = w.life.away_settled = True
        for percent, screen in ((100, "main"), (140, "main"), (100, "left")):
            w._apply_desktop_options(percent, screen, True, True)
            self.root.update_idletasks()
            self.assertTrue(w.life.away and w.life.away_settled)
            self.assertEqual(w.nest_phase, "resting")
            self.assertEqual(w.companion.action, Action.SLEEP)
            self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), w._nest_target())
            self.assertIsNone(w.return_target)
            self.assertEqual(w.nest_return_position, w.home_position)
            self.assertEqual(load_preferences(w.settings_path).position, w.home_position)
        w.life.return_from_away()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.return_target, w.home_position)
        self.finish_return()

    def test_coming_back_from_away_returns_to_desk_after_the_wake(self):
        w = self.window
        w.nest_position = self.move_away()
        w.nest_enabled = True
        w.nest_phase = "resting"
        w.nest_return_position = self.home
        w.companion = sleep(w.companion, self.now-12)
        w.life.away = w.life.away_settled = True
        w._show_current_frame()
        w.life.return_from_away()
        self.assertFalse(w.life.away)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.return_target, self.home)
        self.assert_still_during_pose()
        self.finish_return()

    def test_answering_a_cup_on_the_way_home_does_not_drop_the_return(self):
        w = self.window
        self.root.update()
        self.start_chase()
        w._start_cup_story()
        self.now += 3.7
        w._tick_state()
        w._show_current_frame()
        self.assertEqual(w.companion.action, Action.CUP_WAIT)
        event = desktop.DesktopWindowV3Tests.event(self, 108, 139)
        w._on_press(event)
        w._on_release(event)
        self.assertEqual(w.companion.action, Action.WATER_THANKS)
        self.assertEqual(w.return_target, self.home)
        self.finish_return()

    def test_size_change_cancels_a_game_without_persisting_the_chase_location(self):
        w = self.window
        w._start_fetch("roll")
        self.assertIsNotNone(w.fetch_game)
        self.move_away()
        w._apply_desktop_options(100, "main", True, False)
        self.assertIsNone(w.fetch_game)
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        self.finish_return()
