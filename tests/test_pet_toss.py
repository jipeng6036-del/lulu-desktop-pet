import unittest

from lulu_pet.pet_toss import PointerTrail, PetToss
from lulu_pet.displays import Rect
from lulu_pet.movement import Point


class PetTossTests(unittest.TestCase):
    def test_repeated_samples_before_liftoff_do_not_dilute_a_real_flick(self):
        for interval in (1, 4, 8, 16, 25, 33):
            with self.subTest(interval=interval):
                trail = PointerTrail()
                trail.add(100., Point(0, 0))
                for ms in range(interval, 201, interval):
                    trail.hold(100.+ms/1000, 3)
                trail.add(100.23, Point(73, 0))
                velocity = trail.release(100.23, 1.)
                self.assertIsNotNone(velocity)
                self.assertGreater(velocity[0], 0)

    def test_a_stop_against_a_ceiling_or_floor_keeps_a_sideways_throw(self):
        for scale in (.6, 1., 1.965, 2.8):
            for side in (-1, 1):
                with self.subTest(scale=scale, side=side):
                    trail = PointerTrail()
                    for ms, x, y in ((0, 0, 0), (50, 60, 100), (80, 80, 100), (110, 115, 100)):
                        trail.add(100.+ms/1000, Point(round(x*scale), round(side*y*scale)))
                    span = round(100*scale)
                    velocity = trail.release(100.11, scale, limits=((-600, 600), (-span, span)))
                    self.assertGreater(velocity[0], 0)
                    self.assertEqual(velocity[1], 0)
                    self.assertNotEqual(trail.release(100.11, scale)[1], 0)

    def test_follow_the_last_clear_flick_even_when_it_ends_near_the_grab_point(self):
        for scale in (.6, 1., 1.965, 2.8):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (-1, 1)):
                for stop in (100, 0, -60):
                    with self.subTest(scale=scale, axis=(dx, dy), stop=stop):
                        trail = PointerTrail()
                        for t, length in ((0, 0), (.08, 180), (.14, stop)):
                            trail.add(t, Point(-580+round(dx*length*scale), 300+round(dy*length*scale)))
                        velocity = trail.release(.14, scale)
                        self.assertIsNotNone(velocity)
                        self.assertLess(velocity[0]*dx + velocity[1]*dy, 0)

    def test_high_rate_flicks_keep_enough_history_at_release(self):
        for hz in (125, 500, 1000, 2000, 8000):
            with self.subTest(hz=hz):
                trail = PointerTrail()
                for index in range(hz+1):
                    t = index/hz
                    trail.add(t, Point(round(1000*t), 280))
                velocity = trail.release(1., 1.)
                self.assertIsNotNone(velocity)
                self.assertTrue(800 < velocity[0] < 850)
                self.assertLessEqual(len(trail.samples), 128)

    def test_tiny_recoil_keeps_the_throw_but_a_deliberate_slow_turn_sets_down(self):
        for last in (149, 146, 125):
            trail = PointerTrail()
            for t, x in ((0, 0), (.04, 150), (.14, last)):
                trail.add(t, Point(x, 0))
            v = trail.release(.14, 1.)
            if last == 125:
                self.assertIsNone(v)
            else:
                self.assertGreater(v[0], 0)

    def test_reversing_twice_uses_the_latest_sustained_direction(self):
        trail = PointerTrail()
        for t, x in ((0, 0), (.05, 65), (.098, -65), (.15, 1)):
            trail.add(t, Point(x, 0))
        self.assertGreater(trail.release(.15, 1.)[0], 0)

    def test_sampling_between_reports_at_the_turn_preserves_a_gentle_setdown(self):
        for step in (8, 16, 25, 33):
            for offset in range(1, step+1):
                with self.subTest(step=step, offset=offset):
                    trail = PointerTrail()
                    for ms in (0, *range(offset, 140, step), 140):
                        x = 180*ms/80 if ms <= 80 else 180-16*(ms-80)/60
                        trail.add(ms/1000, Point(round(x), 0))
                    self.assertIsNone(trail.release(.14, 1.))

    def test_a_sample_across_the_turn_does_not_cancel_a_clear_final_flick(self):
        trail = PointerTrail()
        for ms, x in ((0, 0), (33, 17), (66, 35), (99, 29), (132, 6), (140, 1)):
            trail.add(ms/1000, Point(x, 0))
        velocity = trail.release(.14, 1.)
        self.assertIsNotNone(velocity)
        self.assertLess(velocity[0], 0)

    def test_a_slow_diagonal_finish_near_the_pixel_rounding_limit(self):
        for x, should_throw in ((38, True), (70, False)):
            # At 60% size both paths end with the same three-pixel recoil.
            # Only the second has already slowed to a stop before that.
            trail = PointerTrail()
            for ms, value in ((0, 0), (73, x), (106, 73), (140, 70)):
                trail.add(ms/1000, Point(value, value))
            self.assertEqual(trail.release(.14, .6) is not None, should_throw)

    def test_fast_release_is_bounded_but_pausing_before_release_is_gentle(self):
        trail=PointerTrail()
        for now,x in ((0,0),(0.04,30),(0.08,110),(0.12,180)):
            trail.add(now,Point(x,0))
        velocity=trail.release(0.13,1)
        self.assertIsNotNone(velocity)
        self.assertLessEqual(abs(velocity[0]),1200)
        self.assertIsNone(trail.release(0.4,1))

    def test_jitter_and_too_short_samples_do_not_throw(self):
        trail=PointerTrail()
        for now,x in ((0,0),(0.04,1),(0.08,0),(0.12,1)):
            trail.add(now,Point(x,0))
        self.assertIsNone(trail.release(0.13,1))
        trail=PointerTrail()
        trail.add(0,Point(0,0))
        trail.add(0.001,Point(100,0))
        self.assertIsNone(trail.release(0.002,1))

    def test_fixed_step_bounces_and_eventually_stops_in_negative_work_area(self):
        area=Rect(-1200,0,1200,900)
        toss=PetToss(Point(-500,200),(1100,-200),area,(192,208),0,1)
        positions=[]
        for tick in range(200):
            toss.advance(tick/60)
            p=toss.position
            self.assertTrue(area.x<=p.x<=area.right-192)
            self.assertTrue(area.y<=p.y<=area.bottom-208)
            positions.append(p)
        self.assertFalse(toss.active)
        self.assertGreater(len(set(positions)),20)
        self.assertGreater(toss.physics_steps,100)

    def test_pause_shifts_time_and_cancel_is_immediate(self):
        toss=PetToss(Point(300,100),(700,0),Rect(0,0,1200,900),(192,208),0,1,lift_started_at=-.8)
        toss.advance(0.1)
        before=toss.position
        toss.shift_clock(100)
        self.assertAlmostEqual(toss.lift_started_at, 99.2)
        toss.advance(100.1)
        self.assertEqual(toss.position,before)
        toss.cancel()
        toss.advance(200)
        self.assertFalse(toss.active)
        self.assertEqual(toss.position,before)
