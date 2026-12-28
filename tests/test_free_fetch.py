import unittest
from math import hypot
from pathlib import Path

from PIL import Image, ImageChops

from lulu_pet.clip_library import ClipLibrary
from lulu_pet.displays import Rect
from lulu_pet.fetch_game import Bounds, FetchGame, FetchPhase, MAX_RECOVERY_SECONDS, MAX_RUN_SPEED
from lulu_pet.minigames import BasketGame, Hoop
from lulu_pet.movement import Motion, Point, ease_toward


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"


class FreeFetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with Image.open(ASSETS / "props" / "frame_001.png") as source:
            cls.orange = source.convert("RGBA")
        with Image.open(ASSETS / "clips" / "pickup.webp") as source:
            # Dense pickup frame 9, the first frame with paws lowered to the ball.
            cls.pickup_mask = source.crop((192, 208, 384, 416)).convert("RGBA").getchannel("A")

    def make_game(self, area, scale=1.0, origin=None, offset=Point(0, 0), variant="plain"):
        if origin is None:
            origin = Point(area.x + area.width // 2, area.y + area.height // 2)
        return FetchGame(origin, Bounds.for_work_area(area, scale), 0.0, offered=True,
                         client_offset=offset, variant=variant, scale=scale, pet_area=area)

    def orange_mask(self, scale, angle=0):
        size = round(48 * scale)
        return (self.orange.rotate(-angle, resample=Image.Resampling.BICUBIC)
                .resize((size, size), Image.Resampling.LANCZOS)
                .getchannel("A").point(lambda alpha: 255 if alpha >= 96 else 0))

    def test_work_area_keeps_scaled_visible_ball_pixels_inside_at_all_four_corners(self):
        area = Rect(-2200, -100, 2200, 1330)
        for scale in (0.6, 1.0, 1.4, 1.5, 2.1):
            game = self.make_game(area, scale)
            game.grab(0.1, game.ball_position)
            masks = [self.orange_mask(scale, angle) for angle in range(0, 360, 20)]
            for x in (area.x - 100, area.right + 100):
                for y in (area.y - 100, area.bottom + 100):
                    with self.subTest(scale=scale, x=x, y=y):
                        game.drag(0.2, Point(x, y))
                        center = game.ball_position
                        self.assertTrue(game.bounds.contains(center, game.radius))
                        for mask in masks:
                            left, top, right, bottom = mask.getbbox()
                            origin_x = center.x - mask.width // 2
                            origin_y = center.y - mask.height // 2
                            self.assertGreaterEqual(origin_x + left, area.x)
                            self.assertGreaterEqual(origin_y + top, area.y)
                            self.assertLessEqual(origin_x + right, area.right)
                            self.assertLessEqual(origin_y + bottom, area.bottom)

    def assert_ball_touches_both_paws(self, game, pet):
        size = (round(192 * game.scale), round(208 * game.scale))
        mask = self.orange_mask(game.scale)
        visible_ball = Image.new("L", size)
        center = game.ball_position
        visible_ball.paste(mask, (center.x - pet.x - game.client_offset.x - mask.width // 2,
                                  center.y - pet.y - game.client_offset.y - mask.height // 2))
        for paw in ((85, 166, 93, 176), (111, 166, 120, 176)):
            paw_mask = Image.new("L", self.pickup_mask.size)
            paw_mask.paste(self.pickup_mask.crop(paw), paw[:2])
            paw_mask = paw_mask.resize(size, Image.Resampling.LANCZOS).point(
                lambda alpha: 255 if alpha >= 96 else 0)
            self.assertIsNotNone(ImageChops.multiply(visible_ball, paw_mask).getbbox())

    def test_actual_long_hold_and_full_screen_corner_recovery(self):
        configurations = (
            (Rect(0, 0, 3840, 2120), 0.6, Point(0, 0)),
            (Rect(-2560, -280, 2560, 1400), 2.1, Point(8, 31)),
        )
        for area, scale, offset in configurations:
            width = round(192 * scale) + 2 * offset.x
            height = round(208 * scale) + offset.x + offset.y
            for x_direction in (-1, 1):
                for y_direction in (-1, 1):
                    with self.subTest(area=area, scale=scale, x=x_direction, y=y_direction):
                        self.assert_corner_recovery(area, scale, offset, width, height, x_direction, y_direction)

    def recovery_tracks(self):
        clips = ClipLibrary(ASSETS / "clips", cache_limit=2, compact=True)
        self.addCleanup(clips.close)
        recovery = {name: clips.specs["recovery-"+name]["ball_centres"] for name in ("pickup", "offer")}
        recovery["contact"] = clips.specs["recovery-pickup"]["contact_frame"]
        return recovery

    def track_recovery(self, game, release, dt):
        motion = Motion(game.origin.x, game.origin.y)
        phases = {}
        for step in range(1, int(MAX_RECOVERY_SECONDS/dt)+2):
            pet = Point(round(motion.x), round(motion.y))
            previous = game.phase
            game.advance(release + step*dt, pet)
            if game.phase in (FetchPhase.READY, FetchPhase.DONE):
                break
            if game.phase != previous:
                phases[game.phase] = game.ball_position
                self.assertLessEqual(game.deadline-release, MAX_RECOVERY_SECONDS)
                if game.phase in (FetchPhase.PICKUP, FetchPhase.CARRY):
                    motion = Motion(pet.x, pet.y)
            if game.phase in (FetchPhase.CHASE, FetchPhase.CARRY):
                motion = game.move_pet(motion, dt)
                self.assertLessEqual(hypot(motion.vx, motion.vy), MAX_RUN_SPEED + 1e-9)
        self.assertIn(FetchPhase.DELIVER, phases)
        return phases

    def test_a_diagonal_throw_uses_the_actual_pickup_for_the_return_budget(self):
        recovery = self.recovery_tracks()
        for area, scale, origin, drag, release, hit in (
            (Rect(0, 0, 1080, 1880), .6, Point(216, 1160), Point(147, 872), Point(186, 842), False),
            (Rect(0, 0, 3840, 2120), 1, Point(845, 844), Point(599, 920), Point(679, 860), True),
        ):
            for dt in (.033, 1/30, 1/60):
                with self.subTest(area=area, dt=dt):
                    basket = BasketGame(Hoop.on_display(area, origin, scale))
                    game = FetchGame(origin, Bounds.for_work_area(area, scale), 0, offered=True, scale=scale,
                                     pet_area=area, basket=basket, recovery=recovery)
                    game.grab(1.5, game.ball_position)
                    game.drag(1.9, drag)
                    game.release(2, release)
                    phases = self.track_recovery(game, 2, dt)
                    self.assertGreater(abs(phases[FetchPhase.CHASE].x-phases[FetchPhase.PICKUP].x), 250)
                    self.assertEqual(game.phase, FetchPhase.READY)
                    self.assertEqual(basket.results, (hit,))

    def test_a_chase_started_in_midair_still_recovers_the_orange_on_a_tall_screen(self):
        recovery = self.recovery_tracks()
        for width, height, scale, mode in (
            (1080, 1880, .6, "keyboard"), (3840, 2120, .6, "throw"),
            (1440, 2520, .8, "fetch"), (2160, 3800, 1.2, "keyboard"),
        ):
            with self.subTest(size=(width, height), mode=mode):
                area = Rect(-width, -260, width, height)
                origin = Point(area.x+70, area.y)
                hoop = Hoop.on_display(area, origin, scale)
                basket = None if mode == "fetch" else BasketGame(hoop)
                game = FetchGame(origin, Bounds.for_work_area(area, scale), 0, offered=True, scale=scale,
                                 pet_area=area, basket=basket, recovery=recovery)
                if mode == "keyboard":
                    for n in range(30):
                        if game.over_basket:
                            break
                        game.aim_basket(.05*n, 1, 0)
                    self.assertTrue(game.over_basket)
                    self.assertTrue(game.drop_basket(2))
                else:
                    game.grab(1, game.ball_position)
                    target = game.ball_position
                    if basket:
                        game.drag(1.9, Point(hoop.x, hoop.y+10))
                        target = Point(hoop.x, hoop.y-40)
                    game.release(2, target)
                phases = self.track_recovery(game, 2, 1/30)
                self.assertLess(phases[FetchPhase.CHASE].y, area.bottom-50)
                if basket:
                    self.assertEqual(basket.results, (True,))
                    self.assertEqual(game.phase, FetchPhase.READY)
                else:
                    self.assertTrue(game.success)

    def assert_corner_recovery(self, area, scale, offset, width, height, x_direction, y_direction):
        origin = Point(area.right - width if x_direction < 0 else area.x,
                       area.bottom - height if y_direction < 0 else area.y)
        release_at = 37.08
        point = Point(area.x - 100 if x_direction < 0 else area.right + 100,
                      area.y - 100 if y_direction < 0 else area.bottom + 100)
        game = self.make_game(area, scale, origin, offset)
        game.grab(0.1, game.ball_position)
        game.advance(37, origin)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        game.drag(37.03, Point(point.x - x_direction * 200, point.y - y_direction * 200))
        game.release(release_at, point)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertGreater(game.body.velocity.x * x_direction, 0)
        self.assertGreater(game.body.velocity.y * y_direction, 0)

        pet = origin
        motion = Motion(pet.x, pet.y)
        checked_paws = False
        phases = set()
        for tick in range(1, 16 * 30):
            now = release_at + tick / 30
            game.advance(now, pet)
            phases.add(game.phase)
            if game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
                motion = game.move_pet(motion, 1 / 30)
                self.assertLessEqual(hypot(motion.vx, motion.vy), MAX_RUN_SPEED + 1e-9)
                pet = Point(round(motion.x), round(motion.y))
                game.last_pet = pet
            ball = game.ball_position
            self.assertTrue(game.bounds.contains(ball, game.radius))
            self.assertTrue(area.contains(pet))
            self.assertLessEqual(pet.x + width, area.right)
            self.assertLessEqual(pet.y + height, area.bottom)
            pickup_frame = int((now - game.phase_at) * 30 + 1e-6)
            if game.phase == FetchPhase.PICKUP and pickup_frame == 9:
                self.assert_ball_touches_both_paws(game, pet)
                checked_paws = True
            if game.delivered:
                break
        self.assertTrue(game.delivered, phases)
        self.assertTrue(checked_paws)
        self.assertIn(FetchPhase.EDGE_ROLL, phases)
        self.assertLessEqual(game.last_at - release_at, 15)
        self.assertLessEqual(hypot(pet.x - origin.x, pet.y - origin.y), 4)
        game.accept(game.last_at + 0.1)
        self.assertTrue(game.success)

    def test_wait_and_drag_deadlines_are_independent_and_held_round_can_be_cancelled(self):
        area = Rect(0, 0, 1920, 1040)
        game = self.make_game(area)
        game.advance(24.1, game.origin)
        self.assertFalse(game.active)

        game = self.make_game(area)
        game.grab(23.9, game.ball_position)
        game.advance(54.9, game.origin)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        game.cancel()
        game.release(55, game.ball_position)
        self.assertFalse(game.active)
        self.assertFalse(game.success)
        self.assertEqual(game.round_index, 0)

        game = self.make_game(area)
        game.grab(0.1, game.ball_position)
        expiry = game.hold_deadline
        game.shift_clock(30.0)
        self.assertEqual(game.hold_deadline, expiry + 30.0)
        game.advance(expiry + 29.9, game.origin)
        self.assertEqual(game.phase, FetchPhase.DRAGGING)
        game.advance(expiry + 30.1, game.origin)
        self.assertFalse(game.active)

    def test_local_arc_and_walking_pace_match_the_previous_fetch(self):
        area = Rect(0, 0, 1920, 1040)
        for origin in (Point(220, 480), Point(1500, 480)):
            with self.subTest(origin=origin):
                old = FetchGame(origin, Bounds.on_display(origin, area, 1), 0, offered=True)
                game = self.make_game(area, origin=origin)
                for round_game in (old, game):
                    round_game.grab(0.1, round_game.ball_position)
                    round_game.release(0.2, round_game.ball_position)
                self.assertEqual(game.body.velocity, old.body.velocity)
                self.assertEqual(game.travel_speed, game.walk_speed)
                motion = Motion(origin.x, origin.y)
                self.assertEqual(game.move_pet(motion, 1 / 30), ease_toward(motion, game.target, 1 / 30))
