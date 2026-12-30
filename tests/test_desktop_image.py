import shutil
import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from weakref import ref
from zipfile import ZipFile
from lulu_pet import desktop_image
from lulu_pet.clip_library import ClipLibrary
from lulu_pet.expression_art import expression_detail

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
    def test_single_body_keeps_diagonal_tips_and_rejoined_limbs(self):
        source = Image.new("RGBA", (192, 208))
        draw = ImageDraw.Draw(source)
        for box in ((80, 90, 110, 140), (76, 86, 79, 89), (90, 86, 90, 89),
                    (115, 109, 116, 113), (0, 54, 0, 54), (191, 53, 191, 53)):
            draw.rectangle(box, fill=(251, 156, 29, 255))
        draw.point((75, 85), fill=(222, 115, 24, 96))
        # The two tips join at the bottom. Their combined area matters.
        draw.line((130, 68, 130, 71, 134, 71, 134, 68), fill=(255, 155, 10, 255))
        draw.line((60, 68, 60, 70, 64, 70, 64, 68), fill=(255, 155, 10, 255))
        original = source.tobytes()
        default, _ = prepare_actor_frame(source, color_key=True, contact=0)
        mask, visible = prepare_actor_frame(source, color_key=True, contact=0, single_body=True)
        expected = default.copy()
        for box in ((0, 54, 1, 55), (191, 53, 192, 54), (60, 68, 65, 71)):
            expected.paste(0, box)
        self.assertNotEqual(default.tobytes(), expected.tobytes())
        self.assertTrue(mask.tobytes() == expected.tobytes())
        self.assertTrue(mask.tobytes() == visible.getchannel("A").tobytes())
        self.assertTrue(original == source.tobytes())

    def test_expression_specks_do_not_create_click_targets_after_resizing(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        for name, index, scale, point in (
                ("crying", 9, 1, (48, 149)), ("crying", 10, 1.25, (51, 147)),
                ("happy", 45, 1.965, (301, 207)), ("angry", 43, 1.25, (42, 138)),
                ("failed", 3, 2, (275, 310)), ("talking", 35, .8, (111, 80)),
                ("thinking", 6, 1.965, (123, 101)), ("talking", 36, 1, (139, 101))):
            with self.subTest(name=name, scale=scale):
                clip = "expression-" + name
                pose = clips.detail_frame((clip, index)) if scale > 1 else clips.frame(clip, index/clips.fps)
                scaled = resize_sprite(pose, (round(scale*192), round(scale*208)))
                original, _ = prepare_actor_frame(scaled, color_key=True, contact=0)
                mask, visible = prepare_actor_frame(scaled, color_key=True, contact=0, single_body=True)
                self.assertEqual(original.getpixel(point), 255)
                self.assertEqual(mask.getpixel(point), 0)
                self.assertEqual(mask.getpixel((round(scale*96), round(scale*90))), 255)
                self.assertTrue(mask.tobytes() == visible.getchannel("A").tobytes())
                self.assertIsNone(ImageChops.subtract(mask, original).getbbox())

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

    def test_expression_lookahead_wraps_and_skips_cached_photos_without_decoding_another_atlas(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open",))
        self.addCleanup(ahead.close)
        size = 377, 409
        for name in ("expression-crying", "expression-failed", "expression-angry"):
            last = (name, clips.count(name)-1)
            cached = {(name, 1), (name, 3)}
            ahead.request_expression(last, size, cached)
            self.assertFalse(ahead._pending, "do not force a cold atlas onto the UI thread")
            pose = clips.frame(name, 0)
            original = pose.tobytes()
            ahead.request_expression(last, size, cached)
            self.assertEqual(set(ahead._pending), {((name, i), size) for i in (0, 2, 4, 5)})
            token = (name, 0)
            ahead._pending[token, size].result(timeout=5)
            mask, view = ahead.take(token, size)
            clean = expression_detail(pose, clips.detail_frame(token))
            expected, pixels = prepare_actor_frame(resize_sprite(clean, size), color_key=True, single_body=True)
            self.assertTrue(mask.tobytes() == expected.tobytes())
            self.assertTrue(view.tobytes() == pixels.tobytes())
            self.assertTrue(pose.tobytes() == original)
            self.assertFalse(ahead._clips.cache)
            ahead.clear()

    def test_expression_lookahead_owns_a_copy_and_cannot_return_a_page_for_a_different_scale(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open",))
        self.addCleanup(ahead.close)
        size = 240, 260
        name = "expression-crying"
        pose = clips.frame(name, 9/clips.fps)
        token = (name, 9)
        ready = Event()
        gate = Event()
        original = pose.copy()

        def delayed(base, high):
            ready.set()
            gate.wait(5)
            return expression_detail(base, high)

        with patch.object(desktop_image, "expression_detail", delayed):
            ahead.request_expression((name, 8), size, {(name, i) for i in range(10, 15)})
            try:
                self.assertTrue(ready.wait(5))
                pose.paste((0, 0, 0, 0), (0, 0, 192, 208))
            finally:
                gate.set()
            ahead._pending[token, size].result(timeout=5)
        self.assertIsNone(ahead.take(token, (377, 409)))
        mask, image = ahead.take(token, size)
        ref = expression_detail(original, clips.detail_frame(token))
        expected, pixels = prepare_actor_frame(resize_sprite(ref, size), color_key=True, single_body=True)
        self.assertTrue(mask.tobytes() == expected.tobytes())
        self.assertTrue(image.tobytes() == pixels.tobytes())

    def test_only_the_uncached_part_of_a_long_loop_reuses_lossless_frames(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        size = 377, 409
        for name in ("expression-angry", "expression-thinking", "expression-waiting"):
            clips.frame(name, 0)
            for keyed in (False, True):
                with self.subTest(clip=name, color_key=keyed):
                    ahead = DetailLookahead(clips, ("feed-open",), color_key=keyed)
                    self.addCleanup(ahead.close)
                    token = name, 9
                    cached = {(name, i) for i in (10, 12, 13, 14)}
                    ahead.request_expression((name, 8), size, cached, keep=28)
                    for job in ahead._pending.values():
                        job.result(timeout=5)
                    first = ahead.take(token, size)
                    self.assertEqual(set(ahead._loop.packed), {9})
                    self.assertLessEqual(ahead._loop.used, ahead._loop.LIMIT)
                    self.assertFalse(ahead._clips.pages)
                    cached.add((name, 11))
                    with patch.object(ahead._clips, "detail_page", side_effect=AssertionError("decoded twice")):
                        ahead.request_expression((name, 8), size, cached, keep=28)
                        ahead._pending[token, size].result(timeout=5)
                        second = ahead.take(token, size)
                    for old, new in zip(first, second):
                        self.assertIsNot(old, new)
                        self.assertEqual((old.mode, old.size), (new.mode, new.size))
                        self.assertTrue(old.tobytes() == new.tobytes())
                    ahead.request_after(("feed-open", 0), size)
                    self.assertIsNone(ahead._loop)
                    ahead.close()

    def test_short_results_and_oversize_frames_do_not_pay_for_loop_compression(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        ahead = DetailLookahead(clips, ("feed-open",))
        self.addCleanup(ahead.close)
        for name, size in (("expression-failed", (240, 260)), ("expression-crying", (377, 409)),
                           ("expression-angry", (480, 520))):
            clips.frame(name, 0)
            token = name, 9
            ahead.request_expression((name, 8), size, {(name, i) for i in range(10, 15)}, keep=28)
            self.assertIsNotNone(ahead._pending[token, size].result(timeout=5))
            self.assertFalse(ahead._loop.packed)
            ahead.clear()
            self.assertIsNone(ahead._loop)

    def test_resize_storm_while_decoding_drops_superseded_copies_before_the_worker_returns(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        name = "expression-angry"
        clips.frame(name, 0)
        ahead = DetailLookahead(clips, ("feed-open",))
        self.addCleanup(ahead.close)
        entered, release = Event(), Event()
        copies = []
        copy = clips.copy_loaded_frame

        def track(token):
            image = copy(token)
            copies.append(ref(image))
            return image

        def stall(token, size, *_):
            entered.set()
            release.wait(10)
            return token, size

        clips.copy_loaded_frame = track
        ahead._prepare = stall
        try:
            for step in range(24):
                size = (240, 260) if step % 2 == 0 else (377, 409)
                ahead.request_expression((name, 8), size, set(), keep=28)
                if not step:
                    self.assertTrue(entered.wait(5))
            self.assertLessEqual(sum(r() is not None for r in copies), ahead.LIMIT+1)
            self.assertEqual(len(ahead._pending), ahead.LIMIT)
        finally:
            release.set()
        key = (name, 9), size
        self.assertEqual(ahead._pending[key].result(timeout=5), key)
        self.assertEqual(ahead.take(*key), key)
        ahead.close()
        self.assertFalse(any(r() is not None for r in copies))

    def test_broken_page_invalidates_earlier_packed_and_pending_frames_in_that_loop(self):
        source = Path(__file__).resolve().parents[1] / "assets/lulu/clips"
        root = Path(self.enterContext(TemporaryDirectory()))
        shutil.copyfile(source/"manifest.json", root/"manifest.json")
        clips = ClipLibrary(root)
        self.addCleanup(clips.close)
        name, size = "expression-angry", (240, 260)
        spec = clips.specs[name]
        shutil.copyfile(source/spec["file"], root/spec["file"])
        pages = spec["detail_pages"]
        with ZipFile(source/pages) as original, ZipFile(root/pages, "x") as damaged:
            damaged.writestr("9.webp", original.read("9.webp"))
            damaged.writestr("10.webp", b"broken page")
        clips.frame(name, 0)
        ahead = DetailLookahead(clips, ("feed-open",))
        self.addCleanup(ahead.close)
        ahead.request_expression((name, 8), size, {(name, i) for i in range(11, 15)}, keep=28)
        self.assertIsNotNone(ahead._pending[(name, 9), size].result(timeout=5))
        self.assertIsNone(ahead._pending[(name, 10), size].result(timeout=5))
        self.assertIsNone(clips.detail_frame((name, 10)))
        self.assertIsNone(ahead.take((name, 9), size))
        ahead.request_expression((name, 8), size, {(name, i) for i in range(10, 15)}, keep=28)
        self.assertIsNone(clips.detail_frame((name, 9)))
        self.assertIsNone(ahead.take((name, 9), size))
        self.assertFalse(ahead._loop.packed)
        self.assertEqual(ahead._loop.used, 0)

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

    def test_broken_lookahead_yields_to_the_frame_renderer_and_stops_retrying(self):
        clips = ClipLibrary(Path(__file__).resolve().parents[1] / "assets/lulu/clips")
        self.addCleanup(clips.close)
        size = 377, 409
        for source in ("submit", "worker"):
            with self.subTest(source=source):
                ahead = DetailLookahead(clips, ("rest-stretch",))
                self.addCleanup(ahead.close)
                obj, method = (ahead._executor, "submit") if source == "submit" else (ahead, "_prepare")
                with patch.object(obj, method, side_effect=RuntimeError("worker unavailable")):
                    with self.assertLogs("lulu_pet.desktop_image", level="WARNING"):
                        ahead.request_after(("rest-stretch", 0), size)
                        if source == "worker":
                            future = ahead._pending[("rest-stretch", 1), size]
                            self.assertIsInstance(future.exception(timeout=5), RuntimeError)
                        self.assertIsNone(ahead.take(("rest-stretch", 1), size))
                ahead.request_after(("rest-stretch", 1), size)
                self.assertFalse(ahead._pending)
                self.assertIsNotNone(clips.detail_frame(("rest-stretch", 1)))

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
