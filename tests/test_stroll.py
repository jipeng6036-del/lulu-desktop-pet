"""Constrain the short walk to Lulu's current work area and horizontal floor."""

import unittest

from lulu_pet.displays import Rect
from lulu_pet.movement import Motion, Point
from lulu_pet.stroll import Stroll, StrollPhase


class StrollTests(unittest.TestCase):
    def test_out_look_home_respects_the_work_area_at_every_scale_and_speed(self):
        for scale in (.6, 1, 1.25, 1.965, 2.8):
            for hz in (15, 30, 60):
                for side in (-1, 1):
                    with self.subTest(scale=scale, hz=hz, side=side):
                        area = Rect(-1920, -220, 1920, 1080)
                        w, h = round(192*scale), round(208*scale)
                        x = area.x if side == 1 else area.right-w
                        start = Point(x, area.bottom-h)
                        walk = Stroll.plan(start, area, w, h, scale, prefer=-side)
                        self.assertIsNotNone(walk)
                        self.assertEqual(walk.direction, side)
                        motion = Motion(start.x, start.y)
                        phases, glance = [], []
                        for _ in range(hz*9):
                            if not phases or phases[-1] != walk.phase:
                                phases.append(walk.phase)
                            if walk.phase == StrollPhase.DONE:
                                break
                            before = motion
                            motion = walk.advance(motion, 1/hz, None)
                            self.assertEqual(motion.y, start.y)
                            self.assertGreaterEqual(motion.x, area.x)
                            self.assertLessEqual(motion.x+w, area.right)
                            self.assertLessEqual(abs(motion.x-before.x)*hz/scale, 145)
                            if walk.phase == StrollPhase.LOOK:
                                self.assertEqual(motion.x, walk.destination.x)
                                glance.append(walk.glance*side)
                        self.assertEqual(phases, [StrollPhase.OUT, StrollPhase.LOOK,
                                                  StrollPhase.HOME, StrollPhase.DONE])
                        self.assertGreater(max(glance), .7)
                        self.assertEqual(glance[0], 0)
                        self.assertLess(glance[-1], .1)
                        self.assertEqual(motion, Motion(start.x, start.y))

    def test_side_preference_never_requires_crossing_a_monitor_or_hiding_the_pet(self):
        origin = Point(210, 100)
        for prefer in (1, -1):
            walk = Stroll.plan(origin, Rect(0, 0, 700, 600), 192, 208, 1, prefer=prefer)
            self.assertEqual(walk.direction, prefer)
        for width in (190, 210, 238, 260):
            self.assertIsNone(Stroll.plan(Point(20, 8), Rect(0, 0, width, 300), 192, 208, 1))
        self.assertIsNone(Stroll.plan(Point(-20, 5), Rect(0, 0, 920, 300), 192, 208, 1))

    def test_each_leg_turns_on_the_spot_and_never_slides_in_a_front_pose(self):
        origin = Point(420, 250)
        walk = Stroll.plan(origin, Rect(0, 0, 1000, 780), 192, 208, 1)
        motion = Motion(origin.x, origin.y)
        turns = 0
        for _ in range(230):
            old = motion
            motion = walk.advance(old, 1/30, None)
            if 0 < abs(walk.facing) < .68:
                turns += 1
                self.assertEqual(old.x, motion.x)
            if abs(motion.x-old.x) > .7:
                self.assertGreaterEqual(abs(walk.facing), .68)
                self.assertGreater((motion.x-old.x)*walk.facing, 0)
        self.assertGreaterEqual(turns, 32)
        self.assertEqual(walk.facing, 0.)

    def test_cushion_and_taskbar_limit_the_route(self):
        area = Rect(-880, 30, 880, 720)
        origin = Point(-540, 542)
        walk = Stroll.plan(origin, area, 192, 208, 1, prefer=1, cushion=Point(-370, 542))
        self.assertEqual(walk.direction, -1)
        self.assertEqual(walk.destination.y+208, area.bottom)
        self.assertIsNone(Stroll.plan(Point(-868, 542), area, 192, 208, 1, cushion=Point(-728, 549)))

    def test_cursor_left_from_the_menu_is_ignored_until_the_user_moves(self):
        start = Point(500, 250)
        walk = Stroll.plan(start, Rect(0, 0, 900, 780), 192, 208, 1)
        motion = Motion(start.x, start.y)
        for i in range(17):
            motion = walk.advance(motion, 1/30, Point(588+i%3, 316))
        self.assertEqual(walk.phase, StrollPhase.OUT)
        for _ in range(8):
            motion = walk.advance(motion, 1/30, Point(round(motion.x)+96, 333))
        self.assertEqual(walk.phase, StrollPhase.OUT)
        for _ in range(3):
            motion = walk.advance(motion, 1/30, Point(round(motion.x)+96, 333))
        self.assertEqual(walk.phase, StrollPhase.NOTICE)
        stopped = motion
        for _ in range(12):
            motion = walk.advance(motion, 1/30, Point(round(motion.x)+116, 333))
        self.assertEqual(stopped, motion)
        for _ in range(42):
            motion = walk.advance(motion, 1/30, Point(round(motion.x)+106, 333))
        self.assertEqual(walk.phase, StrollPhase.NOTICE)
        self.assertEqual(stopped, motion)
        for _ in range(22):
            motion = walk.advance(motion, 1/30, None)
        self.assertEqual(walk.phase, StrollPhase.HOME)
        for _ in range(180):
            motion = walk.advance(motion, 1/30, Point(590, 321))
        self.assertEqual(walk.phase, StrollPhase.DONE)
        self.assertEqual(motion, Motion(start.x, start.y))

    def test_early_recall_and_long_scheduler_gap_both_stay_local(self):
        start = Point(340, 250)
        walk = Stroll.plan(start, Rect(0, 0, 900, 780), 192, 208, 1)
        motion = Motion(start.x, start.y)
        for _ in range(12):
            motion = walk.advance(motion, 1/30, None)
        before = motion
        motion = walk.advance(motion, 40, None)
        self.assertLessEqual(abs(motion.x-before.x), 15)
        walk.recall()
        for _ in range(150):
            motion = walk.advance(motion, .04, None)
            self.assertNotEqual(walk.phase, StrollPhase.LOOK)
        self.assertEqual(motion, Motion(start.x, start.y))
