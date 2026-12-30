import math
import unittest

from lulu_pet.motion_feel import LiveTouch, MotionFeel, spring


class MotionFeelTests(unittest.TestCase):
    def test_nuzzle_keeps_contact_then_leans_toward_the_last_stroke(self):
        for pointer, direction in ((79, -1), (113, 1)):
            with self.subTest(pointer=pointer):
                touch = LiveTouch()
                touch.begin(0, 96, 75)
                touch.move(pointer, 75)
                for tick in range(1, 31):
                    held = touch.sample(tick / 30)
                touch.end(1, 1.5, nuzzle=True)
                self.assertEqual(touch.sample(1), held)
                early = touch.sample(1.25)
                self.assertEqual(early.relax, held.relax)
                self.assertGreater(direction * (early.x - held.x), 0)
                self.assertIsNone(touch.sample(2.5))

    def test_spring_is_stable_across_frame_rates(self):
        results = []
        for fps in (24, 30, 60, 120):
            x = v = 0.0
            for _ in range(fps):
                x, v = spring(x, v, 1, 1 / fps, 20)
                self.assertTrue(math.isfinite(x))
                self.assertTrue(0 <= x <= 1)
            results.append(x)
        self.assertLess(max(results) - min(results), 1e-8)

    def test_hand_sway_settles_even_when_no_more_pointer_events_arrive(self):
        feel = MotionFeel(0)
        feel.move_hand(0, 0, 0)
        feel.move_hand(0.04, 100, 0)
        first = feel.sample(0.07, True, (100, 0))
        self.assertLess(first.sway, 0)
        for tick in range(1, 61):
            last = feel.sample(0.07 + tick / 30, True, (100, 0))
        self.assertLess(abs(last.sway), 0.0001)
        self.assertGreater(last.lift, 0.99)

    def test_suspended_sway_carries_through_a_reversal_at_the_grip(self):
        feel = MotionFeel(0)
        grip = (106, 149)
        feel.begin_hand(0, 0, 0, grip)
        for tick in range(1, 9):
            feel.move_hand(tick / 30, tick * 18, 0)
            right = feel.sample(tick / 30, True, (tick * 18, 0))
        self.assertEqual(right.grip, grip)
        self.assertLess(right.sway, -0.03)
        feel.move_hand(9 / 30, 126, 0)
        self.assertLess(feel.sample(9 / 30, True, (126, 0)).sway, 0)
        for tick in range(10, 17):
            x = (16 - tick) * 18
            feel.move_hand(tick / 30, x, 0)
            left = feel.sample(tick / 30, True, (x, 0))
        self.assertGreater(left.sway, 0.03)
        feel.drop(17 / 30, (0, 0))
        self.assertIsNone(feel.sample(17 / 30, False, (0, 0)).grip)

    def test_the_same_hand_path_sways_equally_at_different_input_rates(self):
        def drag(step):
            feel = MotionFeel(0)
            feel.begin_hand(0., 0., 0., (112, 151))
            poses = []
            for ms in range(step, 769, step):
                x = min(ms, 768-ms) / 2
                feel.move_hand(ms/1000, x, 0)
                if ms % 32 == 0:
                    poses.append(feel.sample(ms/1000, True, (x, 0)).sway)
            return poses

        reference = drag(16)
        self.assertLess(reference[11], -.04)
        self.assertGreater(reference[-1], .04)
        for step in (1, 2, 4, 8, 32):
            with self.subTest(interval_ms=step):
                errors = [abs(x-y) for x, y in zip(reference, drag(step))]
                self.assertLess(max(errors), .003)

    def test_sway_respects_clock_shifts_and_never_carries_a_stale_grip(self):
        feel = MotionFeel(0)
        feel.begin_hand(0, 0, 0, (112, 151))
        for i in range(1, 13):
            feel.move_hand(i/1000, i/2, 0)
        feel.shift_clock(80)
        feel.move_hand(80.016, 8, 0)
        self.assertAlmostEqual(feel.sway_target, -.05)
        feel.drop(80.02)
        feel.begin_hand(80.021, 210, 0, (91, 80))
        feel.move_hand(80.025, 210, 0)
        self.assertEqual(feel.sway_target, 0)

    def test_release_has_a_bounded_landing_and_then_becomes_still(self):
        feel = MotionFeel(0)
        for tick in range(30):
            feel.sample(tick / 30, True, (50, 50))
        feel.drop(1)
        styles = [feel.sample(1 + tick / 30, False, (50, 50)) for tick in range(61)]
        self.assertGreater(max(s.squash for s in styles), 0.01)
        self.assertLess(max(abs(s.squash) for s in styles), 0.05)
        self.assertLess(styles[-1].lift, 0.0001)
        self.assertEqual(styles[-1].squash, 0)

    def test_body_release_rebounds_under_the_same_pose_and_settles_before_double_deadline(self):
        feel = MotionFeel(0)
        feel.sample(0.045, False, (50, 50), pressed=True)
        feel.release_body_press(0.045)
        self.assertLess(feel.sample(0.078, False, (50, 50)).squash, -0.008)
        self.assertLess(abs(feel.sample(0.28, False, (50, 50)).squash), 0.001)
        self.assertIsNone(feel.body_release_at)

    def test_body_release_does_not_transfer_to_a_drag(self):
        feel = MotionFeel(0)
        feel.release_body_press(0.05)
        feel.begin_hand(0.07, 50, 50, (110, 145))
        self.assertIsNone(feel.body_release_at)
        self.assertEqual(feel.sample(0.08, True, (50, 50)).squash, 0)

    def test_gait_is_distance_driven_and_does_not_walk_when_held_or_idle(self):
        feel = MotionFeel(0)
        feel.sample(0, False, (0, 0))
        walking = feel.sample(0.033, False, (5, 0))
        self.assertGreater(walking.phase, 0)
        self.assertGreater(walking.stride, 0)
        held = feel.sample(0.066, True, (100, 0))
        self.assertEqual(walking.phase, held.phase)
        idle = feel.sample(0.1, False, (100, 0))
        self.assertEqual(held.phase, idle.phase)

    def test_pause_shifts_landing_clock(self):
        feel = MotionFeel(0)
        feel.drop(1)
        before = feel.sample(1.1, False, (0, 0))
        feel.shift_clock(100)
        after = feel.sample(101.1, False, (0, 0))
        self.assertAlmostEqual(before.squash, after.squash)
