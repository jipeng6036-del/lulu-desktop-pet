import unittest
from unittest.mock import Mock, patch

from lulu_pet.companion import Action
import test_work_touch_preview as preview


class LiveTouchPreviewTests(unittest.TestCase):
    setUp = preview.WorkTouchPreviewTests.setUp
    event = preview.WorkTouchPreviewTests.event
    act = preview.WorkTouchPreviewTests.act
    paint = preview.WorkTouchPreviewTests.paint
    pixels = preview.WorkTouchPreviewTests.pixels

    def test_small_vertical_strokes_change_the_pose_without_moving_window(self):
        pointer = self.event()
        origin = (self.pet.root.winfo_x(), self.pet.root.winfo_y())
        self.act(101, self.pet._on_press, pointer)
        for tick in range(1, 19):
            self.paint(101 + tick / 30)
        self.act(101.7, self.pet._on_drag, self.event(96, 84))
        self.paint(101.8)
        down = self.pixels()
        self.act(101.9, self.pet._on_drag, self.event(96, 67))
        self.paint(102)
        self.assertNotEqual(down, self.pixels())
        self.assertEqual((self.pet.root.winfo_x(), self.pet.root.winfo_y()), origin)
        self.assertFalse(self.pet.drag_active)
        self.assertGreater(abs(self.pet.live_touch.pose.y) if hasattr(self.pet, "live_touch") else 0, 0.35)

    def test_long_hold_releases_from_same_family_and_moves_without_queued_clip(self):
        pointer = self.event(105)
        self.act(101, self.pet._on_press, pointer)
        for tick in range(1, 61):
            self.paint(101 + tick / 30)
        last = self.pixels()
        self.act(103.01, self.pet._on_release, pointer)
        self.assertEqual(last, self.pixels())
        tokens, distinct = set(), set()
        for tick in range(1, 45):
            self.paint(103.01 + tick / 30)
            tokens.add(self.pet.animator.dense_token[0])
            distinct.add(self.pixels())
        self.assertEqual(tokens, {"touch-relax-enter"})
        self.assertGreater(len(distinct), 20)
        self.paint(104.7)
        self.assertEqual(self.pet.companion.action, Action.NONE)

    def test_drag_during_held_touch_moves_now_and_retires_touch(self):
        pointer = self.event()
        self.act(101, self.pet._on_press, pointer)
        for tick in range(1, 35):
            self.paint(101 + tick / 30)
        token = self.pet.animator.dense_token
        moved = self.event(137, 87)
        offset = self.pet.drag_offset
        with patch.object(self.pet, "_place", new=Mock(wraps=self.pet._place)) as place:
            self.act(102.2, self.pet._on_drag, moved)
        point = place.call_args.args[0]
        self.assertTrue(self.pet.drag_active)
        self.assertEqual((point.x, point.y), (moved.x_root - offset[0], moved.y_root - offset[1]))
        self.assertEqual(self.pet.animator.last_action, "lift")
        self.assertEqual(self.pet.animator.dense_token, token)
        self.paint(102.48)
        self.assertTrue(self.pet.animator.dense_token[0].startswith("lift"))
        self.act(102.5, self.pet._on_release, moved)
        for tick in range(1, 65):
            self.paint(102.5 + tick / 30)
            self.assertEqual(self.pet.companion.action, Action.NONE)
            current = self.pet.animator.dense_token
            self.assertFalse(current and current[0].startswith("touch-"))

    def test_drop_before_lift_finishes_does_not_raise_the_body_after_release(self):
        self.act(101, self.pet._on_press, self.event())
        self.paint(101.7)
        moved = self.event(139, 91)
        self.act(101.71, self.pet._on_drag, moved)
        self.assertTrue(self.pet.drag_active)
        self.act(101.76, self.pet._on_release, moved)
        for tick in range(1, 25):
            self.paint(101.76 + tick / 30)
            self.assertEqual(self.pet.companion.action, Action.NONE)
            token = self.pet.animator.dense_token
            self.assertFalse(token and token[0].startswith(("lift", "land")))
