import hashlib
import importlib.util
import math
from pathlib import Path
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import patch

from lulu_pet.companion import Action, Companion, Gaze, Tease, advance, begin, feed, follow_gaze, follow_tease, play, pose_for, sleep
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow


class AnimationPolishTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        # These offscreen tests can close without entering a main loop.
        # Let the interpreter deliver its initial theme events while alive.
        self.root.update_idletasks()
        self.window = PetWindow(self.root, Path(__file__).resolve().parents[1] / "assets" / "lulu")

    def tearDown(self):
        self.window.close()

    def test_gaze_does_not_snap_to_idle_for_a_periodic_blink(self):
        self.window.state = replace(self.window.state, mood=PetMood.IDLE)
        self.window.gaze = Gaze(direction=2, x=1.0, head_ready_at=0.0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=8.9):
            self.window._show_current_frame()
        selected = getattr(self.window, "source_frame", self.window.display_frame)
        self.assertIs(selected, self.window.frames["gaze"][2])

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow smooth renderer is optional")
    def test_held_expression_has_continuous_visible_micro_motion(self):
        self.window.companion = begin(Companion.new(100.0), Action.FEED, 100.0)
        images = set()
        for tick in range(12):
            with patch("lulu_pet.pet_window.time.monotonic", return_value=100.08 + tick / 30):
                self.window._show_current_frame()
            encoded = self.root.tk.call(str(self.window.display_frame), "data", "-format", "png")
            if isinstance(encoded, str):
                encoded = encoded.encode("ascii")
            images.add(hashlib.sha256(encoded).digest())
        self.assertGreaterEqual(len(images), 6, "Held expression is a frozen sprite, not a living animation")

    def test_double_clicking_belly_starts_tickle_without_feeding(self):
        from types import SimpleNamespace
        event = SimpleNamespace(x_root=self.window.label.winfo_rootx() + 112,
                                y_root=self.window.label.winfo_rooty() + 160)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_double_click(event)
            self.window._on_release(event)
        self.assertEqual(self.window.companion.action, Action.TICKLE)
        self.assertEqual(self.window.companion.feed_available_at, 0)

    def test_play_menus_trigger_their_named_actions(self):
        for label, action in (("挠挠小肚子", Action.TICKLE), ("一起跳个舞", Action.DANCE)):
            self.window.companion = Companion.new(0.0)
            menu = self.window.interaction_menu
            index = next(i for i in range(menu.index("end") + 1)
                         if menu.type(i) == "command" and menu.entrycget(i, "label") == label)
            menu.invoke(index)
            self.assertEqual(self.window.companion.action, action)

    def test_presentation_clock_does_not_speed_up_base_clips(self):
        self.window.state = replace(self.window.state, mood=PetMood.ANGRY)
        self.window.frame_index = 0
        self.window.base_frame_at = 100.0
        for timestamp in (100.033, 100.066, 100.099, 100.132):
            self.root.after_cancel(self.window.frame_job)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp):
                self.window._advance_frame()
        self.assertEqual(self.window.frame_index, 0)
        self.root.after_cancel(self.window.frame_job)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.165):
            self.window._advance_frame()
        self.assertEqual(self.window.frame_index, 1)

    def test_pause_keeps_the_exact_presented_pixels(self):
        self.window.companion = begin(self.window.companion, Action.DANCE, 100.0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.5):
            self.window._show_current_frame()
            before = self.window.display_frame
            self.window.paused_var.set(True)
            self.window._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110.0):
            self.window._show_current_frame()
        self.assertIs(self.window.display_frame, before)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow smooth renderer is optional")
    def test_pose_transition_does_not_draw_two_translucent_silhouettes(self):
        animator = self.window.animator
        animator.render(("happy", 1), 1.0, "none", still=True)
        animator.render(("happy", 3), 2.0, "none", still=True)
        middle = animator.render(("happy", 3), 2.05, "none", still=True)
        histogram = middle.getchannel("A").histogram()
        self.assertLess(sum(histogram[32:224]), 1000, "Cross-fade leaves a second ghost body")


class GazePolishTests(unittest.TestCase):
    def test_small_pointer_jitter_does_not_keep_switching_head_directions(self):
        angle = math.radians(22.5)
        state = Gaze(x=math.sin(angle), y=-math.cos(angle), direction=0)
        directions = []
        for tick in range(30):
            angle = math.radians(21 if tick % 2 else 24)
            state = follow_gaze(state, math.sin(angle) * 150, -math.cos(angle) * 130, 0.033, tick / 30)
            directions.append(state.direction)
        switches = sum(a != b for a, b in zip(directions, directions[1:]))
        self.assertLessEqual(switches, 1, "A pointer near a sector boundary makes the head flicker")

    def test_play_respects_feeding_and_wakes_sleepy_lulu_first(self):
        feeding = feed(Companion.new(0), 1)
        self.assertEqual(play(feeding, Action.TICKLE, 2), feeding)
        waking = play(sleep(Companion.new(0), 0), Action.DANCE, 1)
        self.assertEqual(waking.action, Action.WAKE)
        self.assertEqual(advance(waking, 2.7).action, Action.DANCE)
        dancing = begin(Companion.new(0), Action.DANCE, 1)
        self.assertEqual(play(dancing, Action.DANCE, 2).started_at, 1)
        self.assertEqual(advance(dancing, 5).action, Action.DANCE)
        self.assertEqual(advance(dancing, 11).action, Action.NONE)

    def test_shaking_cursor_invites_play_with_a_cooldown(self):
        state = Tease()
        triggered = []
        for timestamp, x in ((1, 60), (1.2, -60), (1.4, 60), (1.6, -60)):
            state, result = follow_tease(state, x, 0, timestamp, True)
            triggered.append(result)
        self.assertEqual(triggered, [False, False, False, True])
        for timestamp, x in ((2, 60), (2.2, -60), (2.4, 60), (2.6, -60)):
            state, result = follow_tease(state, x, 0, timestamp, True)
            self.assertFalse(result)

    def test_quiet_or_far_pointer_does_not_trigger_a_game(self):
        for allowed, y in ((False, 0), (True, 400)):
            state = Tease()
            for tick, x in enumerate((60, -60, 60, -60)):
                state, result = follow_tease(state, x, y, tick * 0.2, allowed)
                self.assertFalse(result)

    def test_play_poses_use_existing_valid_frames(self):
        for action in (Action.DANCE, Action.TICKLE):
            state = begin(Companion.new(0), action, 0)
            for tick in range(100):
                pose = pose_for(state, tick / 30)
                self.assertTrue(0 <= pose.frame < (4 if pose.clip == "happy" else 6))


if __name__ == "__main__":
    unittest.main()
