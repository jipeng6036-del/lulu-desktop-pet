from dataclasses import replace
import unittest
from unittest.mock import patch

from lulu_pet.companion import Gaze, follow_gaze
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
import test_work_touch_preview as touch_preview


class CursorResponseTests(unittest.TestCase):
    def test_nearby_side_pointer_reaches_face_within_150_ms(self):
        gaze = Gaze()
        for step in range(1, 5):
            gaze = follow_gaze(gaze, 120, 0, 0.033, step * 0.033)
        self.assertEqual(gaze.direction, 2)
        self.assertLessEqual(gaze.head_ready_at, 0.15)

    def test_moving_to_another_sector_does_not_repeat_front_facing_eye_stage(self):
        gaze = Gaze(x=1, y=0, direction=2, head_ready_at=0)
        for step in range(1, 14):
            now = step * 0.033
            gaze = follow_gaze(gaze, 120, -120, 0.033, now)
            if gaze.direction == 1:
                self.assertLessEqual(gaze.head_ready_at, now)
                return
        self.fail("The head never reached the new sector")


class GazePresentationTests(unittest.TestCase):
    setUp = touch_preview.WorkTouchPreviewTests.setUp

    def test_diagonal_does_not_first_display_eyes_looking_straight_up(self):
        self.pet.state = replace(self.pet.state, mood=PetMood.IDLE)
        for direction in (1, 3, 5, 7):
            with self.subTest(direction=direction):
                self.pet.gaze = Gaze(direction=direction, head_ready_at=102.0)
                with patch("time.monotonic", return_value=101.0):
                    self.pet._show_current_frame()
                self.assertIs(self.pet.source_frame, self.pet.frames["gaze"][direction])

    def test_work_mode_can_see_the_same_nearby_pointer_at_larger_scale(self):
        self.pet._apply_desktop_options(140, "preview", True, False)
        root = self.pet.root
        root.update_idletasks()
        x = self.pet.label.winfo_rootx() + round(root.winfo_width() / 2 + 140 * self.pet.render_scale)
        y = self.pet.label.winfo_rooty() + round(root.winfo_height() * 0.36)
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: Point(x, y)):
            for tick in range(1, 16):
                with patch("time.monotonic", return_value=100 + tick / 30):
                    self.pet._advance_motion()
                root.after_cancel(self.pet.motion_job)
        self.assertEqual(self.pet.gaze.direction, 2)
