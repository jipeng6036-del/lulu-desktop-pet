import unittest
from pathlib import Path
from random import Random
from threading import Event
from unittest.mock import patch
from lulu_pet import desktop_image
from lulu_pet.clip_library import ClipLibrary

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from lulu_pet.animation import transform_pose
from lulu_pet.desktop_image import DetailLookahead, color_key_image, contact_shadow, prepare_actor_frame, resize_sprite


def full_frame_key(source):
    """Uncropped matte removal, including the real canvas boundary."""
    r, g, b, a = source.split()
    mask = a.point(lambda v: 255 if v >= 96 else 0)
    core = mask.filter(ImageFilter.BoxBlur(2)).point(lambda v: 255 if v == 255 else 0)
    low = ImageChops.darker(r, ImageChops.darker(g, b))
    high = ImageChops.lighter(r, ImageChops.lighter(g, b))
    pale = low.point(lambda v: 255 if v >= 159 else 0)
    neutral = ImageChops.subtract(high, low).point(lambda v: 255 if v < 86 else 0)
    rim = ImageChops.multiply(ImageChops.multiply(pale, neutral), ImageChops.subtract(mask, core))
    interior = source.copy()
    interior.putalpha(core)
    bleed = interior.convert("RGBa").filter(ImageFilter.BoxBlur(3)).convert("RGBA")
    valid = bleed.getchannel("A").point(lambda v: 255 if v >= 20 else 0)
    delta = ImageChops.subtract(b, bleed.getchannel("B")).point(lambda v: max(0, min(255, (v-10)*12)))
    result = Image.composite(bleed, source, ImageChops.multiply(rim, ImageChops.multiply(valid, delta)))
    result.putalpha(mask)
    return result


class DesktopImageTests(unittest.TestCase):
    def test_pose_transform_matches_full_bicubic_pixels_without_moving_the_origin(self):
        rng = Random(915)
        for left, top in ((0, 0), (39, 6), (7, 70), (47, 70)):
            source = Image.new("RGBA", (84, 99), (213, 120, 33, 0))
            source.info["origin"] = (left, top)
            source.paste(Image.frombytes("RGBA", (37, 29), rng.randbytes(37 * 29 * 4)), (left, top))
            original = source.tobytes()
            for matrix in ((1., 0., 0., 0., 1., 0.), (.8, 0., -.7, 0., 1.6, .1),
                           (1.1, 0., .05, 0., 1., .25), (1., .015, -.2, -.015, 1., 1.1),
                           (1.002004008016032, 0., -.3847695390781496, 0., 1.0032102728731942, -1.2006420545746437)):
                with self.subTest(offset=(left, top), matrix=matrix):
                    expected = source.convert("RGBa").transform(
                        source.size, Image.Transform.AFFINE, matrix, resample=Image.Resampling.BICUBIC).convert("RGBA")
                    frame = transform_pose(source, source.size, matrix)
                    self.assertEqual(frame.tobytes(), expected.tobytes())
                    self.assertEqual(frame.info, expected.info)
                    self.assertEqual(source.tobytes(), original)

    def test_small_patch_and_scattered_rim_preserve_partial_color_blends(self):
        for scattered in (False, True):
            with self.subTest(scattered=scattered):
                frame = Image.new("RGBA", (377, 409))
                draw = ImageDraw.Draw(frame)
                edge = (159, 180, 200, 96)
                if scattered:
                    draw.ellipse((30, 15, 350, 397), fill=(90, 120, 180, 255), outline=edge, width=2)
                else:
                    draw.rectangle((5, 15, 350, 397), fill=(90, 120, 180, 255))
                    draw.line((120, 15, 125, 15), fill=edge)
                weights = []
                original = desktop_image._matte_colors

                def track(image, mask):
                    bleed, weight = original(image, mask)
                    weights.append(weight)
                    return bleed, weight

                with patch.object(desktop_image, "_matte_colors", track):
                    result = color_key_image(frame)
                self.assertEqual(result.tobytes(), full_frame_key(frame).tobytes())
                self.assertEqual(len(weights), 1)
                self.assertTrue(any(weights[0].histogram()[1:255]))
                if scattered:
                    self.assertGreater(weights[0].height, frame.height)
                else:
                    self.assertLess(weights[0].width, 20)

    def test_dense_tiles_do_not_trigger_a_longer_strip_for_a_marginal_saving(self):
        frame = Image.new("RGBA", (377, 409))
        draw = ImageDraw.Draw(frame)
        for top in range(8, 404, 80):
            draw.rectangle((10, top, 366, top+66), fill=(90, 120, 180, 255), outline=(159, 180, 200, 96), width=2)
        with patch.object(desktop_image, "_matte_colors", wraps=desktop_image._matte_colors) as colors:
            result = color_key_image(frame)
        self.assertEqual(result.tobytes(), full_frame_key(frame).tobytes())
        self.assertLessEqual(colors.call_args.args[0].height, frame.height)

    def test_sparse_and_scattered_edges_match_complete_frame_in_all_channels(self):
        random = Random(316)
        samples = []
        for size in ((1, 1), (7, 11), (192, 208), (240, 260), (377, 409), (538, 582)):
            width, height = size
            samples.append(Image.frombytes("RGBA", size, random.randbytes(width*height*4)))
            if width < 100:
                continue
            for extra in (0, 22):
                frame = Image.new("RGBA", size, (227, 192, 164, 4))
                draw = ImageDraw.Draw(frame)
                draw.ellipse((extra, extra, width-1-extra, height-1-extra),
                             fill=(177, 110, 40, 255), outline=(228, 208, 203, 100), width=2)
                # Cross multiple interior boundaries and put pale pixels on
                # both sides of tiny gaps, with a transparent background.
                for x in range(extra, width-extra, 19):
                    draw.line((x, height//2-1, x, height//2+1), fill=(159, 210, 220, 96))
                draw.line((extra, height//2, width-extra, height//2), fill=(122, 180, 210, 95))
                samples.append(frame)
        for index, source in enumerate(samples):
            with self.subTest(index=index, size=source.size):
                before = source.tobytes()
                self.assertEqual(color_key_image(source).tobytes(), full_frame_key(source).tobytes())
                self.assertEqual(source.tobytes(), before)

    def test_sparse_resize_preserves_lanczos_rgba_at_both_axes_and_borders(self):
        source = Image.new("RGBA", (192, 208), (11, 244, 76, 0))
        patch = Image.new("RGBA", (68, 117))
        patch.putdata([((i * 113) % 256, (i * 173) % 256, (i * 197) % 256, (i * 79) % 256)
                       for i in range(patch.width * patch.height)])
        source.paste(patch, (124, 91))
        for size in ((117, 103), (377, 409), (384, 208), (192, 409), (235, 475)):
            with self.subTest(size=size):
                expected = source.resize(size, Image.Resampling.LANCZOS)
                self.assertEqual(resize_sprite(source, size).tobytes(), expected.tobytes())

    def test_lookahead_crosses_meal_clips_with_matching_mask_and_pixels(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open", "feed-eat", "feed-close"))
        self.addCleanup(ahead.close)
        token, size = ("feed-eat", 0), (377, 409)
        ahead.request_after(("feed-open", clips.count("feed-open") - 1), size)
        self.assertEqual(len(ahead._pending), ahead.LIMIT)
        ahead._pending[(token, size)].result(timeout=5)
        mask, prepared = ahead.take(token, size)
        ref = color_key_image(clips.detail_frame(token).resize(size, Image.Resampling.LANCZOS))
        self.assertEqual(mask.tobytes(), ref.getchannel("A").tobytes())
        self.assertEqual(prepared.tobytes(), contact_shadow(ref).tobytes())
        ahead.close()
        self.assertFalse(ahead._clips._page_archives)
        self.assertTrue(all(not thread.is_alive() for thread in ahead._executor._threads))

    def test_lookahead_preserves_translucent_edges_for_native_overlays(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open",), color_key=False)
        self.addCleanup(ahead.close)
        token, size = ("feed-open", 1), (288, 312)
        ahead.request_after(("feed-open", 0), size)
        ahead._pending[token, size].result(timeout=5)
        mask, frame = ahead.take(token, size)

        source = resize_sprite(clips.detail_frame(token), size)
        self.assertEqual(frame.getchannel("A").tobytes(), contact_shadow(source).getchannel("A").tobytes())
        self.assertEqual(mask.tobytes(), color_key_image(source).getchannel("A").tobytes())

    def test_native_click_frame_corrects_dark_matte_without_changing_coverage(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        source = clips.frame("act-body_tap", 11 / clips.fps)
        _, frame = prepare_actor_frame(source, color_key=False, contact=0)
        edge = (161, 129)

        self.assertLess(source.getpixel(edge)[0], 110)
        self.assertGreater(frame.getpixel(edge)[0], 180)
        self.assertEqual(frame.getchannel("A").tobytes(), source.getchannel("A").tobytes())
        self.assertEqual(frame.crop((75, 60, 117, 104)).tobytes(),
                         source.crop((75, 60, 117, 104)).tobytes())

    def test_a_late_lookahead_is_discarded_and_window_close_joins_worker(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open",))
        started = Event()
        finish = Event()

        def block(*args):
            started.set()
            finish.wait(3)

        ahead._prepare = block
        size = (377, 409)
        try:
            ahead.request_after(("feed-open", 0), size)
            self.assertTrue(started.wait(2))
            self.assertIsNone(ahead.take(("feed-open", 1), size))
            ahead.clear()
            self.assertFalse(ahead._pending)
        finally:
            finish.set()
            ahead.close()
        self.assertTrue(all(not thread.is_alive() for thread in ahead._executor._threads))

    def test_cup_uses_its_own_sequence_and_matches_foreground_detail(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open", "feed-eat", "feed-close"))
        self.addCleanup(ahead.close)
        size = (377, 409)
        for name in ("rest-cup-enter", "rest-cup-close"):
            token = (name, clips.count(name) - 1)
            ahead.request_after((name, token[1] - 1), size, (name,))
            self.assertEqual(set(ahead._pending), {(token, size)})
            ahead._pending[(token, size)].result(timeout=5)
            mask, frame = ahead.take(token, size)
            ref = color_key_image(resize_sprite(clips.detail_frame(token), size))
            self.assertEqual(mask.tobytes(), ref.getchannel("A").tobytes())
            self.assertEqual(frame.tobytes(), contact_shadow(ref).tobytes())

    def test_color_key_output_has_no_partly_blended_edge_and_keeps_source_intact(self):
        source = Image.new("RGBA", (256, 1))
        source.putdata([(239, 168, 42, alpha) for alpha in range(256)])
        before = source.tobytes()
        output = color_key_image(source)
        self.assertEqual(set(output.getchannel("A").tobytes()), {0, 255})
        self.assertEqual(output.getpixel((95, 0)), (239, 168, 42, 0))
        self.assertEqual(output.getpixel((96, 0)), (239, 168, 42, 255))
        self.assertEqual(source.tobytes(), before)

    def test_removes_exterior_matte_without_erasing_white_art_or_silhouette(self):
        sprite = Image.new("RGBA", (24, 24))
        draw = ImageDraw.Draw(sprite)
        draw.rectangle((2, 2, 21, 21), fill=(223, 217, 199, 170))
        draw.rectangle((3, 3, 20, 20), fill=(128, 83, 41, 255))
        draw.rectangle((9, 9, 13, 13), fill=(255, 251, 246, 255))
        result = color_key_image(sprite)
        self.assertLess(result.getpixel((2, 10))[2], 90)
        self.assertEqual(result.getpixel((11, 11)), sprite.getpixel((11, 11)))
        self.assertEqual(result.getchannel("A").tobytes(),
                         sprite.getchannel("A").point(lambda v: 255 if v >= 96 else 0).tobytes())

    def test_high_dpi_pickup_reads_native_detail_for_the_same_authored_frame(self):
        library = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        frame = library.frame("recovery-pickup", 13 / 30)
        detail = library.detail_frame(frame.info["lulu_frame"])
        self.assertEqual(detail.size, (384, 416))
        self.assertEqual(detail.getchannel("A").tobytes(),
                         frame.convert("RGBa").resize(detail.size, Image.Resampling.LANCZOS).getchannel("a").tobytes())
        self.assertIsNone(library.detail_frame(("recovery-pickup", -1)))
        self.assertIsNone(library.detail_frame(("unavailable", 0)))

    def test_contact_shadow_is_optional_and_leaves_source_unchanged(self):
        source = Image.new("RGBA", (192, 208), (0, 0, 0, 0))
        before = source.tobytes()
        output = contact_shadow(source)
        self.assertEqual(output.getpixel((96, 187))[3], 255)
        self.assertEqual(output.getpixel((0, 0))[3], 0)
        self.assertEqual(source.tobytes(), before)
        lifted = contact_shadow(source, lifted=True)
        self.assertEqual(lifted.tobytes(), before)
