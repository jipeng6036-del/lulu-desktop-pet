"""A peek at the bottom of a work area is a temporary presentation."""

import unittest

from lulu_pet.displays import Rect
from lulu_pet.edge_peek import EdgePeek
from lulu_pet.movement import Point


class EdgePeekTests(unittest.TestCase):
    def test_head_appears_above_the_work_area_without_crossing_into_the_next_display(self):
        for work in (Rect(0, 0, 1280, 720), Rect(-1600, -400, 1440, 900)):
            for scale in (1, 1.25, 1.965):
                width, height = round(192*scale), round(208*scale)
                origin = Point(work.x+180, work.y+40)
                peek = EdgePeek.plan(origin, work, width, height, scale)
                self.assertIsNotNone(peek)
                path = []
                for _ in range(45):
                    path.append(peek.point.y+peek.shift)
                    self.assertEqual(peek.point.x, origin.x)
                    self.assertEqual(peek.point, work.clamp(peek.point, width, height))
                    self.assertLessEqual(peek.point.y+peek.shift+round(114*scale), work.bottom)
                    peek.advance(1/60)
                self.assertEqual(path, sorted(path))
                self.assertEqual(path[0], origin.y)
                self.assertTrue(peek.parked)
                self.assertEqual(peek.shift, round(88*scale))
                self.assertEqual(peek.point.y+height, work.bottom)
                self.assertEqual(peek.contact, 0.)
                peek.recall()
                for _ in range(45):
                    peek.advance(1/60)
                self.assertTrue(peek.finished)
                self.assertEqual(peek.shift, 0)
                self.assertEqual(peek.contact, 1.)
                self.assertEqual(peek.point, origin)

    def test_recall_during_entry_continues_from_the_actual_visible_height(self):
        for interval in (.02, .12, .22, .41):
            peek = EdgePeek.plan(Point(40, 250), Rect(0, 0, 840, 550), 192, 208, 1.)
            peek.advance(interval)
            last = peek.point.y+peek.shift
            peek.recall()
            self.assertEqual(peek.point.y+peek.shift, last)
            for _ in range(35):
                peek.advance(.016)
                y = peek.point.y+peek.shift
                self.assertLessEqual(y, last)
                last = y
            self.assertTrue(peek.finished)

    def test_quiet_entry_and_recall_are_immediate_even_at_bottom(self):
        peek = EdgePeek.plan(Point(40, 392), Rect(0, 0, 800, 600), 192, 208, 1., instant=True)
        self.assertTrue(peek.parked)
        self.assertEqual(peek.shift, 88)
        peek.recall()
        self.assertTrue(peek.finished)
        self.assertEqual(peek.shift, 0)

    def test_rejects_an_origin_outside_the_actual_work_area(self):
        area = Rect(-600, -100, 560, 400)
        self.assertIsNone(EdgePeek.plan(Point(-30, 0), area, 192, 208, 1.))
        self.assertIsNone(EdgePeek.plan(Point(-600, -100), area, 576, 624, 3.))
