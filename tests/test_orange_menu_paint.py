import unittest
from unittest.mock import patch
from PIL import Image, ImageChops, ImageDraw, ImageTk

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action
from lulu_pet.gift_gesture import (
    GIFT_FRAME_COUNT, GIFT_LAST_FRAME, GIFT_TAKE_JOIN, GIFT_TAKE_START, GIFT_TIMEOUT_START, gift_foreground,
)
from lulu_pet.ground_game import GroundPhase


class OrangeMenuPaintTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def assert_first_paint(self, command, expected):
        actions = []
        paint = self.window._show_current_frame

        def capture():
            actions.append(self.window.companion.action)
            paint()

        with patch.object(self.window, "_show_current_frame", side_effect=capture):
            command()
        self.assertEqual(actions, [expected])

    def test_adjust_starts_before_paint(self):
        self.assert_first_paint(self.window._hat_from_menu, Action.HAT)

    def test_balance_starts_before_paint(self):
        self.assert_first_paint(self.window._balance_from_menu, Action.BALANCE)

    def test_gift_invitation_starts_before_paint(self):
        self.assert_first_paint(self.window._start_gift_story, Action.GIFT_INVITE)

    def assert_visible_orange_accepts_click(self, command, clip, index):
        with patch('time.monotonic',return_value=100):
            command()
        with patch('time.monotonic',return_value=100 + (index + .25) / 30):
            self.window._show_current_frame()
            token = self.window.animator.dense_token
            self.assertEqual(token, (clip,index))
            anchors = self.window.animator.clips.hit_targets(token)
            image = ImageTk.getimage(self.window.display_frame)
            pixel = (round(anchors.hat_x * image.width / 192),
                     round(anchors.hat_y * image.height / 208))
            red, green, blue, alpha = image.convert('RGBA').getpixel(pixel)
            self.assertGreater(alpha, 220)
            self.assertGreater(red-green, 30)
            self.assertGreater(green-blue, 30)
            self.window._on_press(self.event(anchors.hat_x, anchors.hat_y))
            self.assertEqual(self.window.companion.action, Action.CAP_GUARD)

    def test_fruit_can_be_tapped_beside_the_ear(self):
        self.assert_visible_orange_accepts_click(self.window._hat_from_menu, 'act-hat', 42)

    def test_fruit_can_be_tapped_in_the_air(self):
        self.assert_visible_orange_accepts_click(self.window._balance_from_menu, 'act-balance', 44)

    def test_adjust_fruit_can_be_tapped_during_the_return_to_the_crown(self):
        self.assert_visible_orange_accepts_click(self.window._hat_from_menu, 'act-hat', 51)

    def start_gift_at(self, seconds, direction=1):
        pointer_x = self.window.root.winfo_x() + (350 if direction > 0 else 0)
        with patch('time.monotonic', return_value=100), patch.object(
            self.root, "winfo_pointerx", return_value=pointer_x
        ):
            self.window._begin_fetch(100, mode='gift')
        now = 100 + seconds
        with patch('time.monotonic', return_value=now):
            self.window._advance_fetch(now, seconds)
            self.window._show_current_frame()
        return self.window.fetch_game

    def test_switching_from_an_offered_gift_clears_its_composited_hit_region(self):
        self.start_gift_at(1.3)
        self.assertIsNotNone(self.window.gift_region)
        self.assertIsNone(self.window.toy_window)
        with patch('time.monotonic',return_value=102):
            self.window._hat_from_menu()
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.gift_region)

    def test_soak_checks_the_visible_gift_and_the_game_result(self):
        from tools.soak_stories import accept_visible_gift

        w = self.window
        game = self.start_gift_at(1.3)
        self.assertIsNone(w.toy_window)
        with patch.object(w, "_gift_at", return_value=False):
            self.assertFalse(accept_visible_gift(w))
        self.assertEqual(game.phase, GroundPhase.WAIT)
        with patch("time.monotonic", return_value=101.31):
            self.assertTrue(accept_visible_gift(w))
        self.assertEqual(game.phase, GroundPhase.BACK)
        self.assertTrue(game.success)
        self.assertFalse(accept_visible_gift(w))

    def test_waiting_orange_hits_only_its_exposed_pixels_then_removes_them(self):
        for direction in (-1, 1):
            with self.subTest(direction=direction):
                game = self.start_gift_at(1.3, direction)
                x, y, width, height = self.window.gift_region
                self.assertEqual(game.phase, GroundPhase.WAIT)
                self.assertFalse(self.window._gift_at(x, y))
                self.assertTrue(self.window._gift_at(x + width // 2, y + height // 2))
                point = self.event((x + width // 2) / self.window.render_scale,
                                   (y + height // 2) / self.window.render_scale)
                with patch('time.monotonic', return_value=101.31):
                    self.assertEqual(self.window._on_double_click(point), "break")
                    self.window._on_release(point)
                self.assertTrue(game.delivered)
                self.assertEqual(game.phase, GroundPhase.BACK)
                self.assertEqual(game.round_index, 1)
                self.assertIsNone(self.window.gift_region)
                self.assertIsNone(self.window.press_zone)
                self.window._cancel_fetch()

    def test_motion_fruit_does_not_claim_click_and_body_press_cancels(self):
        game = self.start_gift_at(17 / 30)
        self.assertEqual(game.phase, GroundPhase.REACH)
        x, y, width, height = self.window.gift_region
        frame = ImageTk.getimage(self.window.display_frame)
        visible = [(px, py) for py in range(y, y + height) for px in range(x, x + width)
                   if frame.getpixel((px, py))[3] and not self.window._opaque_at(px, py)]
        self.assertTrue(visible)
        px, py = visible[len(visible) // 2]
        with patch('time.monotonic', return_value=100.59):
            self.window._on_press(self.event(px / self.window.render_scale, py / self.window.render_scale))
            self.assertIs(self.window.fetch_game, game)
            self.assertFalse(game.delivered)
            self.window._on_press(self.event(126, 144))
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.gift_region)

    def test_cancelling_a_paused_gift_clears_the_photo_without_resuming(self):
        self.start_gift_at(1.3)
        photo = self.window.display_frame
        self.window.paused_var.set(True)
        with patch('time.monotonic', return_value=100):
            self.window._toggle_paused()
            self.window._cancel_fetch()
        self.assertTrue(self.window.state.paused)
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.gift_region)
        self.assertIsNot(self.window.display_frame, photo)

    def test_basic_tk_wait_pose_also_offers_an_orange_without_a_child_window(self):
        with patch.object(self.window, "animator", None):
            game = self.start_gift_at(1.3)
            self.assertEqual(game.phase, GroundPhase.WAIT)
            x, y, width, height = self.window.gift_region
            self.assertIsNone(self.window.toy_window)
            point = self.event((x + width // 2) / self.window.render_scale,
                               (y + height // 2) / self.window.render_scale)
            with patch('time.monotonic', return_value=101.31):
                self.assertEqual(self.window._on_press(point), "break")
            self.assertTrue(game.delivered)
            self.assertIsNone(self.window.gift_region)

    def test_gift_keeps_its_pixels_except_where_the_actor_covers_them(self):
        fruit = self.window.animator.props[0].convert('RGBA')
        actor = Image.new("L", (96, 96), 255)
        self.assertIsNone(gift_foreground(fruit, actor, (10, 10)))
        ImageDraw.Draw(actor).ellipse((8, 3, 38, 41), fill=0)
        origin = (10, 10)
        exposed = gift_foreground(fruit, actor, origin)
        self.assertEqual(exposed.size, fruit.size)
        for y in range(fruit.height):
            for x in range(fruit.width):
                rgba = fruit.getpixel((x, y))
                covered = actor.getpixel((x + origin[0], y + origin[1]))
                self.assertEqual(exposed.getpixel((x, y)), (*rgba[:3], 0 if covered else rgba[3]))

    def test_gift_contact_shade_preserves_the_clickable_alpha(self):
        fruit = Image.new("RGBA", (32, 32), (245, 147, 31, 255))
        actor = Image.new("L", (60, 60))
        ImageDraw.Draw(actor).rectangle((16, 34, 32, 50), fill=255)
        origin = (10, 10)
        clear = gift_foreground(fruit, actor, origin)
        shaded = gift_foreground(fruit, actor, origin, shade_contact=True)
        self.assertEqual(shaded.getchannel("A").tobytes(), clear.getchannel("A").tobytes())
        self.assertEqual(shaded.getpixel((12, 17)), clear.getpixel((12, 17)))
        self.assertLess(shaded.getpixel((12, 23))[1], clear.getpixel((12, 23))[1])

    def test_nod_returns_to_its_first_pose_without_a_facial_cut(self):
        clips = self.window.animator.clips
        frames = [clips.frame('act-nod', i/clips.fps).convert('RGBa') for i in range(27)]
        self.assertEqual(frames[0].tobytes(),frames[-1].tobytes())
        for previous,current in zip(frames, frames[1:]):
            difference = ImageChops.difference(previous.convert('RGBA'),current.convert('RGBA'))
            maximum = difference.getchannel('R')
            for channel in 'GBA':
                maximum = ImageChops.lighter(maximum,difference.getchannel(channel))
            self.assertLess(sum(maximum.histogram()[17:]),1800)

    def test_lifting_the_gift_paw_leaves_no_detached_pixels(self):
        clips = self.window.animator.clips
        for side in ('left','right'):
            for index in (3, 4, 5, 24, GIFT_LAST_FRAME, GIFT_TIMEOUT_START + 10):
                pose = clips.frame(f'ground-gift-{side}',index/clips.fps)
                scaled = pose.resize((377,409),Image.Resampling.LANCZOS)
                silhouette = scaled.getchannel('A').point(lambda alpha: 255 if alpha >= 96 else 0)
                ImageDraw.floodfill(silhouette,(188,175),0)
                self.assertIsNone(silhouette.getbbox(),(side,index))
        # No second silhouette remains below the lifted left paw. The bag
        # can shift over some of the old pixels during a full-body reach.
        flank = (12, 136, 44, 153)
        rest = clips.frame('ground-gift-left', 0).getchannel('A').crop(flank)
        held = clips.frame('ground-gift-left', GIFT_LAST_FRAME / clips.fps).getchannel('A').crop(flank)
        self.assertGreater(sum(rest.histogram()[96:]), 15)
        self.assertEqual(sum(held.histogram()[96:]), 0)

    def test_gift_strokes_end_on_the_registered_neutral_and_use_detail_pages(self):
        clips = self.window.animator.clips
        for side in ('left', 'right'):
            key = f'ground-gift-{side}'
            start = clips.frame(key, 0).convert("RGBa")
            for index in (GIFT_TIMEOUT_START - 1, GIFT_FRAME_COUNT - 1):
                self.assertEqual(clips.frame(key, index / clips.fps).convert("RGBa").tobytes(), start.tobytes())
            self.assertEqual(clips.detail_frame((key, GIFT_LAST_FRAME)).size, (384, 416))

    def test_cancel_gift_keeps_the_visible_pose_and_finishes_only_its_own_branch(self):
        actor = self.window.animator
        for side in ("left", "right"):
            name = f"ground-gift-{side}"
            for start, end in ((14, 0), (45, GIFT_TIMEOUT_START - 1),
                               (GIFT_TAKE_JOIN + 9, GIFT_TIMEOUT_START - 1),
                               (135, GIFT_TIMEOUT_START - 1), (160, GIFT_FRAME_COUNT - 1)):
                with self.subTest(side=side, start=start):
                    actor.exit_segments = []
                    actor.dense_token = name, start
                    actor.finish_ground(100)
                    track = list(actor.exit_segments)
                    self.assertEqual(track[0][1], start)
                    self.assertEqual(track[-1][2], end)
                    if track[-1][2] == GIFT_TIMEOUT_START - 1:
                        self.assertGreaterEqual(track[-1][1], GIFT_TAKE_START)
                    for _, first, last in track:
                        if start > GIFT_TAKE_START:
                            self.assertGreaterEqual(first, start)
                        if GIFT_TAKE_JOIN <= first < GIFT_TAKE_START:
                            self.assertEqual((first - GIFT_TAKE_JOIN) // 3, (last - GIFT_TAKE_JOIN) // 3)
                    self.assertEqual(actor._exit_frame(100).info["lulu_frame"], (name, start))
                    self.assertEqual(actor._exit_frame(actor.exit_finishes_at + 1e-6).info["lulu_frame"], (name, end))
