"""Bottom edge peek, tested through the normal Tk menu and input paths."""

from dataclasses import replace
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import ImageTk

import test_home_position as home
from lulu_pet.companion import Action, begin
from lulu_pet.displays import DesktopRegion
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.preferences import load_preferences
from lulu_pet.task_feedback import TaskFeedback


class EdgePeekWindowTests(unittest.TestCase):
    tearDown = home.HomePositionTests.tearDown

    def setUp(self):
        home.HomePositionTests.setUp(self)
        self.root.update()
        self.w = self.window
        self.w.state = replace(self.w.state, mood=PetMood.IDLE, last_interaction_at=self.now)
        self.w.last_motion_at = self.now
        self.w._show_current_frame()

    def position(self):
        self.root.update_idletasks()
        return Point(self.root.winfo_x(), self.root.winfo_y())

    def tick(self, count, cursor=None):
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor):
            for i in range(count):
                self.now += .05
                self.w._tick_motion()
                if i % 2 == 0:
                    self.w._tick_state()
                self.w._show_current_frame()
                self.root.update_idletasks()

    def enter(self):
        w = self.w
        w._sync_edge_menu()
        self.assertEqual(w.modes_menu.entrycget(w.peek_menu_index, "label"), "靠边看看")
        self.assertEqual(w.modes_menu.entrycget(w.peek_menu_index, "state"), "normal")
        w.modes_menu.invoke(w.peek_menu_index)
        self.assertIsNotNone(w.edge_peek)
        if not w.edge_peek.parked:
            self.tick(16)
        self.assertTrue(w.edge_peek.parked)
        w._sync_edge_menu()
        self.assertEqual(w.modes_menu.entrycget(w.peek_menu_index, "label"), "叫噜噜回来")
        return w.edge_peek

    def face(self):
        w = self.w
        return SimpleNamespace(x_root=w.label.winfo_rootx()+round(96*w.render_scale),
                               y_root=w.label.winfo_rooty()+round(160*w.render_scale))

    def test_click_returns_to_saved_home_with_no_petting_meal_or_bond(self):
        w = self.w
        before = w.bond
        peek = self.enter()
        self.assertEqual(self.position(), peek.point)
        self.assertEqual(self.position().y+self.root.winfo_height(), w.region.display(w.display_id).work.bottom)
        self.assertEqual(self.position().x, self.home.x)
        self.assertFalse(w._opaque_at(96, 60))
        self.assertTrue(w._opaque_at(96, 160))
        bounds = ImageTk.getimage(w.display_frame).getbbox()
        self.assertEqual(bounds[3], self.root.winfo_height())
        self.assertGreater(bounds[1], self.root.winfo_height()//2)
        self.assertIsNone(w.return_target)
        w._persist_preferences()
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        point = self.face()
        w._on_press(point)
        self.assertIs(w.edge_peek, peek)
        self.assertFalse(w.drag_active)
        self.now += .1
        w._on_release(point)
        self.tick(16)
        self.assertIsNone(w.edge_peek)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(self.position(), self.home)
        self.assertEqual(w.home_position, self.home)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual(w.companion.feed_available_at, 0)
        self.assertEqual(w.bond, before)

    def test_escape_and_tray_restore_can_both_recover_the_visible_pet(self):
        w = self.w
        self.enter()
        with patch.object(w, "close") as close:
            w._on_escape(None)
            self.tick(16)
            close.assert_not_called()
        self.assertEqual(self.position(), self.home)
        self.enter()
        w._restore_interaction()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)
        self.assertTrue(w._opaque_at(96, 60))

    def test_viewing_settings_and_reminders_from_the_tray_does_not_recall_a_parked_pet(self):
        w = self.w
        peek = self.enter()
        edge = self.position()
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = ("settings",)
        w._poll_tray()
        self.root.update()
        editor = w.settings_window
        self.assertTrue(w._settings_visible())
        self.assertIs(w.edge_peek, peek)
        editor.reminders.water_minutes.set("47")
        w.tray.drain.return_value = ("reminders",)
        w._poll_tray()
        w.tray.drain.return_value = ()
        self.tick(8)
        self.assertIs(w.settings_window, editor)
        self.assertEqual(editor.reminders.water_minutes.get(), "47")
        self.assertIs(w.edge_peek, peek)
        self.assertEqual(self.position(), edge)
        self.assertFalse(w._opaque_at(96, 60))
        editor.close()
        w._persist_preferences()
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        w.tray.drain.return_value = ("restore",)
        w._poll_tray()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)

    def test_escape_dismisses_preview_then_settings_before_recalling_a_peek(self):
        w = self.w
        peek = self.enter()
        w.life.open_panel()
        self.root.update()
        editor = w.settings_window
        editor.reminders.water_minutes.set("47")
        editor.reminders.preview_button.invoke()
        self.root.update()
        self.assertIsNotNone(w.life.preview)
        with patch.object(w, "close") as close:
            w._on_escape(None)
            self.assertIsNone(w.life.preview)
            self.assertIs(w.settings_window, editor)
            self.assertEqual(editor.reminders.water_minutes.get(), "47")
            self.assertIs(w.edge_peek, peek)
            w._on_escape(None)
            self.root.update()
            self.assertIsNone(w.settings_window)
            self.assertTrue(peek.parked)
            w._on_escape(None)
            self.tick(16)
            close.assert_not_called()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)

    def test_reduced_motion_applied_from_companion_settings_keeps_peek_and_makes_recall_instant(self):
        w = self.w
        peek = self.enter()
        w._open_settings("companion")
        self.root.update()
        editor = w.settings_window
        editor.reduced_var.set(True)
        editor.apply()
        self.root.update()
        self.assertTrue(w.preferences.behavior.reduced_motion)
        self.assertIs(w.edge_peek, peek)
        self.assertTrue(peek.instant)
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        editor.close()
        w._toggle_edge_peek()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)

    def test_starting_a_story_from_a_parked_pets_settings_still_restores_home(self):
        w = self.w
        peek = self.enter()
        w._open_settings("companion")
        self.root.update()
        self.assertIs(w.edge_peek, peek)
        w._play_story_from_settings("cup")
        self.assertIsNone(w.edge_peek)
        self.assertIsNone(w.settings_window)
        self.assertEqual(self.position(), self.home)
        self.assertEqual(w.companion.action, Action.CUP_ENTER)

    def test_reducing_motion_during_a_peek_finishes_the_requested_direction(self):
        w = self.w
        normal = w.preferences.behavior
        reduced = replace(normal, reduced_motion=True)
        w._toggle_edge_peek()
        self.tick(1)
        peek = w.edge_peek
        self.assertFalse(peek.parked)
        w._apply_behavior(reduced)
        self.tick(1)
        self.assertTrue(peek.parked)
        self.assertEqual(self.position(), peek.point)
        self.assertEqual(peek.shown_shift, peek.depth)
        w._apply_behavior(normal)
        w._toggle_edge_peek()
        self.tick(1)
        self.assertIsNotNone(w.edge_peek)
        w._apply_behavior(reduced)
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)

    def test_quiet_and_reduced_peeks_keep_still_and_recall_immediately(self):
        w = self.w
        for quiet in (True, False):
            w.state = replace(w.state, quiet_mode=quiet)
            w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=not quiet))
            self.enter()
            before = ImageTk.getimage(w.display_frame).tobytes()
            self.now += 8.
            self.tick(5, Point(self.face().x_root+30, self.face().y_root-20))
            self.assertTrue(before == ImageTk.getimage(w.display_frame).tobytes())
            w.modes_menu.invoke(w.peek_menu_index)
            self.assertIsNone(w.edge_peek)
            self.assertEqual(self.position(), self.home)

    def test_neither_idling_nor_the_cursor_starts_a_second_trip(self):
        w = self.w
        peek = self.enter()
        self.now += 480.
        w.companion = replace(w.companion, next_habit_at=self.now, next_story_at=self.now)
        self.tick(6, Point(self.face().x_root-75, self.face().y_root-90))
        self.assertIs(w.edge_peek, peek)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertIsNone(w.stroll)
        self.assertIsNone(w.chase_origin)
        self.assertEqual(self.position(), peek.point)

    def test_menu_does_not_compete_with_sleep_or_a_game(self):
        w = self.w
        for action in (Action.FEED, Action.SLEEP, Action.DANCE):
            w.companion = begin(w.companion, action, self.now)
            w._sync_edge_menu()
            self.assertEqual(w.modes_menu.entrycget(w.peek_menu_index, "state"), "disabled")
            w.modes_menu.invoke(w.peek_menu_index)
            self.assertIsNone(w.edge_peek)
        w.companion = begin(w.companion, Action.NONE, self.now)
        w._start_fetch()
        w._sync_edge_menu()
        self.assertEqual(w.modes_menu.entrycget(w.peek_menu_index, "state"), "disabled")

    def test_partial_pull_follows_first_motion_and_full_pull_saves_the_actual_landing(self):
        w = self.w
        peek = self.enter()
        face = self.face()
        w._on_press(face)
        self.now += .07
        partial = SimpleNamespace(x_root=face.x_root-22, y_root=face.y_root-26)
        w._on_drag(partial)
        self.assertTrue(w.drag_active)
        self.assertIsNone(w.edge_peek)
        self.assertEqual(w.edge_drag_shift, 62)
        self.assertEqual(self.position(), Point(self.home.x-22, peek.floor))
        self.assertEqual(w.drag_offset, (96, 72))
        self.assertTrue(w._opaque_at(96, 134))
        full = SimpleNamespace(x_root=face.x_root-122, y_root=face.y_root-180)
        self.now += .12
        w._on_drag(full)
        self.assertEqual(w.edge_drag_shift, 0)
        self.now += .25
        w._on_release(full)
        landing = Point(full.x_root-96, full.y_root-72)
        self.assertEqual(self.position(), landing)
        self.assertEqual(w.home_position, landing)
        self.assertEqual(load_preferences(w.settings_path).position, landing)

    def test_lost_press_cannot_summon_or_begin_a_later_gesture(self):
        w = self.w
        peek = self.enter()
        face = self.face()
        w._on_press(face)
        self.assertTrue(w._cancel_pointer_press())
        w._on_release(face)
        self.tick(2)
        self.assertTrue(peek.parked)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(w.home_position, self.home)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_short_drag_releases_at_the_displayed_height_and_gradually_stands_up(self):
        w = self.w
        self.enter()
        start = self.face()
        w._on_press(start)
        self.now += .06
        move = SimpleNamespace(x_root=start.x_root-35, y_root=start.y_root-25)
        w._on_drag(move)
        self.tick(4)
        self.assertEqual(w.edge_drag_shift, 63)
        before = ImageTk.getimage(w.display_frame).getbbox()[1]
        w._on_release(move)
        w._show_current_frame()
        self.assertLessEqual(abs(ImageTk.getimage(w.display_frame).getbbox()[1]-before), 4)
        self.assertEqual(w.edge_drag_shift, 63)
        steps = []
        for _ in range(7):
            self.tick(1)
            steps.append(w.edge_drag_shift)
        self.assertEqual(steps, sorted(steps, reverse=True))
        self.assertGreaterEqual(len(set(steps)), 4)
        self.assertEqual(steps[-1], 0)
        self.assertEqual(self.position(), w.home_position)

    def test_pull_can_reverse_and_be_regripped_without_a_second_click_action(self):
        w = self.w
        self.enter()
        start = self.face()
        w._on_press(start)
        for dy in (40, 70, 24):
            move = SimpleNamespace(x_root=start.x_root-15, y_root=start.y_root-dy)
            self.now += .05
            w._on_drag(move)
            w._show_current_frame()
            self.assertEqual(w.edge_drag_shift, 88-dy)
        w._on_release(move)
        self.tick(1)
        shift = w.edge_drag_shift
        self.assertGreater(shift, 0)
        new = SimpleNamespace(x_root=self.position().x+96, y_root=self.position().y+shift+72)
        w._on_press(new)
        self.tick(2)
        self.assertEqual(w.edge_drag_shift, shift)
        self.assertIsNone(w.press_zone)
        move = SimpleNamespace(x_root=new.x_root-19, y_root=new.y_root-35)
        w._on_drag(move)
        self.assertEqual(w.edge_drag_shift, shift-35)
        w._on_release(move)
        self.tick(8)
        self.assertEqual(w.edge_drag_shift, 0)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_due_water_is_not_postponed_and_the_full_pet_returns(self):
        w = self.w
        self.enter()
        start, wall = self.now, w.life.model.last_wall
        w.life.model.configure(replace(w.life.model.options, water_minutes=1), start)
        # Observe the real startup grace period and the full one-minute cycle.
        for elapsed in (10., 30., 50., 59.9):
            self.now = start+elapsed
            w.life.tick(self.now, wall+elapsed)
            self.assertFalse(w.life.offering)
            self.assertIsNotNone(w.edge_peek)
        self.now = start+60.
        w.life.tick(self.now, wall+60.)
        self.assertTrue(w.life.offering)
        self.assertIn("water", w.life.model.pending)
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)
        self.assertEqual(w.companion.action, Action.WATER_OFFER)

    def test_pausing_or_saving_a_nest_never_uses_the_edge_as_home(self):
        w = self.w
        self.enter()
        w.paused_var.set(True)
        w._toggle_paused()
        self.assertTrue(w.state.paused)
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), self.home)
        self.assertTrue(w._opaque_at(96, 60))
        w.paused_var.set(False)
        w._toggle_paused()
        self.enter()
        w._set_nest()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(w.nest_position, self.home)
        self.assertEqual(load_preferences(w.settings_path).nest_position, self.home)

    def test_monitor_removal_during_peek_recovers_inside_the_remaining_work_area(self):
        w = self.w
        w._apply_desktop_options(100, "left", False, False)
        self.root.update()
        peek = self.enter()
        self.assertLess(peek.point.x, 0)
        self.assertEqual(peek.shift, 110)
        self.region = DesktopRegion((self.region.display("main"),))
        w._refresh_displays(w.next_display_check+.1)
        self.assertEqual(w.display_id, "main")
        self.assertIsNone(w.edge_peek)
        self.assertEqual(self.position(), w.home_position)
        self.assertTrue(w.region.display("main").work.contains(w.home_position))

    def test_quitting_at_the_edge_saves_the_previous_position(self):
        w = self.w
        self.enter()
        self.assertNotEqual(self.position(), self.home)
        w.close()
        self.assertEqual(load_preferences(w.settings_path).position, self.home)

    def test_chase_and_orange_game_take_over_from_home_instead_of_the_edge(self):
        w = self.w
        self.enter()
        w._chase_from_menu()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(w.chase_origin, self.home)
        self.assertEqual(self.position(), self.home)
        self.assertEqual(w.state.mood, PetMood.CHASE)
        w._pat_from_menu()
        self.assertIsNone(w.chase_origin)
        self.assertEqual(w.return_target, self.home)
        home.HomePositionTests.finish_return(self)
        self.enter()
        w._start_fetch()
        self.assertIsNone(w.edge_peek)
        self.assertEqual(w.fetch_game.origin, self.home)

    def signal(self, phase, counter):
        w = self.w
        stamp = int(time.time()*1000)
        if w.task_feedback is None:
            w.task_feedback = TaskFeedback(w.settings_path.parent, started_ms=stamp-50)
        marker = w.task_feedback.inbox / f"{stamp:013}-{'a'*32}-{counter:08}-{phase}.evt"
        marker.touch()
        w._tick_state()
        self.assertFalse(marker.exists())

    def test_task_feedback_follows_a_manual_peek_without_moving_the_pet(self):
        w = self.w
        peek = self.enter()
        for i, (phase, expression) in enumerate((("thinking", "thinking"), ("talking", "talking"),
                                                ("done", "happy")), start=1):
            self.signal(phase, i)
            self.tick(22)
            self.assertIs(w.edge_peek, peek)
            self.assertEqual(self.position(), peek.point)
            self.assertEqual(w.last_render_request[3], "expression-"+expression)
            self.assertTrue(w._opaque_at(96, 160))
            self.assertFalse(w._opaque_at(96, 40))
        self.now += 4.
        self.tick(3)
        self.assertEqual(w.last_render_request[3], "none")
        self.assertIs(w.edge_peek, peek)

    def test_can_make_room_while_a_connected_task_is_thinking(self):
        w = self.w
        self.signal("thinking", 1)
        self.tick(3)
        self.assertEqual(w.last_render_request[3], "expression-thinking")
        peek = self.enter()
        self.assertEqual(self.position(), peek.point)
        self.assertEqual(w.last_render_request[3], "expression-thinking")

    def test_work_nap_finishes_before_a_three_second_task_result_begins(self):
        w = self.w
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, self.now)
        start = self.now
        self.signal("failed", 1)
        self.now = start+7.5
        self.tick(1)
        self.assertEqual(w.companion.action, Action.WORK_NAP)
        self.now = start+8.1
        self.tick(2)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual(w.last_render_request[3], "expression-failed")
        self.assertIsNone(w._task_pose(start+11.1))

    def test_result_arriving_at_a_work_action_deadline_wins_that_same_tick(self):
        w = self.w
        w.state = replace(w.state, work_mode=True)
        w.work_buddy = replace(w.work_buddy, next_action_at=self.now)
        start = self.now
        clock = iter((start+i*.00001 for i in range(500)))
        w._now = lambda: next(clock)
        with patch.object(w.director, "choose", return_value=Action.WORK_NAP):
            self.signal("failed", 1)
        self.assertEqual(w._task_pose(start)[0], "failed")
        self.assertEqual(w.companion.action, Action.NONE)

    def test_work_ending_early_releases_a_deferred_thought_without_another_marker(self):
        w = self.w
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, self.now)
        self.signal("thinking", 1)
        self.now += 1
        w.work_var.set(False)
        w._toggle_work()
        self.assertEqual(w.companion.action, Action.WORK_END)
        self.tick(3)
        self.now = w.companion.started_at+4.25
        self.tick(2)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual(w.last_render_request[3], "expression-thinking")

    def test_a_reply_and_result_sent_during_work_end_both_get_a_turn(self):
        w = self.w
        w.state = replace(w.state, work_mode=True)
        w.work_var.set(False)
        w._toggle_work()
        self.assertEqual(w.companion.action, Action.WORK_END)
        start = w.companion.started_at
        self.now = start+.4
        self.signal("talking", 1)
        self.now += .4
        self.signal("done", 2)
        self.now = start+4.3
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-talking")
        self.now += .95
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-happy")
        self.assertIsNone(w._task_pose(start+7.3))

    def test_an_open_editor_cannot_hold_a_work_transition_over_a_task_result(self):
        w = self.w
        w._open_settings("companion")
        s = w.settings_window
        s.mode_vars["work"].set(True)
        s.apply_button.invoke()
        self.root.update()
        self.assertEqual(w.companion.action, Action.WORK_BEGIN)
        self.now += 6
        self.tick(2)
        self.assertEqual(w.companion.action, Action.WORK_BEGIN)
        s.size_var.set(120)
        self.signal("done", 1)
        self.tick(2)
        first = self.w.last_render_request[3], self.w.animator.dense_token
        self.tick(22)
        self.assertNotEqual((w.last_render_request[3], w.animator.dense_token), first)
        self.now += 2
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-happy")
        self.assertTrue(s.dirty)
        self.assertEqual(s.size_var.get(), 120)

    def queue_reply(self):
        stamp = int(time.time()*1000)
        reader = self.w.task_feedback = TaskFeedback(self.w.settings_path.parent, started_ms=stamp-50)
        for step, phase in enumerate(("talking", "done"), 1):
            (reader.inbox/f"{stamp:013}-{'a'*32}-{step:08}-{phase}.evt").touch()
        self.w._tick_state()

    def check_suspended_reply(self, hide):
        w = self.w
        w.state = replace(w.state, work_mode=True)
        start = self.now
        w.companion = begin(w.companion, Action.WORK_NAP, start)
        w._show_current_frame()
        self.now = start+1
        self.queue_reply()
        for when, paused in ((1.11, True), (1.51, False)):
            self.now = start+when
            if hide:
                w._toggle_hidden()
            else:
                w.paused_var.set(paused)
                w._toggle_paused()
            w._tick_state()
        self.assertAlmostEqual(w.companion.started_at, start+.4)
        self.now = start+8.5
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-talking")
        self.now += 1.
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-happy")
        self.assertIsNone(w._task_pose(start+11.6))

    def test_a_short_pause_keeps_the_reply_until_the_nap_actually_finishes(self):
        self.check_suspended_reply(hide=False)

    def test_a_short_hide_keeps_the_reply_until_the_nap_actually_finishes(self):
        self.check_suspended_reply(hide=True)

    def test_switching_work_between_ticks_does_not_spend_a_reply_behind_the_exit(self):
        w = self.w
        w.work_var.set(True)
        w._toggle_work()
        self.assertEqual(w.companion.action, Action.WORK_BEGIN)
        start = self.now = w.companion.started_at
        self.queue_reply()
        self.now = start+2.74
        w._tick_state()
        self.now = start+2.75
        w.work_var.set(False)
        w._toggle_work()
        end = w.companion.started_at + 4.2
        self.assertGreater(end, start+5.8)
        self.now = start+2.84
        w._tick_state()
        self.now = end+.05
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-talking")
        self.now += 1
        self.tick(2)
        self.assertEqual(w.last_render_request[3], "expression-happy")

    def test_escape_during_a_partial_pull_preserves_the_original_home(self):
        w = self.w
        self.enter()
        start = self.face()
        w._on_press(start)
        self.now += .06
        move = SimpleNamespace(x_root=start.x_root-45, y_root=start.y_root-12)
        w._on_drag(move)
        self.assertTrue(w.drag_active and w.edge_drag_shift)
        w._on_escape(None)
        w._on_release(move)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(w.home_position, self.home)
        self.assertEqual(self.position(), self.home)
        self.assertEqual(load_preferences(w.settings_path).position, self.home)
        self.assertIsNone(w.edge_pull)
        self.assertIsNone(w.pet_toss)

    def test_press_after_pausing_a_short_pull_can_still_be_dragged(self):
        w = self.w
        self.enter()
        start = self.face()
        w._on_press(start)
        self.now += .06
        move = SimpleNamespace(x_root=start.x_root-40, y_root=start.y_root-21)
        w._on_drag(move)
        w._on_release(move)
        self.tick(1)
        self.assertGreater(w.edge_drag_shift, 0)
        w.paused_var.set(True)
        w._toggle_paused()
        self.assertIsNone(w.frame_job)
        self.assertIsNone(w.edge_pull)
        new = SimpleNamespace(x_root=self.position().x+96, y_root=self.position().y+72)
        w._on_press(new)
        self.now += .06
        move = SimpleNamespace(x_root=new.x_root-52, y_root=new.y_root-63)
        w._on_drag(move)
        self.assertTrue(w.drag_active)
        self.assertFalse(w.state.paused)
        w._on_release(move)
        self.assertIsNone(w.drag_offset)

    def test_grip_during_entry_uses_the_displayed_shift_not_a_later_motion_tick(self):
        w = self.w
        area = w.region.display(w.display_id).work
        bottom = Point(self.home.x, area.bottom-self.root.winfo_height())
        w.home_position = bottom
        w._place(bottom)
        self.root.update_idletasks()
        w._toggle_edge_peek()
        self.now += .099
        w._tick_motion()
        w._show_current_frame()
        shown = w.edge_peek.shift
        self.now += .033
        w._tick_motion()
        self.assertGreater(w.edge_peek.shift, shown+15)
        point = SimpleNamespace(x_root=bottom.x+96, y_root=bottom.y+72+shown)
        w._on_press(point)
        move = SimpleNamespace(x_root=point.x_root-20, y_root=point.y_root)
        w._on_drag(move)
        self.assertEqual(w.edge_drag_shift, shown)
        self.assertEqual(w.drag_offset, (96, 72))
        w._on_release(move)
