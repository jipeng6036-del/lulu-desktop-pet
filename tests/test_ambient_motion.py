import unittest
import tkinter as tk
from dataclasses import replace
from math import pi
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from lulu_pet.ambient_motion import AmbientMotion, AmbientPose, CHASE_PAW, emotion_frame
from lulu_pet.animation import SpriteAnimator
from lulu_pet.displays import Rect
from lulu_pet.movement import Motion, Point
from lulu_pet.pet_state import PetMood


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"


class AmbientMotionTests(unittest.TestCase):
    def test_eyes_lead_the_head_and_both_return_after_the_pointer_leaves(self):
        motion = AmbientMotion(0)
        motion.look(0, 170, 67, "normal", allowed=True, crown=False)
        self.assertGreater(motion.eyes[0], 0.35)
        self.assertLess(motion.head_x, 1)
        for tick in range(1, 10):
            motion.look(tick / 30, 170, 67, "normal", allowed=True, crown=False)
        self.assertGreater(motion.head_x, 1.5)
        held = motion.head_x
        motion.look(10 / 30, 600, 420, "normal", allowed=True, crown=False)
        self.assertGreater(motion.head_x, held * 0.75)
        for tick in range(11, 85):
            motion.look(tick / 30, 600, 420, "normal", allowed=True, crown=False)
        self.assertIsNone(motion.eyes)
        self.assertEqual((motion.head_x, motion.head_y), (0, 0))

    def test_work_ignores_distant_pointer_and_quiet_and_reduced_avoid_tracking(self):
        for mode in ("work", "quiet", "reduced"):
            with self.subTest(mode=mode):
                motion = AmbientMotion(0)
                for tick in range(15):
                    motion.look(tick / 30, 283, 76, mode, allowed=True, crown=False)
                self.assertIsNone(motion.eyes)
        motion = AmbientMotion(0)
        motion.look(0, 154, 77, "work", allowed=True, crown=False)
        self.assertIsNotNone(motion.eyes)
        other = AmbientMotion(0)
        other.look(0, 154, 77, "normal", allowed=True, crown=False)
        self.assertLess(motion.eyes[0], other.eyes[0])

    def test_breathing_three_cycles_returns_to_same_phase(self):
        animation = AmbientMotion(0)
        breaths = [animation.sample(tick / 60, (0, 0), 1, "normal",
                                    walking=False, looking=False).breath for tick in range(658)]
        peaks = [index / 60 for index in range(1, len(breaths) - 1)
                 if breaths[index - 1] < breaths[index] > breaths[index + 1]]
        self.assertEqual(len(peaks), 3)
        self.assertAlmostEqual(peaks[1] - peaks[0], 3.65, places=2)
        self.assertAlmostEqual(peaks[2] - peaks[1], 3.65, places=2)
        self.assertAlmostEqual(breaths[0], breaths[-1], places=3)

    def test_distance_controls_gait_and_stillness_settles_it(self):
        animation = AmbientMotion(0)
        animation.sample(0, (0, 0), 1, "normal", walking=True, looking=False)
        moving = animation.sample(1 / 30, (6, 0), 1, "normal", walking=True, looking=False)
        self.assertGreater(moving.stride, 0)
        self.assertGreater(moving.heading, 0)
        phase = moving.step_phase
        for tick in range(2, 20):
            stopped = animation.sample(tick / 30, (6, 0), 1, "normal", walking=True, looking=False)
        self.assertAlmostEqual(stopped.step_phase, phase)
        self.assertLess(stopped.stride, 0.01)
        teleported = animation.sample(1, (600, 500), 1, "normal", walking=True, looking=False)
        self.assertAlmostEqual(teleported.step_phase, phase)

    def test_chase_requires_the_cursor_inside_work_area_and_stable_for_contact(self):
        motion = AmbientMotion(0)
        area = Rect(-1200, -100, 1200, 810)
        offset = Point(8, 31)
        actor = Point(-800, 100)
        cursor = Point(-462, 260)
        approach = motion.approach(0, cursor, actor, area, 192, 208, offset, 1.0)
        self.assertEqual((cursor.x - approach.target.x - offset.x, cursor.y - approach.target.y - offset.y),
                         (CHASE_PAW[1].x, CHASE_PAW[1].y))
        self.assertTrue(approach.pointer_reachable)
        self.assertFalse(approach.pointer_settled)
        self.assertTrue(motion.approach(0.2, cursor, actor, area, 192, 208, offset, 1).pointer_settled)
        cursor = Point(-975, 260)
        reverse = motion.approach(0.25, cursor, actor, area, 192, 208, offset, 1)
        self.assertEqual(cursor.x - reverse.target.x - offset.x, CHASE_PAW[-1].x)
        self.assertFalse(reverse.pointer_settled)
        outside = motion.approach(0.3, Point(40, 720), actor, area, 192, 208, offset, 1)
        self.assertFalse(outside.pointer_reachable)
        self.assertTrue(area.contains(outside.target))

    def test_emotion_peaks_and_settles_without_repeating_large_cries(self):
        self.assertEqual(emotion_frame(PetMood.WAITING, 60.1, 5), ("waiting", 0))
        self.assertEqual(emotion_frame(PetMood.WAITING, 61.23, 0), ("waiting", 2))
        self.assertEqual(emotion_frame(PetMood.WAITING, 61.23, 0, gesture=False), ("waiting", 1))
        self.assertEqual(emotion_frame(PetMood.WAITING, 61.49, 0), ("waiting", 1))
        self.assertEqual(emotion_frame(PetMood.WAITING, 70, 3), ("waiting", 1))
        self.assertEqual(emotion_frame(PetMood.CRYING, 180.55, 0), ("crying", 2))
        self.assertEqual(emotion_frame(PetMood.CRYING, 184.9, 2), ("crying", 7))
        self.assertEqual(emotion_frame(PetMood.CRYING, 186, 2), ("waiting", 1))
        self.assertEqual(emotion_frame(PetMood.HAPPY, 0.1, 3), ("happy", 0))


class AmbientArtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = {key: sorted((ASSETS / key).glob("frame_*.png")) for key in ("idle", "angry", "poke")}

    def test_head_motion_keeps_the_pouch_and_torso_pixels(self):
        neutral = SpriteAnimator(self.paths, 0).render(("idle", 0), 0, "none", ambient=AmbientPose(0, 0, 0))
        looking = SpriteAnimator(self.paths, 0).render(("idle", 0), 0, "none", ambient=AmbientPose(0, 4, -2))
        self.assertNotEqual(neutral.crop((50, 15, 140, 108)).tobytes(), looking.crop((50, 15, 140, 108)).tobytes())
        self.assertEqual(neutral.crop((22, 125, 150, 182)).tobytes(), looking.crop((22, 125, 150, 182)).tobytes())

    def test_left_and_right_steps_alternate_while_the_other_foot_is_supported(self):
        def foot_bottoms(pose):
            rendered = SpriteAnimator(self.paths, 0).render(("angry", 0), 0, "none", ambient=pose)
            mask = rendered.getchannel("A").point(lambda alpha: 255 if alpha >= 96 else 0)
            return (mask.crop((0, 158, 96, 208)).getbbox()[3],
                    mask.crop((96, 158, 192, 208)).getbbox()[3])

        planted = foot_bottoms(AmbientPose(0, 0, 0))
        left = foot_bottoms(AmbientPose(0, 0, 0, 1, pi / 2, -1))
        right = foot_bottoms(AmbientPose(0, 0, 0, 1, 3 * pi / 2, 1))
        self.assertLess(left[0], planted[0])
        self.assertEqual(left[1], planted[1])
        self.assertEqual(right[0], planted[0])
        self.assertLess(right[1], planted[1])

    def test_ordinary_poke_anchors_touch_paw_at_the_peak_frame(self):
        from lulu_pet.clip_library import ClipLibrary
        library = ClipLibrary(ASSETS / "clips")
        for side, anchor in CHASE_PAW.items():
            clip = "pointer-right" if side > 0 else "pointer-left"
            point = (anchor.x, anchor.y)
            self.assertLess(library.frame(clip,0).getpixel(point)[3],96)
            self.assertGreaterEqual(library.frame(clip,10/30).getpixel(point)[3],96)


class ManualCursorChaseTests(unittest.TestCase):
    def setUp(self):
        from lulu_pet.displays import DesktopRegion, Display
        from lulu_pet.pet_window import PetWindow

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.attributes("-alpha", 0)
        area = Rect(0, 0, 1280, 720)
        display = Display("test", area, area, primary=True)
        with patch("time.monotonic", return_value=100):
            self.window = PetWindow(self.root, ASSETS, display_provider=lambda: DesktopRegion((display,)))
        self.addCleanup(self.window.close)
        self.root.deiconify()
        self.origin = Point(450, 255)
        self.window._place(self.origin)
        self.window.motion = Motion(self.origin.x, self.origin.y)
        for job in (self.window.state_job, self.window.motion_job, self.window.frame_job):
            self.root.after_cancel(job)
        self.root.update()
        self.assertEqual(self.window.label.winfo_rootx(), self.origin.x)
        self.assertEqual(self.window.label.winfo_rooty(), self.origin.y)

    def test_manual_menu_uses_real_movement_and_returns_without_inactivity_or_sleep(self):
        from lulu_pet.companion import Action

        home = self.window.home_position
        with patch("time.monotonic", return_value=100.1):
            self.window._sync_cursor_chase_menu()
            self.window.interaction_menu.invoke(self.window.chase_menu_index)
        self.assertEqual(self.window.state.mood, PetMood.CHASE)
        self.assertAlmostEqual(self.window.state.last_interaction_at, 100.1)
        phases = set()
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(385, 379)):
            for tick in range(1, 165):
                with patch("time.monotonic", return_value=100.1 + tick / 30):
                    if tick % 3 == 0:
                        self.window._advance_state()
                        self.root.after_cancel(self.window.state_job)
                    self.window._advance_motion()
                    self.root.after_cancel(self.window.motion_job)
                    self.root.update_idletasks()
                    self.window._advance_frame()
                    self.root.after_cancel(self.window.frame_job)
                phases.add(self.window.state.mood)
                if PetMood.POKE in phases and self.window.return_target is None and self.window.state.mood == PetMood.IDLE:
                    break
        self.assertIn(PetMood.POKE, phases)
        self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), self.origin)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertEqual(self.window.home_position, home)
        self.assertTrue(self.window.state.chase_enabled)

    def test_work_mode_shows_unavailable_reason_and_leaves_preferences(self):
        self.window.state = replace(self.window.state, work_mode=True)
        with patch("time.monotonic", return_value=100.5):
            self.window._sync_cursor_chase_menu()
            index = self.window.chase_menu_index
            self.assertIn("陪我工作时不可用", self.window.interaction_menu.entrycget(index, "label"))
            self.assertEqual(self.window.interaction_menu.entrycget(index, "state"), "disabled")
            self.window.interaction_menu.invoke(index)
        self.assertEqual(self.window.state.mood, PetMood.IDLE)
        self.assertTrue(self.window.state.work_mode)
        self.assertTrue(self.window.state.chase_enabled)
