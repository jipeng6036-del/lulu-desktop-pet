from math import cos, pi, sin
import unittest

from lulu_pet.companion import Action
from lulu_pet.pointer_play import PointerPlay


def loops(tracker, *, start=100, direction=1, cycles=2, seconds=1.0, fps=30, scale=1.0,
          x=85, span=24, drift=2, hold=.25):
    hits = []
    for tick in range(round((seconds+hold)*fps)+1):
        now = tick/fps
        phase = min(1, now/seconds)*cycles*2*pi
        dx = round(scale*(x+drift*sin(phase)))
        dy = round(scale*direction*span*cos(phase))
        action = tracker.sample(start+now, dx, dy, scale)
        if action:
            hits.append(action)
    return hits


class PointerPlayTests(unittest.TestCase):
    def test_two_loops_work_on_either_side_at_different_speeds_and_scales(self):
        for scale in (.6, 1, 1.25, 1.965, 2.8):
            for x in (-105, 72):
                for direction in (-1, 1):
                    for fps, seconds in ((20, .65), (30, 1), (60, 1.35)):
                        with self.subTest(scale=scale, x=x, direction=direction, fps=fps):
                            hits = loops(PointerPlay(), scale=scale, x=x, direction=direction, fps=fps,
                                         seconds=seconds)
                            self.assertEqual(hits, [Action.MIRROR_NOD])

    def test_passing_through_or_shaking_near_the_wrong_place_does_not_count(self):
        for kwargs in (dict(cycles=1), dict(x=20), dict(x=43), dict(x=129), dict(x=175),
                       dict(span=10), dict(span=15), dict(span=76), dict(drift=20),
                       dict(seconds=.19), dict(seconds=2.4), dict(drift=34), dict(hold=0), dict(hold=.08)):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(loops(PointerPlay(), **kwargs), [])

    def test_a_press_or_a_tracking_gap_cannot_complete_an_old_gesture(self):
        for interruption in ("cancel", "miss", "reversed clock"):
            with self.subTest(interruption=interruption):
                tracker = PointerPlay()
                self.assertFalse(loops(tracker, cycles=1, seconds=.5, hold=0))
                if interruption == "cancel":
                    tracker.cancel()
                start = {"cancel": 100.55, "miss": 100.8, "reversed clock": 99}[interruption]
                self.assertFalse(loops(tracker, cycles=1, seconds=.5, start=start))

    def test_the_last_stop_can_be_centered_or_after_an_extra_turn(self):
        for direction in (-1, 1):
            tracker = PointerPlay()
            self.assertFalse(loops(tracker, direction=direction, hold=0))
            self.assertIsNone(tracker.sample(101.07, 85, 0, 1))
            self.assertEqual(tracker.sample(101.27, 85, 1, 1), Action.MIRROR_NOD)
        for cycles, seconds in ((2, 1.62), (2.5, 1.32), (3, 1.45)):
            with self.subTest(cycles=cycles, seconds=seconds):
                self.assertEqual(loops(PointerPlay(), cycles=cycles, seconds=seconds), [Action.MIRROR_NOD])

    def test_settling_after_the_gesture_does_not_wait_indefinitely(self):
        tracker = PointerPlay()
        self.assertFalse(loops(tracker, hold=0))
        for tick in range(11):
            y = 8 if tick % 2 else -8
            self.assertIsNone(tracker.sample(101.06+tick*.06, 85, y, 1))
        self.assertIsNone(tracker.sample(101.9, 85, -24, 1))
        self.assertIsNone(tracker.sample(102.10, 85, -24, 1))

    def test_nod_has_a_cooldown_but_never_blocks_the_horizontal_game(self):
        tracker = PointerPlay()
        self.assertEqual(loops(tracker), [Action.MIRROR_NOD])
        tracker.cancel()
        self.assertFalse(loops(tracker, start=102))
        self.assertEqual([tracker.sample(104+i*.2, x, 0, 1) for i, x in enumerate((50, -50, 50, -50))],
                         [None, None, None, Action.DANCE])
        self.assertEqual(loops(tracker, start=116), [Action.MIRROR_NOD])
