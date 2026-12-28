import unittest

from lulu_pet.displays import Rect
from lulu_pet.fetch_game import Bounds, FetchGame, FetchPhase
from lulu_pet.minigames import BasketGame, Hoop, RhythmGame, RhythmPhase
from lulu_pet.movement import Motion, Point


class BasketGameTests(unittest.TestCase):
    def make_basket(self, scale=1, *, right=False, width=1280, height=720):
        work = Rect(-width, -160, width, height)
        x = work.right - round(192*scale) if right else work.x
        origin = Point(x, work.bottom - round(208*scale))
        hoop = Hoop.on_display(work, origin, scale)
        return FetchGame(origin, Bounds.for_work_area(work, scale), 100, offered=True,
                         pet_area=work, scale=scale, basket=BasketGame(hoop))

    def test_keyboard_aim_can_drop_through_either_rim_on_a_scaled_display(self):
        for scale, width, height in ((1, 1280, 720), (1.25, 1920, 1080), (1.965, 1920, 1080), (2, 430, 460)):
            for right in (True, False):
                with self.subTest(scale=scale, right=right, width=width):
                    game = self.make_basket(scale, right=right, width=width, height=height)
                    hoop = game.basket.hoop
                    self.assertFalse(game.drop_basket(100))
                    for i in range(80):
                        ball = game.ball_position
                        self.assertTrue(game.bounds.contains(ball, game.radius))
                        dx = (1 if ball.x < hoop.x else -1) if not hoop.clears_rim(ball.x, 20*scale) else 0
                        dy = -1 if not dx and ball.y >= hoop.y - round(16*scale) else 0
                        if not (dx or dy):
                            break
                        self.assertTrue(game.aim_basket(100+i*.04, dx, dy))
                    self.assertTrue(game.basket_aim)
                    self.assertEqual(game.basket.shots, 0)
                    self.assertTrue(game.drop_basket(104))
                    self.assertFalse(game.basket_aim)
                    self.assertEqual(game.phase, FetchPhase.FLIGHT)
                    self.assertEqual(tuple(game.body.velocity), (0., 0.))
                    self.assertFalse(game.drop_basket(104.01))
                    self.assertFalse(game.aim_basket(104.02, 0, 1))
                    self.assertEqual(game.basket.score, 0)
                    for n in range(1, 75):
                        game.advance(104+n/60, game.origin)
                    self.assertEqual((game.basket.shots, game.basket.score), (1, 1))

    def test_keyboard_does_not_override_manual_aim_or_grant_extra_time_on_handoff(self):
        game = self.make_basket()
        game.aim_basket(101, 1, 0)
        deadline = game.hold_deadline
        for n in range(150):
            game.aim_basket(102, 1, 0)
        saved = game.ball_position
        self.assertTrue(game.bounds.contains(saved, game.radius))
        self.assertFalse(game.aim_basket(103, 1, 0))
        grip = Point(saved.x-5, saved.y+2)
        game.grab(110, grip)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        self.assertFalse(game.drop_basket(110.1))
        self.assertFalse(game.aim_basket(110.2, 0, -1))
        self.assertEqual(game.ball_position, saved)
        game.drag(110.3, Point(grip.x-60, grip.y-50))
        game.abort_drag(111)
        self.assertEqual(game.phase, FetchPhase.READY)
        self.assertEqual(game.ball_position, saved)
        self.assertEqual(game.hold_deadline, deadline)
        self.assertFalse(game.drop_basket(deadline))
        self.assertEqual(game.phase, FetchPhase.DONE)
        self.assertEqual(game.basket.shots, 0)

    def test_keyboard_shot_outside_the_rim_misses_and_a_stale_turn_cannot_fire(self):
        game = self.make_basket()
        self.assertFalse(game.aim_basket(124, 1, 0))
        self.assertFalse(game.drop_basket(125))
        self.assertEqual(game.basket.shots, 0)
        game = self.make_basket()
        self.assertTrue(game.aim_basket(101, 0, -1))
        self.assertTrue(game.drop_basket(102))
        for n in range(1, 91):
            game.advance(102 + n/60, game.origin)
        self.assertEqual((game.basket.shots, game.basket.score), (1, 0))

    def test_a_shot_scores_exactly_once_and_only_on_clean_downward_entry(self):
        hoop = Hoop(200, 160, 100)
        game = BasketGame(hoop)
        self.assertTrue(game.throw())
        self.assertFalse(game.throw())
        game.sample((200, 180), (200, 140), 20)
        game.sample((230, 140), (230, 180), 20)
        game.sample((200, 170), (200, 182), 20)
        self.assertEqual(game.score, 0)
        game.sample((160, 140), (220, 180), 20)
        game.sample((200, 140), (200, 180), 20)
        self.assertEqual(game.score, 1)
        self.assertEqual(game.shots, 1)

    def test_three_physics_throws_recover_even_when_the_second_misses(self):
        work, origin = Rect(0, 0, 1280, 720), Point(300, 280)
        hoop = Hoop.on_display(work, origin, 1)
        basket = BasketGame(hoop)
        game = FetchGame(origin, Bounds.for_work_area(work, 1), 0,
                         offered=True, pet_area=work, basket=basket)
        motion = Motion(origin.x, origin.y)
        now = 1.0
        for number, x in enumerate((hoop.x, hoop.x + hoop.width, hoop.x), 1):
            self.assertEqual(game.phase, FetchPhase.READY)
            self.assertEqual(game.ball_position, game.initial_ball)
            game.grab(now, game.ball_position)
            above = Point(x, hoop.y - 60)
            game.drag(now + 0.1, above)
            game.release(now + 0.4, above)
            game.release(now + 0.41, above)
            game.grab(now + 0.42, game.ball_position)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.assertEqual(basket.shots, number)
            now += 0.42
            for _ in range(1600):
                now += 1 / 60
                position = Point(round(motion.x), round(motion.y))
                game.advance(now, position)
                if game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
                    motion = game.move_pet(motion, 1 / 60)
                if game.phase in {FetchPhase.READY, FetchPhase.DONE}:
                    break
            self.assertEqual(game.phase, FetchPhase.DONE if number == 3 else FetchPhase.READY)
        self.assertTrue(basket.complete)
        self.assertTrue(game.success)
        self.assertEqual(basket.score, 2)
        self.assertEqual(basket.results, (True, False, True))
        basket.recovered()
        self.assertEqual(len(basket.results), 3)
        self.assertFalse(basket.throw())

    def test_abandoned_basketball_wait_and_active_hold_expire(self):
        work, origin = Rect(0, 0, 1280, 720), Point(300, 280)
        basket = BasketGame(Hoop.on_display(work, origin, 1))
        game = FetchGame(origin, Bounds.for_work_area(work, 1), 0,
                         offered=True, pet_area=work, basket=basket)
        game.advance(25.0, origin)
        self.assertEqual(game.phase, FetchPhase.DONE)
        self.assertEqual(basket.shots, 0)

        game = FetchGame(origin, Bounds.for_work_area(work, 1), 0,
                         offered=True, pet_area=work, basket=basket)
        game.grab(1.0, game.ball_position)
        game.advance(62.0, origin)
        self.assertEqual(game.phase, FetchPhase.DONE)
        self.assertEqual(basket.shots, 0)

    def test_a_late_grab_release_or_capture_loss_cannot_extend_the_turn(self):
        work, origin = Rect(0, 0, 1280, 720), Point(300, 280)
        for mode in ("basket", "fetch", "roll"):
            for step in ("grab", "move", "release", "cancel"):
                with self.subTest(mode=mode, step=step):
                    basket = BasketGame(Hoop.on_display(work, origin, 1)) if mode == "basket" else None
                    game = FetchGame(origin, Bounds.for_work_area(work, 1), 100, offered=True, pet_area=work,
                                     mode="roll" if mode == "roll" else "fetch", basket=basket)
                    if step == "grab":
                        game.grab(game.deadline, game.ball_position)
                    else:
                        game.grab(101, game.ball_position)
                        game.drag(102, Point(600, 140))
                        now = game.hold_deadline
                        if step == "cancel":
                            game.abort_drag(now)
                        elif step == "move":
                            game.drag(now, Point(615, 143))
                        else:
                            game.release(now, Point(615, 143))
                    self.assertEqual(game.phase, FetchPhase.DONE)
                    self.assertFalse(game.success)
                    if basket is not None:
                        self.assertEqual((basket.shots, basket.score), (0, 0))

    def test_a_valid_hold_outlives_the_original_wait_and_keeps_the_shot_on_a_tap(self):
        work, origin = Rect(0, 0, 1280, 720), Point(300, 280)
        basket = BasketGame(Hoop.on_display(work, origin, 1))
        game = FetchGame(origin, Bounds.for_work_area(work, 1), 100, offered=True, pet_area=work, basket=basket)
        game.grab(123, game.ball_position)
        game.release(182, game.ball_position)
        self.assertEqual(game.phase, FetchPhase.READY)
        self.assertEqual(basket.shots, 0)
        game.grab(183, game.ball_position)
        game.release(242, Point(600, 140))
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertEqual(basket.shots, 1)


class RhythmGameTests(unittest.TestCase):
    def test_demo_to_input_transition_cannot_count_as_a_first_beat(self):
        for method in ("press", "beat"):
            with self.subTest(method=method):
                game = RhythmGame(100)
                hit = game.beat if method == "beat" else lambda now: game.press(now, .26, .46)
                self.assertFalse(hit(101.85))
                self.assertEqual(game.phase, RhythmPhase.INPUT)
                self.assertIsNone(game.first_hit)
                self.assertTrue(hit(102))
                self.assertEqual(game.hits, 1)

    def test_retry_observes_the_panel_deadline_even_without_an_intervening_tick(self):
        game = RhythmGame(100)
        game.advance(102)
        game.advance(110)
        self.assertFalse(game.retry(110 + game.panel_timeout))
        self.assertEqual(game.phase, RhythmPhase.CLOSED)

    def test_demo_and_timed_input_progress_through_two_three_and_four_beats(self):
        rhythm = RhythmGame(100.0)
        now = 100.0
        for beats in (2, 3, 4):
            self.assertEqual(rhythm.phase, RhythmPhase.DEMO)
            self.assertEqual(rhythm.beats, beats)
            self.assertIsNone(rhythm.demo_beat(now + 0.3))
            self.assertEqual(rhythm.demo_beat(now + 0.6), 1)
            self.assertFalse(rhythm.press(now + 0.6, 0.27, 0.43))
            now += 3.6
            rhythm.advance(now)
            self.assertEqual(rhythm.phase, RhythmPhase.INPUT)
            self.assertFalse(rhythm.press(now, 0.79, 0.43))
            self.assertTrue(rhythm.press(now, 0.27, 0.43))
            self.assertFalse(rhythm.press(now + 0.08, 0.27, 0.43))
            offsets = rhythm.patterns[rhythm.level]
            for offset in offsets[1:]:
                self.assertTrue(rhythm.press(now + offset + 0.12, 0.27, 0.43))
            now += offsets[-1] + 0.12
            if beats < 4:
                self.assertEqual(rhythm.phase, RhythmPhase.NEXT)
                now += 0.8
                rhythm.advance(now)
        self.assertEqual(rhythm.phase, RhythmPhase.DONE)
        self.assertFalse(rhythm.press(now + 0.1, 0.27, 0.43))
        rhythm.advance(now + 10)
        self.assertEqual(rhythm.phase, RhythmPhase.CLOSED)

    def test_missed_beat_allows_one_retry_and_auto_closes(self):
        rhythm = RhythmGame(0)
        rhythm.advance(3)
        self.assertTrue(rhythm.press(3.2, 0.28, 0.42))
        self.assertFalse(rhythm.press(4.2, 0.28, 0.42))
        self.assertEqual(rhythm.phase, RhythmPhase.MISSED)
        self.assertTrue(rhythm.retry(4.3))
        self.assertFalse(rhythm.retry(4.4))
        rhythm.advance(7)
        rhythm.advance(15)
        self.assertEqual(rhythm.phase, RhythmPhase.MISSED)
        self.assertFalse(rhythm.retry(15))
        rhythm.advance(25)
        self.assertEqual(rhythm.phase, RhythmPhase.CLOSED)
