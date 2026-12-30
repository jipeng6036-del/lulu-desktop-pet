from dataclasses import replace
import unittest
from unittest.mock import patch

from PIL import Image
from lulu_pet.animation import shift_idle_eyes
from lulu_pet.companion import Gaze
from lulu_pet.displays import Rect
from lulu_pet.fetch_game import Bounds, FetchGame
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
import test_work_touch_preview as preview


class ArenaPreviewTests(unittest.TestCase):
    def test_fetch_range_uses_the_whole_work_area(self):
        area = Rect(0, 0, 2300, 1000)
        bounds = Bounds.for_work_area(area, 1)
        self.assertEqual(bounds, Bounds(7, 7, 2293, 993))

    def test_fetch_range_stays_in_the_current_work_area_at_negative_coordinates(self):
        area = Rect(-1920, 100, 1920, 940)
        bounds = Bounds.for_work_area(area, 1.5)
        self.assertEqual(bounds.clamp(Point(-3000, -3000), 21), Point(-1889, 131))
        self.assertEqual(bounds.clamp(Point(5000, 5000), 21), Point(-31, 1009))

    def test_ball_follows_the_pointer_past_the_old_bounds_on_both_axes(self):
        origin = Point(960, 520)
        area = Rect(0, 0, 1920, 1040)
        game = FetchGame(origin, Bounds.for_work_area(area, 1), 0, offered=True, pet_area=area)
        game.grab(0.1, game.ball_position)
        target = Point(1840, 90)
        self.assertFalse(Bounds.on_display(origin, area, 1).contains(target))
        game.drag(0.2, target)
        self.assertEqual(game.ball_position, target)
        game.drag(0.3, Point(5000, -10))
        self.assertTrue(game.bounds.contains(game.ball_position, game.radius))


class NearFacePreviewTests(unittest.TestCase):
    setUp = preview.WorkTouchPreviewTests.setUp
    pixels = preview.WorkTouchPreviewTests.pixels

    def tick_pointer(self, at, x, y):
        root = self.pet.root
        cursor = Point(self.pet.label.winfo_rootx() + round(x * self.pet.render_scale),
                       self.pet.label.winfo_rooty() + round(y * self.pet.render_scale))
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: cursor), \
             patch("time.monotonic", return_value=at):
            self.pet._advance_motion()
            root.after_cancel(self.pet.motion_job)
            self.pet._show_current_frame()

    def test_below_eyes_moves_eyes_on_first_update_without_selecting_down_head(self):
        self.pet.state = replace(self.pet.state, mood=PetMood.IDLE)
        self.pet.gaze = Gaze()
        self.tick_pointer(101, 96, 92)
        eyes = getattr(self.pet.gaze, "eyes", None)
        self.assertIsNotNone(eyes)
        self.assertGreater(eyes[1], 0.4)
        self.assertIs(self.pet.source_frame, self.pet.frames["idle"][0])
        for n in range(1, 9):
            self.tick_pointer(101 + n / 30, 96, 104)
            self.assertIn(self.pet.source_frame, (self.pet.frames["idle"][0], self.pet.frames["idle"][3]))

    def test_first_look_reaches_two_pixels_even_after_a_short_timer_interval(self):
        self.pet.state = replace(self.pet.state, mood=PetMood.IDLE)
        self.pet.gaze = Gaze()
        self.pet.last_motion_at = 100.995
        self.tick_pointer(101, 143, 77)
        self.assertGreater(self.pet.gaze.eyes[0], 2.0)
        self.assertIsNone(self.pet.gaze.direction)

    def test_near_face_tracking_scales_and_releases_outside_the_head(self):
        self.pet._apply_desktop_options(140, "preview", True, False)
        self.pet.root.update_idletasks()
        self.tick_pointer(101, 72, 85)
        eyes = getattr(self.pet.gaze, "eyes", None)
        self.assertIsNotNone(eyes)
        self.assertLess(eyes[0], 0)
        for i in range(1, 12):
            self.tick_pointer(101 + i / 30, 225, 75)
        self.assertIsNone(self.pet.gaze.eyes)
        self.assertEqual(self.pet.gaze.direction, 2)

    def test_eye_shift_does_not_modify_the_original_muzzle_or_body(self):
        with Image.open(preview.ASSETS / "idle/frame_001.png") as original:
            original = original.convert("RGBA")
        shifted = shift_idle_eyes(original, -1.8, 1.7)
        self.assertNotEqual(original.crop((65, 49, 87, 70)).tobytes(), shifted.crop((65, 49, 87, 70)).tobytes())
        self.assertEqual(original.crop((0, 70, 192, 208)).tobytes(), shifted.crop((0, 70, 192, 208)).tobytes())
        self.assertEqual(original.getchannel("A").tobytes(), shifted.getchannel("A").tobytes())
