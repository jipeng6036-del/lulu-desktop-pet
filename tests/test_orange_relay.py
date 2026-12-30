import unittest

from lulu_pet.fetch_game import Bounds, FetchGame, FetchPhase, HOLD_SECONDS, ROLL_HANDOFF_SECONDS
from lulu_pet.displays import Rect
from lulu_pet.movement import Motion, Point


class OrangeRelayTests(unittest.TestCase):
    def delivered(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0)
        game.delivered = True
        game.last_pet = game.origin
        game._enter(FetchPhase.DELIVER, 8)
        game.last_at = 8
        return game

    def test_arriving_over_the_returned_orange_just_before_timeout_allows_one_more_throw(self):
        for age in (2.46, 2.89, 2.966):
            with self.subTest(age=age):
                game = self.delivered()
                for elapsed, over in ((2.25, False), (age, True), (3., True), (3.16, True)):
                    game.advance(8+elapsed, game.origin, over_orange=over)
                self.assertEqual(game.phase, FetchPhase.DELIVER)
                point = game.ball_position
                game.grab(11.3, point)
                game.release(11.45, Point(point.x+60, point.y-20))
                self.assertEqual(game.phase, FetchPhase.FLIGHT)
                self.assertEqual(game.round_index, 1)
                game.delivered = True
                game._enter(FetchPhase.DELIVER, 16)
                game.advance(19, game.origin, over_orange=True)
                self.assertFalse(game.active)

    def test_no_late_reach_does_not_extend_delivery(self):
        for signals in (((1., True), (2.7, True), (3., True)),
                        ((2.2, False), (2.55, True), (2.95, False), (3., False)),
                        ((2.2, False), (2.96, True), (3., None)),
                        ((2.2, False), (3., True)),
                        ((2.8, None), (2.96, True), (3., True))):
            with self.subTest(signals=signals):
                game = self.delivered()
                for elapsed, over in signals:
                    game.advance(8+elapsed, game.origin, over_orange=over)
                self.assertTrue(game.success)
                self.assertFalse(game.active)

    def test_a_glancing_pass_at_the_deadline_is_not_a_full_extension(self):
        game = self.delivered()
        for elapsed, over in ((2.9, False), (2.98, True), (3., True), (3.03, False)):
            game.advance(8+elapsed, game.origin, over_orange=over)
        self.assertTrue(game.success)
        self.assertFalse(game.active)

    def test_extended_delivery_survives_pause_and_lost_grab_but_expires_once(self):
        game = self.delivered()
        for elapsed, over in ((2.2, False), (2.7, True), (3., True)):
            game.advance(8+elapsed, game.origin, over_orange=over)
        game.shift_clock(60.)
        game.advance(71.3, game.origin, over_orange=False)
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        game.grab(71.31, game.ball_position)
        game.abort_drag(71.91)
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        game.advance(72.1, game.origin, over_orange=True)
        self.assertTrue(game.active)
        game.advance(72.42, game.origin, over_orange=True)
        self.assertTrue(game.success)
        self.assertFalse(game.active)
        self.assertEqual(game.round_index, 0)

    def test_clicking_delivery_accepts_but_dragging_starts_a_new_round_without_a_menu(self):
        game = self.delivered()
        point = game.ball_position
        game.grab(8.1, point)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        game.release(8.2, point)
        self.assertEqual(game.phase, FetchPhase.DONE)
        self.assertTrue(game.success)
        game = self.delivered()
        origin = game.origin
        point = game.ball_position
        game.grab(8.1, point)
        moved = Point(point.x + 100, point.y - 40)
        game.drag(8.2, moved)
        game.release(8.3, moved)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertEqual(game.round_index, 1)
        self.assertFalse(game.delivered)
        self.assertFalse(game.success)
        self.assertEqual(game.origin, origin)
        self.assertAlmostEqual(game.deadline, 32.1)

    def test_relay_hold_pause_and_timeout_remain_finite(self):
        game = self.delivered()
        game.grab(8.1, game.ball_position)
        before = game.deadline
        game.shift_clock(100)
        self.assertEqual(game.deadline, before + 100)
        game.advance(game.deadline + 1, game.origin)
        self.assertFalse(game.active)
        self.assertEqual(game.round_index, 0)
        self.assertTrue(game.success, "Already delivered round remains successful; no new round was awarded")

    def test_cancelled_handoff_restores_the_actual_offer_pose_and_click_semantics(self):
        game = self.delivered()
        game.advance(8.63, game.origin)
        shown = game.ball_position
        game.grab(8.65, shown)
        game.drag(8.73, Point(shown.x+95, shown.y-40))
        game.shift_clock(20)
        game.advance(29, game.origin)
        game.abort_drag(29.1)
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        self.assertEqual(game.ball_position, shown)
        self.assertAlmostEqual(game.last_at-game.phase_at, .63)
        self.assertIsNone(game.hold_deadline)
        game.release(29.15, Point(shown.x+95, shown.y-40))
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        game.grab(29.2, shown)
        game.release(29.3, shown)
        self.assertEqual(game.phase, FetchPhase.DONE)
        self.assertTrue(game.success)
        self.assertEqual(game.round_index, 0)

    def test_cancelled_handoff_can_still_relay_exactly_once(self):
        game = self.delivered()
        for t in (8.1, 8.4):
            game.grab(t, game.ball_position)
            game.abort_drag(t+.1)
        point = game.ball_position
        game.grab(8.6, point)
        game.release(8.75, Point(point.x+60, point.y-20))
        self.assertEqual(game.round_index, 1)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertFalse(game.delivered)
        game.cancel()
        self.assertFalse(game.success)

    def test_lost_grab_resumes_the_same_throw_in_flight_and_during_pursuit(self):
        for phase in (FetchPhase.FLIGHT, FetchPhase.CHASE):
            for direction in (-1, 1):
                with self.subTest(phase=phase, direction=direction):
                    self.compare_interrupted_throw(phase, direction)

    def compare_interrupted_throw(self, phase, direction):
        area = Rect(-1600, 0, 1600, 960)
        origin = Point(-930, 340)
        def thrown():
            game = FetchGame(origin, Bounds.for_work_area(area, 1), 0, offered=True, pet_area=area)
            point = game.ball_position
            game.grab(0, point)
            game.release(.125, Point(point.x+75*direction, point.y-44))
            return game

        game, uninterrupted = thrown(), thrown()
        motion, dt, offset = Motion(origin.x, origin.y), 1/32, 0
        for tick in range(640):
            now = .125 + tick*dt
            actor = Point(round(motion.x), round(motion.y))
            uninterrupted.advance(now, actor)
            game.advance(now+offset, actor)
            if not offset and game.phase == phase and now-game.phase_at >= .125:
                saved = game.ball_position
                game.grab(now, saved)
                self.assertEqual(game.phase, FetchPhase.DRAGGING)
                away = Point(saved.x-90*direction, saved.y-130)
                game.drag(now+.1, away)
                self.assertNotEqual(game.ball_position, saved)
                game.shift_clock(90.)
                offset = 121
                game.advance(now+offset, actor)
                game.abort_drag(now+offset)
                game.release(now+offset+.01, away)
                self.assertEqual(game.phase, phase)
                self.assertIsNone(game.hold_deadline)
                self.assertEqual(game.ball_position, saved)
                # The real pause froze both clocks. The 31-second grip
                # paused only the ball, while the empty paws settled.
                self.assertAlmostEqual(game.tracking_age(now+offset), uninterrupted.tracking_age(now)+31)
            self.assertEqual(game.phase, uninterrupted.phase)
            self.assertEqual(game.round_index, 0)
            self.assertEqual(game.ball_position, uninterrupted.ball_position)
            self.assertEqual(game.physics_steps, uninterrupted.physics_steps)
            self.assertAlmostEqual(game.deadline, uninterrupted.deadline+offset)
            self.assertAlmostEqual(game.body.angle, uninterrupted.body.angle)
            self.assertAlmostEqual(game.body.angular_velocity, uninterrupted.body.angular_velocity)
            for actual, expected in zip(game.body.velocity, uninterrupted.body.velocity):
                self.assertAlmostEqual(actual, expected)
            if game.phase in (FetchPhase.CHASE, FetchPhase.CARRY):
                motion = game.move_pet(motion, dt)
            if game.delivered:
                break
        self.assertTrue(offset)
        self.assertTrue(game.delivered)
        self.assertEqual(game.last_pet, origin)
        self.assertEqual(game.pickup_start, uninterrupted.pickup_start)

    def test_rolling_handoff_regains_its_own_short_deadline(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        game.delivered = True
        game._enter(FetchPhase.DELIVER, 8)
        game.last_at = 8.45
        game.grab(8.5, game.ball_position)
        game.abort_drag(9.)
        self.assertEqual(game.phase, FetchPhase.DELIVER)
        self.assertAlmostEqual(game.deadline, 9+ROLL_HANDOFF_SECONDS)
        game.advance(game.deadline, game.origin)
        self.assertFalse(game.active)
        self.assertTrue(game.success)

    def test_cancelled_grabs_resume_the_same_roll_from_each_automatic_phase(self):
        for phase in (FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH, FetchPhase.ROLL_PUSH,
                      FetchPhase.FLIGHT, FetchPhase.CHASE):
            for direction in (-1, 1):
                with self.subTest(phase=phase, direction=direction):
                    self.compare_interrupted_roll(phase, direction)

    def compare_interrupted_roll(self, phase, direction):
        def roll():
            return FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0,
                             mode="roll", roll_direction=direction)

        game, reference = roll(), roll()
        motion = Motion(500, 300)
        dt = 1/32
        offset = 0
        for tick in range(520):
            now = tick*dt
            pet = Point(round(motion.x), round(motion.y))
            reference.advance(now, pet)
            game.advance(now+offset, pet)
            if not offset and reference.phase == phase and now-reference.phase_at >= .125:
                point = game.ball_position
                game.grab(now, point)
                self.assertEqual(game.phase, FetchPhase.DRAGGING)
                moved = Point(point.x-direction*84, point.y-50)
                game.drag(now+.25, moved)
                self.assertNotEqual(game.ball_position, point)
                offset = 31
                game.advance(now+offset, pet)
                game.abort_drag(now+offset)
                # A delayed native button-up cannot launch a second orange.
                game.release(now+offset+.01, moved)
                self.assertIsNone(game.hold_deadline)
                self.assertEqual(game.round_index, 0)
                self.assertFalse(game.delivered)
                self.assertEqual(game.phase, reference.phase)
                self.assertAlmostEqual(game.deadline, reference.deadline+offset)
            self.assertEqual(game.phase, reference.phase)
            self.assertEqual(game.roll_presentation(), reference.roll_presentation())
            self.assertEqual(game.ball_position, reference.ball_position)
            self.assertAlmostEqual(game.body.angle, reference.body.angle)
            self.assertAlmostEqual(game.speed, reference.speed)
            if game.phase in (FetchPhase.CHASE, FetchPhase.CARRY):
                motion = game.move_pet(motion, dt)
            if game.delivered:
                break
        self.assertTrue(offset)
        self.assertTrue(game.delivered)
        self.assertEqual(game.last_pet, game.origin)
        self.assertEqual(game.pickup_start, reference.pickup_start)

    def test_a_cancelled_roll_on_a_tiny_display_still_waits_for_the_player(self):
        for width in (196, 240):
            with self.subTest(width=width):
                area = Rect(0, 0, width, 214)
                game = FetchGame(Point(0, 0), Bounds.for_work_area(area, 1), 0, mode="roll", pet_area=area)
                self.assertEqual(game.phase, FetchPhase.READY)
                point = game.ball_position
                game.grab(.1, point)
                game.drag(.2, Point(point.x+63, point.y))
                self.assertNotEqual(game.body.angle, 0.)
                game.abort_drag(1)
                self.assertEqual(game.phase, FetchPhase.READY)
                self.assertEqual(game.ball_position, point)
                self.assertEqual(game.body.angle, 0.)

    def test_roll_leaves_the_paws_upright_after_an_interrupted_handoff(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        game.body.angle = 7.65
        game.delivered = True
        game._enter(FetchPhase.DELIVER, 8)
        game.advance(8.5, game.origin)
        for start in (8.5, 9.):
            point = game.ball_position
            game.grab(start, point)
            self.assertEqual(game.body.angle, 0.)
            game.drag(start+.12, Point(point.x+90, point.y))
            self.assertAlmostEqual(game.body.angle, 90/game.radius)
            game.abort_drag(start+.15)
            self.assertEqual(game.phase, FetchPhase.DELIVER)
            self.assertEqual(game.ball_position, point)
            self.assertEqual(game.round_index, 0)

    def test_roll_regrab_mid_lowering_preserves_height_spin_and_time_across_pause(self):
        def start_roll():
            game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
            game.delivered = True
            game._enter(FetchPhase.DELIVER, 8)
            game.advance(8.5, game.origin)
            point = game.ball_position
            game.grab(8.5, point)
            game.release(8.55, Point(point.x+29, point.y))
            game.advance(8.6, game.origin)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertLess(game.ball_position.y, game.roll_y)
            return game

        game, reference = start_roll(), start_roll()
        point = game.ball_position
        game.grab(8.6, point)
        game.drag(8.7, Point(point.x-90, point.y))
        game.shift_clock(120.)
        game.advance(129.6, game.origin)
        game.abort_drag(129.6)
        for step in range(16):
            t = 8.6 + step/30
            game.advance(t+121, game.origin)
            reference.advance(t, reference.origin)
            # Both oranges follow the same arc. The interrupted round can
            # start chasing at .25s because its paws are already down.
            self.assertEqual(game.phase, FetchPhase.FLIGHT if step < 6 else FetchPhase.CHASE)
            self.assertEqual(reference.phase, FetchPhase.FLIGHT if step < 12 else FetchPhase.CHASE)
            self.assertEqual(game.ball_position, reference.ball_position)
            self.assertAlmostEqual(game.body.angle, reference.body.angle)
            self.assertAlmostEqual(game.deadline, reference.deadline+121)
            self.assertEqual(game.round_index, 1)
        self.assertEqual(game.ball_position.y, game.roll_y)

    def test_roll_timeout_is_terminal_even_if_a_late_cancel_and_release_arrive(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        point = game.ball_position
        game.grab(.25, point)
        game.drag(.5, Point(point.x+115, point.y))
        game.abort_drag(.25+HOLD_SECONDS)
        game.release(.4+HOLD_SECONDS, point)
        game.advance(1+HOLD_SECONDS, game.origin)
        self.assertFalse(game.active)
        self.assertFalse(game.success)
        self.assertEqual(game.speed, 0)
        self.assertEqual(game.round_index, 0)

    def test_player_roll_stops_on_the_floor_then_is_picked_up_and_carried_home(self):
        for direction in (-1, 1):
            with self.subTest(direction=direction):
                game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0,
                                 mode="roll", roll_direction=direction)
                point = game.ball_position
                game.grab(0.1, point)
                moved = Point(point.x + 100 * direction, point.y - 100)
                game.drag(0.2, Point(point.x + 55 * direction, point.y - 60))
                game.release(0.3, moved)
                self.assertEqual(game.body.velocity.y, 0)
                self.assertGreater(game.body.velocity.x * direction, 0, "A roll must follow the drag direction")
                self.assertLessEqual(abs(game.body.velocity.x), 340)
                self.assertLessEqual(abs(game.ball_position.y - game.roll_y), 2)
                motion = Motion(500, 300)
                phases = []
                previous_ball = game.ball_position
                planting = []
                for tick in range(700):
                    now = 0.3 + tick / 30
                    pet = Point(round(motion.x), round(motion.y))
                    game.advance(now, pet)
                    if not phases or phases[-1] != game.phase:
                        phases.append(game.phase)
                    if game.phase in {FetchPhase.FLIGHT, FetchPhase.CHASE}:
                        self.assertEqual(game.ball_position.y, game.roll_y)
                        self.assertGreaterEqual((game.ball_position.x - previous_ball.x) * direction, 0)
                        previous_ball = game.ball_position
                        if game.settled_at is not None:
                            planting.append(pet)
                    elif game.phase == FetchPhase.PICKUP:
                        self.assertEqual(game.pickup_start, previous_ball)
                        self.assertEqual(pet, game.target)
                        self.assertLessEqual(abs(pet.x + 96 - previous_ball.x), 1)
                        if now - game.phase_at < .3:
                            self.assertEqual(game.ball_position, previous_ball)
                    elif game.phase == FetchPhase.CARRY:
                        self.assertFalse(game.delivered)
                        self.assertEqual(game.ball_position.x, pet.x + 96)
                    if game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
                        motion = game.move_pet(motion, 1 / 30)
                    self.assertTrue(game.bounds.contains(game.ball_position, game.radius, tolerance=2))
                    if game.delivered:
                        break
                self.assertEqual(phases, [FetchPhase.FLIGHT, FetchPhase.CHASE, FetchPhase.PICKUP,
                                          FetchPhase.CARRY, FetchPhase.DELIVER])
                self.assertGreaterEqual(len(planting), 3)
                self.assertEqual(len(set(planting)), 1)
                self.assertGreater((planting[0].x - game.origin.x) * direction, 100)
                self.assertTrue(game.delivered)
                self.assertEqual(pet, game.origin)
                self.assertEqual(Point(round(game.body.position.x), round(game.body.position.y)), previous_ball)

    def test_unknown_roll_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="unknown")

    def test_roll_ground_matches_the_sprite_foot_baseline(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        self.assertEqual(game.roll_y + game.radius, 487)

    def test_roll_picks_up_and_returns_even_if_the_previous_window_no_longer_fits(self):
        area = Rect(-1710, -240, 1630, 950)
        for scale, offset, origin in (
            (1., Point(8, 31), Point(-1030, area.bottom-208)),
            (1.75, Point(0, 0), Point(-1030, area.y-24)),
            (1.965, Point(0, 0), Point(-1030, area.bottom-395)),
        ):
            with self.subTest(scale=scale, origin=origin):
                game = FetchGame(origin, Bounds.for_work_area(area, scale), 0, mode="roll",
                                 pet_area=area, scale=scale, client_offset=offset)
                start = area.clamp(origin, *game.pet_size)
                self.assertNotEqual(start, origin)
                motion = Motion(start.x, start.y)
                phases = set()
                for step in range(1, 701):
                    position = Point(round(motion.x), round(motion.y))
                    game.advance(step/30, position)
                    phases.add(game.phase)
                    if game.phase == FetchPhase.DELIVER or not game.active:
                        break
                    if game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
                        motion = game.move_pet(motion, 1/30)
                self.assertEqual(game.phase, FetchPhase.DELIVER)
                self.assertTrue({FetchPhase.PICKUP, FetchPhase.CARRY} <= phases)
                self.assertEqual(position, start)
                self.assertAlmostEqual(game.roll_y + game.radius, start.y + offset.y + 187*scale, delta=.5)

    def test_tapping_a_ground_orange_is_a_gentle_push(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        point = game.ball_position
        game.grab(0.1, point)
        game.release(0.2, point)
        self.assertLessEqual(abs(game.body.velocity.x), 140)

    def test_relay_does_not_repeat_a_fumble_without_the_existing_cooldown(self):
        game = self.delivered()
        game.variant = "fumble"
        point = game.ball_position
        game.grab(8.1, point)
        game.release(8.2, Point(point.x - 100, point.y))
        self.assertEqual(game.variant, "plain")

    def test_relay_drag_returning_to_press_location_is_not_misread_as_a_click(self):
        game = self.delivered()
        point = game.ball_position
        game.grab(8.1, point)
        game.drag(8.2, Point(point.x - 50, point.y))
        game.release(8.3, point)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertEqual(game.round_index, 1)

    def test_roll_pause_and_cancel_stop_without_awarding_a_delivery(self):
        game = FetchGame(Point(500, 300), Bounds(160, 80, 1020, 540), 0, mode="roll")
        game.advance(.2, game.origin)
        before = game.ball_position
        game.shift_clock(100)
        game.advance(100.3, game.origin)
        self.assertEqual(game.phase, FetchPhase.ROLL_LOOK)
        self.assertEqual(game.ball_position, before)
        game.cancel()
        game.advance(110, game.origin)
        self.assertEqual(game.ball_position, before)
        self.assertFalse(game.success)
        self.assertFalse(game.active)

    def test_edge_roll_stops_where_paws_can_reach_without_reversing(self):
        for direction in (-1, 1):
            with self.subTest(direction=direction):
                work = Rect(-1280, -80, 1280, 710)
                scale = 1.75
                origin = Point(-845, 160)
                game = FetchGame(origin, Bounds.for_work_area(work, scale), 0, mode="roll",
                                 scale=scale, pet_area=work, roll_direction=direction)
                start = game.ball_position
                game.grab(.1, start)
                edge = Point(start.x + direction * work.width, start.y - 100)
                game.release(.3, edge)
                landing = game.ball_position
                self.assertEqual(landing.x, game.roll_left if direction < 0 else game.roll_right)
                motion = Motion(origin.x, origin.y)
                for tick in range(400):
                    game.advance(.3 + tick / 30, Point(round(motion.x), round(motion.y)))
                    self.assertEqual(game.ball_position, landing)
                    if game.phase == FetchPhase.PICKUP:
                        break
                    if game.phase == FetchPhase.CHASE:
                        motion = game.move_pet(motion, 1 / 30)
                self.assertEqual(game.phase, FetchPhase.PICKUP)
                self.assertEqual(game.last_pet, game.target)
                self.assertEqual(game.last_pet.x, work.x if direction < 0 else work.right - game.pet_size[0])
