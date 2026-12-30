import sys
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lulu_pet.companion import Action, Companion, Gaze, begin, pose_for
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow
from window_test_support import capture_callback_errors


class PetWindowTkTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.callback_errors = capture_callback_errors(self.root)
        self.window = PetWindow(self.root, Path(__file__).resolve().parents[1] / "assets" / "lulu")
        if sys.platform == "darwin":
            # Aqua can report a 1x1 client area until a withdrawn window maps.
            self.root.deiconify()
        self.root.update_idletasks()

    def tearDown(self):
        self.window.close()
        self.assertEqual(self.callback_errors, [])

    def test_menu_actions_update_real_tk_controls(self):
        self.window.interaction_menu.invoke(0)
        self.assertEqual(self.window.state.mood, PetMood.HAPPY)
        self.window.interaction_menu.invoke(1)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.assertEqual(self.window.state.mood, PetMood.HAPPY)
        self.window.interaction_menu.invoke(2)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.assertIsNone(self.window.state.rest_until)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=self.window.companion.started_at + 6):
            self.window._advance_state()
            self.window.interaction_menu.invoke(2)
        self.assertIsNotNone(self.window.state.rest_until)
        self.window.modes_menu.invoke(0)
        self.assertFalse(self.window.state.chase_enabled)
        self.window.modes_menu.invoke(1)
        self.assertTrue(self.window.state.quiet_mode)
        self.window.modes_menu.invoke(2)
        frame = self.window.frame_index
        self.assertTrue(self.window.state.paused)
        self.assertIsNone(self.window.frame_job)
        self.window._advance_frame()
        self.assertEqual(frame, self.window.frame_index)
        self.assertIsNone(self.window.frame_job)
        self.window.modes_menu.invoke(2)
        self.assertFalse(self.window.state.paused)
        self.assertIn(self.window.frame_job, self.root.tk.call("after", "info"))

    def test_bindings_and_double_release_do_not_override_feedback(self):
        self.assertEqual(self.root.bind("<ButtonPress-1>"), "")
        self.assertNotEqual(self.window.label.bind("<ButtonPress-1>"), "")
        event = self.event_at(96, 30)
        self.window._on_double_click(event)
        until = self.window.happy_until
        self.window._on_release(event)
        self.assertEqual(self.window.happy_until, until)
        self.root.update()

    def test_close_cancels_timers_and_can_be_called_twice(self):
        one_off = self.root.after(60_000, self.fail, "one-off callback ran during shutdown")
        warmup = self.root.after_idle(self.fail, "idle callback ran during shutdown")
        jobs = (self.window.frame_job, self.window.state_job, self.window.motion_job, one_off, warmup)
        self.assertTrue(all(job in self.root.tk.call("after", "info") for job in jobs))
        self.window.close()
        self.window.close()
        self.assertTrue(all(job not in self.root.tk.call("after", "info") for job in jobs))

    def event_at(self, x, y):
        return SimpleNamespace(x_root=self.window.label.winfo_rootx() + x,
                               y_root=self.window.label.winfo_rooty() + y)

    def tick_state(self, timestamp):
        self.root.after_cancel(self.window.state_job)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp):
            self.window._advance_state()

    def test_transparent_space_does_not_respond_to_clicks(self):
        before = self.window.state
        self.assertFalse(self.window._opaque_at(0, 0))
        self.window._on_press(self.event_at(0, 0))
        self.assertEqual(self.window.state, before)

    def test_head_drag_pets_while_body_drag_moves_window(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_press(self.event_at(96, 65))
        self.assertEqual(self.window.companion.action, Action.PET)
        self.assertFalse(self.window.drag_active)
        position = (self.root.winfo_x(), self.root.winfo_y())
        for timestamp, x in ((100.2, 101), (100.4, 109)):
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp):
                self.window._on_drag(self.event_at(x, 65))
        self.assertEqual(self.window.companion.strokes, 2)
        self.assertEqual(position, (self.root.winfo_x(), self.root.winfo_y()))
        self.window._on_release(self.event_at(109, 65))
        self.assertEqual(self.window.companion.action, Action.CUDDLE)
        self.window.companion = begin(self.window.companion, Action.NONE, 101.0)
        self.window._show_current_frame()
        press = self.event_at(112, 160)
        self.window._on_press(press)
        self.assertIsNotNone(self.window.drag_offset)
        moved = SimpleNamespace(x_root=press.x_root + 20, y_root=press.y_root + 12)
        self.window._on_drag(moved)
        self.assertTrue(self.window.drag_active)
        self.window._on_release(moved)

    def test_pouch_click_really_feeds_and_repeated_feeding_is_full(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            event = self.event_at(60, 145)
            self.window._on_press(event)
            self.window._on_release(event)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.tick_state(102.0)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.tick_state(106.0)
        self.assertEqual(self.window.companion.action, Action.NONE)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110.0):
            self.window._feed_from_menu()
        self.assertEqual(self.window.companion.action, Action.FULL)

    def test_finished_meal_and_satiety_release_on_the_presentation_tick(self):
        from lulu_pet.companion import DURATIONS
        for action in (Action.FEED, Action.FULL):
            with self.subTest(action=action):
                self.window.companion = begin(self.window.companion, action, 100)
                with patch("time.monotonic", return_value=100 + DURATIONS[action] + .002):
                    self.window._advance_frame()
                self.assertEqual(self.window.companion.action, Action.NONE)

    def test_meal_cooldown_tracks_the_visible_meal_after_an_outgoing_pose(self):
        from lulu_pet.companion import FEED_COOLDOWN, FEED_SECONDS
        with patch("time.monotonic", return_value=100), patch.object(
                self.window.animator, "finish_reaction_before", return_value=100.35):
            self.window._feed_from_menu()
            self.window._show_current_frame()
        meal = self.window.companion
        self.assertAlmostEqual(meal.started_at, 100.35)
        self.assertAlmostEqual(meal.feed_available_at - meal.started_at, FEED_SECONDS + FEED_COOLDOWN)

    def test_repeated_feed_command_does_not_rearm_a_hidden_happy_wave(self):
        for work in (False, True):
            with self.subTest(work=work):
                self.window.state = replace(self.window.state, work_mode=work)
                self.window.companion = replace(self.window.companion, action=Action.NONE,
                                                feed_available_at=150)
                with patch("time.monotonic", return_value=100):
                    self.window._feed_from_menu()
                self.assertEqual(self.window.companion.action, Action.FULL)
                first = self.window.companion
                with patch("time.monotonic", return_value=101.56):
                    self.window._feed_from_menu()
                self.assertIs(self.window.companion, first)
                self.assertLessEqual(self.window.happy_until, 100)
                with patch("time.monotonic", return_value=101.85):
                    self.window._advance_state()
                self.assertEqual(self.window.companion.action, Action.NONE)
                self.assertEqual(self.window.state.mood, PetMood.IDLE)

    def test_sleep_wakes_before_feeding_or_petting(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._rest_from_menu()
        self.assertEqual(self.window.companion.action, Action.SLEEP)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.0):
            self.window._feed_from_menu()
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.tick_state(105.7)
        self.assertEqual(self.window.companion.action, Action.FEED)

    def test_pause_keeps_action_frame_and_resumes_its_clock(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._feed_from_menu()
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.0):
            self.window._toggle_paused()
        frame = self.window.display_frame
        with patch("lulu_pet.pet_window.time.monotonic", return_value=150.0):
            self.window._show_current_frame()
        self.assertEqual(frame, self.window.display_frame)
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=151.0):
            self.window._toggle_paused()
        self.assertEqual(self.window.companion.started_at, 150.0)
        self.assertGreater(self.window.companion.feed_available_at, 195.0)

    def test_palm_hover_completes_highfive_using_the_actual_sprite(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._highfive_from_menu()
        self.tick_state(100.6)
        self.root.after_cancel(self.window.motion_job)
        x, y = self.window.label.winfo_rootx(), self.window.label.winfo_rooty()
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(x + 50, y + 90)), \
             patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._advance_motion()
        self.assertEqual(self.window.companion.action, Action.CONTACT)

    def raise_palm(self, at=101.15):
        w = self.window
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.):
            w._highfive_from_menu()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=at):
            w._show_current_frame()
        return self.event_at(round(50*w.render_scale), round(90*w.render_scale))

    def test_fast_palm_click_works_without_a_hover_tick_and_a_second_click_keeps_the_pose(self):
        w = self.window
        palm = self.raise_palm()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15):
            w._on_press(palm)
            self.assertEqual(w.companion.action, Action.HIGHFIVE)
            self.assertEqual(w.bond.highfives, 0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.19):
            w._on_release(palm)
            w._on_release(palm)
        self.assertEqual(w.companion.action, Action.CONTACT)
        self.assertEqual((w.bond.highfives, w.bond.pets), (1, 0))
        self.assertFalse(w._pointer_down)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.28):
            w._on_double_click(palm)
            w._on_release(palm)
        self.assertEqual((w.companion.action, w.companion.started_at), (Action.CONTACT, 101.19))
        self.assertEqual((w.bond.highfives, w.bond.pets), (1, 0))
        self.assertFalse(w._pointer_down)

    def test_hover_then_press_on_the_raised_palm_preserves_one_reply(self):
        w = self.window
        palm = self.raise_palm()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15), \
             patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(palm.x_root, palm.y_root)):
            w._tick_motion()
        self.assertEqual(w.companion.action, Action.CONTACT)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.20), \
             patch.object(w, "_record_bond") as award_again:
            w._on_press(palm)
            w._on_release(palm)
            award_again.assert_not_called()
        self.assertEqual((w.companion.action, w.companion.started_at), (Action.CONTACT, 101.15))
        self.assertEqual(w.bond.highfives, 1)
        self.assertFalse(w._pointer_down)

    def test_cancelled_palm_click_needs_a_fresh_approach_and_late_up_is_inert(self):
        w = self.window
        palm = self.raise_palm()
        point = Point(palm.x_root, palm.y_root)
        cursor = point
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.18), \
             patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor):
            w._on_press(palm)
            w._on_escape(None)
            w._on_release(palm)
            w._tick_motion()
            self.assertFalse(w._pointer_down)
            self.assertEqual(w.bond.highfives, 0)
            cursor = Point(point.x+round(55*w.render_scale), point.y)
            w._tick_motion()
            cursor = point
            w._tick_motion()
        self.assertEqual((w.companion.action, w.bond.highfives), (Action.CONTACT, 1))

    def test_dragging_from_the_palm_does_not_count_as_a_highfive(self):
        w = self.window
        palm = self.raise_palm()
        target = SimpleNamespace(x_root=palm.x_root-45, y_root=palm.y_root)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15):
            w._on_press(palm)
            w._on_drag(target)
            self.assertTrue(w.drag_active)
            w._on_release(target)
        self.assertEqual(w.bond.highfives, 0)
        self.assertFalse(w._pointer_down)

    def test_a_press_on_the_last_raised_frame_holds_the_visible_palm_until_release(self):
        w = self.window
        palm = self.raise_palm(at=104.36)
        shown = w.animator.dense_token
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.36):
            w._on_press(palm)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.65):
            w._show_current_frame()
            self.assertEqual(w.animator.dense_token, shown)
            self.assertEqual(w.bond.highfives, 0)
            w._on_release(palm)
        self.assertEqual((w.companion.action, w.bond.highfives), (Action.CONTACT, 1))
        self.assertFalse(w._pointer_down)

    def test_a_press_between_the_last_raised_frame_and_the_next_paint_uses_the_shown_pose(self):
        w = self.window
        palm = self.raise_palm(at=104.39)
        self.assertEqual(w.animator.dense_token[0], "highfive-loop")
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.41):
            w._on_press(palm)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.51):
            w._on_release(palm)
        self.assertEqual((w.companion.action, w.bond.highfives), (Action.CONTACT, 1))

    def test_a_drag_passing_over_the_palm_cannot_award_a_hover_after_escape(self):
        w = self.window
        palm = self.raise_palm()
        inside = Point(palm.x_root, palm.y_root)
        away = Point(palm.x_root+round(55*w.render_scale), palm.y_root)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.22), \
                patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor), \
                patch("lulu_pet.pet_window.pointer_buttons_pressed", new=lambda: held):
            for cancel in (False, True):
                with self.subTest(cancel=cancel):
                    held = True
                    if cancel:
                        w._on_press(palm)
                        w._on_escape(None)
                    for cursor in (away, inside, away, inside):
                        w._tick_motion()
                    held = False
                    w._tick_motion()
                    self.assertEqual((w.companion.action, w.bond.highfives), (Action.HIGHFIVE, 0))
                    cursor = away
                    w._tick_motion()
            cursor = inside
            w._tick_motion()
        self.assertEqual((w.companion.action, w.bond.highfives), (Action.CONTACT, 1))

    def test_palm_hit_area_returns_to_the_cheek_as_the_hand_lowers(self):
        w = self.window
        palm = self.raise_palm()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15), \
             patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(palm.x_root, palm.y_root)):
            w._tick_motion()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.78):
            w._show_current_frame()
            w._on_press(palm)
            self.assertEqual(w.companion.action, Action.PET)
            w._on_release(palm)
        self.assertEqual(w.bond.highfives, 1)

    def test_paused_palm_resumes_on_a_direct_click_without_expiring(self):
        w = self.window
        palm = self.raise_palm()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15):
            w.paused_var.set(True)
            w._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=131.15):
            w._on_press(palm)
            w._on_release(palm)
        self.assertFalse(w.state.paused)
        self.assertEqual(w.companion.action, Action.CONTACT)
        self.assertEqual(w.bond.highfives, 1)

    def test_cheek_next_to_raised_palm_still_accepts_a_head_stroke(self):
        w = self.window
        self.raise_palm()
        cheek = self.event_at(round(69*w.render_scale), round(90*w.render_scale))
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.15), \
             patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor):
            for x, y in ((74, 70), (69, 90)):
                target = self.event_at(round(x*w.render_scale), round(y*w.render_scale))
                cursor = Point(target.x_root, target.y_root)
                w._tick_motion()
                self.assertEqual(w.companion.action, Action.HIGHFIVE)
            w._on_press(cheek)
            self.assertEqual(w.companion.action, Action.PET)
            w._on_release(cheek)
        self.assertEqual(w.bond.highfives, 0)

    def test_quiet_mode_suppresses_habits_and_neglect_can_settle_to_sleep(self):
        self.window.state = replace(self.window.state, quiet_mode=True, last_interaction_at=0.0)
        self.window.companion = Companion.new(0.0)
        self.tick_state(100.0)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertEqual(self.window.state.mood, PetMood.IDLE)
        self.window.state = replace(self.window.state, quiet_mode=False, chase_enabled=False)
        self.tick_state(309.0)
        self.assertEqual(self.window.companion.action, Action.SLEEP)

    def test_crying_is_brief_then_holds_the_pouch(self):
        self.window.state = replace(self.window.state, mood=PetMood.CRYING, last_interaction_at=0.0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=181.0):
            self.assertIs(self.window._current_frames(), self.window.frames["crying"])
        with patch("lulu_pet.pet_window.time.monotonic", return_value=188.0):
            self.assertIs(self.window._current_frames(), self.window.frames["waiting"])

    def test_new_frames_fit_the_same_cell_and_have_clear_corners(self):
        for name in ("gaze", "petting", "feeding", "sleep", "highfive", "adjust_hat", "protect_hat", "full", "attention"):
            for frame in self.window.frames[name]:
                self.assertEqual((frame.width(), frame.height()), (192, 208))
                self.assertTrue(frame.transparency_get(0, 0))
                self.assertTrue(frame.transparency_get(191, 207))

    def test_framed_window_uses_client_coordinates_for_the_pouch(self):
        self.root.overrideredirect(False)
        self.root.deiconify()
        self.root.update()
        event = self.event_at(60, 145)
        self.window._on_press(event)
        self.window._on_release(event)
        self.assertEqual(self.window.companion.action, Action.FEED)

    def test_gaze_displays_eyes_before_the_head_follows(self):
        self.window.state = replace(self.window.state, mood=PetMood.IDLE)
        self.window.gaze = Gaze(x=1.0, y=0.0, direction=2, head_ready_at=101.0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.3):
            self.window._show_current_frame()
        self.assertIs(self.window.source_frame, self.window.frames["attention"][1])
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.6):
            self.window._show_current_frame()
        self.assertIs(self.window.source_frame, self.window.frames["gaze"][2])

    def test_pause_freezes_a_base_animation_without_switching_to_idle(self):
        self.window.state = replace(self.window.state, mood=PetMood.ANGRY)
        self.window.frame_index = 2
        self.window._show_current_frame()
        before = self.window.display_frame
        self.window.paused_var.set(True)
        self.window._toggle_paused()
        self.assertEqual(self.window.state.mood, PetMood.ANGRY)
        self.assertEqual(self.window.frame_index, 2)
        self.assertIs(self.window.display_frame, before)

    def test_pause_suspends_both_animation_timers_and_keeps_tray_polling(self):
        w = self.window
        for resume in ("menu", "touch", "tray"):
            with self.subTest(resume=resume):
                timers = self.root.tk.call("after", "info")
                previous = {w.frame_job, w.motion_job}
                self.assertTrue(previous.issubset(timers))
                w.interaction_timer.set_active(True)
                if resume == "tray":
                    w._toggle_hidden()
                else:
                    w.paused_var.set(True)
                    w._toggle_paused()
                self.assertTrue(w.state.paused)
                self.assertFalse(w.interaction_timer.active)
                jobs = self.root.tk.call("after", "info")
                self.assertTrue(previous.isdisjoint(jobs))
                self.assertIn(w.state_job, jobs)
                now = w._now() + 300
                with patch("time.monotonic", return_value=now):
                    if resume == "menu":
                        w.paused_var.set(False)
                        w._toggle_paused()
                    elif resume == "touch":
                        w._show_interaction(now)
                    else:
                        w._restore_interaction()
                self.assertFalse(w.state.paused)
                self.assertEqual(w.last_motion_at, now)
                resumed = self.root.tk.call("after", "info")
                self.assertTrue({w.frame_job, w.motion_job, w.state_job}.issubset(resumed))
                self.assertEqual(len(resumed), len(timers))

    def test_pause_cancels_an_idle_frame_waiting_for_paint_and_closes_cleanly(self):
        w = self.window
        self.root.after_cancel(w.frame_job)
        w._queue_frame()
        queued = w.frame_job
        w.paused_var.set(True)
        w._toggle_paused()
        self.assertNotIn(queued, self.root.tk.call("after", "info"))
        self.root.update_idletasks()
        self.assertTrue(w.state.paused)
        w.close()
        self.assertTrue(w.closed)

    def test_hovering_near_crown_lowers_head_after_a_short_wait(self):
        x, y = self.window.label.winfo_rootx(), self.window.label.winfo_rooty()
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(x + 96, y + 30)):
            for step in range(36):
                self.root.after_cancel(self.window.motion_job)
                with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0 + step * 0.033):
                    self.window._advance_motion()
        self.assertEqual(self.window.gaze.direction, 4)


if __name__ == "__main__":
    unittest.main()
