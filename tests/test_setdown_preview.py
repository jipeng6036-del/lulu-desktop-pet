import unittest
from unittest.mock import Mock, patch

from lulu_pet.companion import Action
import test_work_touch_preview as preview


class SetdownPreviewTests(unittest.TestCase):
    setUp = preview.WorkTouchPreviewTests.setUp
    event = preview.WorkTouchPreviewTests.event
    act = preview.WorkTouchPreviewTests.act
    paint = preview.WorkTouchPreviewTests.paint
    pixels = preview.WorkTouchPreviewTests.pixels

    def lift(self, start=101.0):
        self.act(start, self.pet._on_press, self.event(112, 151))
        moved = self.event(152, 166)
        self.act(start + 0.05, self.pet._on_drag, moved)
        self.assertTrue(self.pet.drag_active)
        return moved

    def test_quick_drop_reverses_partial_lift_and_finishes_early(self):
        moved = self.lift()
        self.paint(101.17)
        start = self.pet.animator.dense_token[1]
        self.assertGreater(start, 0)
        self.act(101.18, self.pet._on_release, moved)
        self.paint(101.28)
        name, index = self.pet.animator.dense_token
        self.assertEqual(name, "lift-enter")
        self.assertLess(index, start)
        self.paint(101.47)
        self.assertEqual(self.pet.animator.last_action, "none")
        self.paint(101.52)
        self.assertEqual(self.pet.animator.last_action, "none")
        self.assertEqual(self.pet.companion.action, Action.NONE)

    def test_full_drop_preserves_the_release_frame_then_plants_feet(self):
        moved = self.lift()
        for tick in range(1, 18):
            self.paint(101.05 + tick / 30)
        self.assertEqual(self.pet.animator.dense_token[0], "lift-loop")
        before = self.pixels()
        self.act(101.65, self.pet._on_release, moved)
        self.assertEqual(before, self.pixels())
        for tick in range(9, 18):
            self.paint(101.65 + tick / 30)
            self.assertEqual(self.pet.animator.alpha.point(lambda a: 255 if a >= 96 else 0).getbbox()[3], 187)

    def test_regrab_reverses_the_visible_landing_and_moves_immediately(self):
        moved = self.lift()
        self.paint(101.6)
        self.act(101.61, self.pet._on_release, moved)
        self.paint(101.81)
        self.act(101.82, self.pet._on_press, self.event(112, 151))
        token = self.pet.animator.dense_token
        self.assertEqual(token[0], "land")
        again = self.event(158, 166)
        offset = self.pet.drag_offset
        with patch.object(self.pet, "_place", new=Mock(wraps=self.pet._place)) as place:
            self.act(101.83, self.pet._on_drag, again)
        self.assertTrue(self.pet.drag_active)
        point = place.call_args.args[0]
        self.assertEqual((point.x, point.y), (again.x_root - offset[0], again.y_root - offset[1]))
        self.assertEqual(self.pet.animator.dense_token, token)
        self.paint(101.96)
        self.assertEqual(self.pet.animator.dense_token[0], "land")
        self.assertLess(self.pet.animator.dense_token[1], token[1])
        self.act(101.98, self.pet._on_release, again)
        self.paint(102.7)
        self.assertEqual(self.pet.companion.action, Action.NONE)
        self.assertFalse(self.pet.drag_active)

    def test_regrab_does_not_restart_pickup_when_reverse_reaches_airborne(self):
        moved = self.lift()
        self.paint(101.6)
        self.act(101.61, self.pet._on_release, moved)
        self.paint(101.80)
        self.act(101.81, self.pet._on_press, self.event(112, 151))
        self.act(101.82, self.pet._on_drag, self.event(157, 170))
        poses=set()
        for at in (102.10, 102.25, 102.50):
            self.paint(at)
            self.assertEqual(self.pet.animator.dense_token[0], "lift-loop")
            poses.add(self.pixels())
        self.assertGreater(len(poses),1)
