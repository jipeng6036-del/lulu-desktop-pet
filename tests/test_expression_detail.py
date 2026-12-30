"""Keep the current expression's face while removing the old idle outlines."""

from pathlib import Path
import unittest

from PIL import Image, ImageChops, ImageFilter, ImageStat

from lulu_pet.clip_library import ClipLibrary
from lulu_pet.desktop_image import ALPHA_TABLE
from lulu_pet.expression_art import expression_detail, folded_paws


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu/clips"


class ExpressionDetailTests(unittest.TestCase):
    def setUp(self):
        self.clips = ClipLibrary(ASSETS)
        self.addCleanup(self.clips.close)

    def pair(self, name, index):
        token = "expression-"+name, index
        base = self.clips.frame(token[0], index/self.clips.fps)
        self.assertEqual(base.info["lulu_frame"], token)
        return base, self.clips.detail_frame(token)

    def test_waiting_loop_closes_on_the_entry_pose_and_keeps_the_pouch_still(self):
        clips = self.clips
        entry = "notice-waiting", clips.count("notice-waiting")-1
        pose = clips.frame(entry[0], entry[1]/clips.fps)
        anchor = folded_paws(pose, clips.detail_frame(entry))
        clip = "expression-waiting"
        body = (0, 204, 384, 416)
        fixed = anchor.crop(body).tobytes()
        upper = set()
        self.assertEqual(clips.count(clip), 72)
        with Image.open(ASSETS/clips.specs[clip]["detail_file"]) as atlas:
            for i in range(clips.count(clip)):
                page = clips.detail_page(clip, i)
                self.assertIsNotNone(page, i)
                x, y = (i % clips.columns)*384, (i // clips.columns)*416
                fallback = atlas.crop((x, y, x+384, y+416))
                self.assertTrue(page.tobytes() == fallback.tobytes(), i)
                if i in (0, 71):
                    self.assertTrue(page.tobytes() == anchor.tobytes(), i)
                self.assertTrue(page.crop(body).tobytes() == fixed, i)
                upper.add(page.crop((128, 64, 246, 145)).tobytes())
                mask = page.getchannel("A").point(ALPHA_TABLE)
                # The second largest of nine neighbours is zero only on
                # isolated pixels, including ones right at the hit cutoff.
                neighbours = mask.filter(ImageFilter.RankFilter(3, 7))
                self.assertIsNone(ImageChops.subtract(mask, neighbours).getbbox(), i)
        self.assertGreaterEqual(len(upper), 60)

    def test_cheek_rest_replaces_only_the_old_cuff_mouth_and_shut_eye_outlines(self):
        for index in range(18):
            with self.subTest(index=index):
                token = "idle-cheek", index
                base = self.clips.frame(token[0], index/self.clips.fps)
                detail = self.clips.detail_frame(token)
                before = detail.tobytes()
                fixed = expression_detail(base, detail)
                if index == 0:
                    self.assertIs(fixed, detail)
                    continue
                self.assertTrue(before == detail.tobytes())
                self.assertTrue(fixed.getchannel("A").tobytes() == detail.getchannel("A").tobytes())
                for box in ((0, 0, 384, 68), (0, 334, 384, 416), (0, 225, 159, 258)):
                    self.assertTrue(fixed.crop(box).tobytes() == detail.crop(box).tobytes())
                if index < 16:
                    self.assertTrue(fixed.crop((0, 80, 384, 138)).tobytes()
                                    == detail.crop((0, 80, 384, 138)).tobytes())
                reference = base.resize(detail.size, Image.Resampling.LANCZOS)
                boxes = [(244, 267, 268, 304)]
                if index >= 11:
                    boxes.append((167, 181, 194, 207))
                if index >= 16:
                    boxes.extend(((117, 119, 139, 138), (193, 104, 222, 125)))
                for area in boxes:
                    delta = ImageChops.difference(fixed, reference).crop(area)
                    self.assertLess(max(ch[1] for ch in delta.getextrema()[:3]), 10, area)

    def test_failed_pose_loses_the_extra_eye_rims_and_old_mouth(self):
        base, high = self.pair("failed", 9)
        original = high.tobytes()
        image = expression_detail(base, high)
        reference = base.resize(high.size, Image.Resampling.LANCZOS)
        for area in ((149, 103, 171, 125), (213, 103, 239, 124), (182, 181, 201, 204)):
            def difference(frame):
                delta = ImageChops.difference(reference.crop(area), frame.crop(area))
                return max(channel[1] for channel in delta.getextrema()[:3])
            self.assertGreater(difference(high), 40)
            self.assertLess(difference(image), 12)
        self.assertTrue(high.tobytes() == original)
        self.assertTrue(self.clips.detail_frame(("expression-failed", 9)).tobytes() == original)

    def test_brow_and_muzzle_follow_the_current_expression_across_the_old_patch_edge(self):
        def fur_error(image, reference, box):
            r, g, b, _ = reference.crop(box).split()
            fur = ImageChops.darker(r.point(lambda v: 255 if v > 207 else 0),
                                   g.point(lambda v: 255 if v > 84 else 0))
            fur = ImageChops.darker(fur, b.point(lambda v: 255 if v < 120 else 0))
            red, green, blue, _ = ImageChops.difference(image.crop(box), reference.crop(box)).split()
            peak = ImageChops.lighter(red, ImageChops.lighter(green, blue))
            return ImageStat.Stat(peak, mask=fur).mean[0]

        for name in ("crying", "failed", "angry"):
            for i in (0, 9, 16, 35, 54, 71):
                with self.subTest(name=name, index=i):
                    base, high = self.pair(name, i)
                    reference = base.resize(high.size, Image.Resampling.LANCZOS)
                    fixed = expression_detail(base, high)
                    for box in ((138, 174, 237, 245), (148, 87, 231, 134)):
                        self.assertLess(fur_error(fixed, reference, box), 4, box)

    def test_real_eyes_tears_and_the_outer_silhouette_stay_intact(self):
        for name in ("failed", "angry", "crying", "thinking", "talking"):
            for index in (0, 9, 24, 35, 57, 71):
                if index >= self.clips.count("expression-"+name):
                    continue
                with self.subTest(clip=name, index=index):
                    base, high = self.pair(name, index)
                    before = base.tobytes()
                    image = expression_detail(base, high)
                    self.assertTrue(image.getchannel("A").tobytes() == high.getchannel("A").tobytes())
                    diff = ImageChops.difference(high, image)
                    reference = base.resize(high.size, Image.Resampling.LANCZOS)
                    if name == "thinking":
                        diff.paste((0, 0, 0, 0), (190, 90, 252, 140))
                    elif name != "talking":
                        diff.paste((0, 0, 0, 0), (126, 90, 252, 140))
                    if name != "talking":
                        diff.paste((0, 0, 0, 0), (154, 166, 222, 220))
                    if name != "angry":
                        diff.paste((0, 0, 0, 0), (202, 220, 300, 332))
                    if name in ("crying", "failed", "angry"):
                        # Beyond the original small outline repairs, only
                        # opaque, warm fur in the face may change colour.
                        box = (70, 68, 310, 268)
                        # Sample this rectangle directly. Premultiplied edge
                        # colours can differ from a full resize then crop.
                        patch = base.convert("RGBa").resize((240, 200), Image.Resampling.LANCZOS,
                                                            box=(35, 34, 155, 134)).convert("RGBA")
                        r, g, b, a = patch.split()
                        fur = ImageChops.darker(r.point(lambda v: 255 if v > 194 else 0),
                                               g.point(lambda v: 255 if v > 65 else 0))
                        fur = ImageChops.darker(fur, b.point(lambda v: 255 if v < 158 else 0))
                        fur = ImageChops.darker(fur, a.point(lambda v: 255 if v > 192 else 0))
                        diff.paste((0, 0, 0, 0), box, fur)
                    self.assertIsNone(diff.convert("RGB").getbbox())
                    self.assertTrue(before == base.tobytes())
                    dark = reference.getchannel("R").point([255]*130+[0]*126)
                    bright = reference.getchannel("B").point([0]*171+[255]*85)
                    protect = ImageChops.lighter(dark, bright)
                    change = ImageChops.difference(high, image).convert("RGB")
                    change = Image.composite(change, Image.new("RGB", high.size), protect)
                    self.assertIsNone(change.getbbox(), "an existing dark or pale feature changed")

    def test_thinking_does_not_leave_an_old_paw_outline_on_the_trousers(self):
        base, high = self.pair("thinking", 8)
        image = expression_detail(base, high)
        reference = base.resize(high.size, Image.Resampling.LANCZOS)

        def edge(frame, x, y):
            a, b = frame.getpixel((x, y))[:3], frame.getpixel((x+1, y))[:3]
            return max(abs(p-q) for p, q in zip(a, b))

        def extra_rows(frame):
            return sum(any(edge(frame, x, y) > 20 and edge(reference, x, y) < 8
                           for x in range(250, 270)) for y in range(285, 320))

        self.assertGreater(extra_rows(high), 28)
        self.assertLess(extra_rows(image), 4)
        for box in ((0, 0, 384, 90), (95, 255, 190, 335), (50, 340, 315, 416)):
            self.assertTrue(image.crop(box).tobytes() == high.crop(box).tobytes())

    def test_late_thinking_turn_also_covers_the_upper_left_of_the_old_eye(self):
        for index in (45, 47, 49):
            with self.subTest(frame=index):
                base, high = self.pair("thinking", index)
                reference = base.resize(high.size, Image.Resampling.LANCZOS)
                output = expression_detail(base, high)
                area = (201, 95, 218, 112)
                delta = ImageChops.difference(reference, output).crop(area)
                self.assertLess(max(channel[1] for channel in delta.getextrema()[:3]), 17)

    def test_no_replacement_for_another_pose_or_a_different_size(self):
        for name in ("waiting", "happy"):
            base, high = self.pair(name, 3)
            self.assertIs(expression_detail(base, high), high)
        base, high = self.pair("failed", 3)
        self.assertIs(expression_detail(high, high), high)
        self.assertIs(expression_detail(base, base), base)
