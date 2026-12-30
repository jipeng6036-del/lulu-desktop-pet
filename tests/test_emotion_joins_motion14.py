"""Preserve the visible hand, shoulder and pouch paths across expression changes."""

from pathlib import Path
from statistics import mean
import unittest

from PIL import Image, ImageDraw

from lulu_pet.animation import SpriteAnimator
from lulu_pet.clip_library import ClipLibrary
from lulu_pet.desktop_image import prepare_actor_frame, resize_sprite
from lulu_pet.expression_art import SINGLE_BODY_EXPRESSIONS


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"
HAPPY_ANCHORS = (0, 18, 36, 53, 71)
FPS = 30
POUCH_JOINS = ("waiting-thinking", "crying-thinking", "waiting-failed", "crying-failed",
               "waiting-talking", "thinking-waiting")


class PouchTransitionTests(unittest.TestCase):
    def setUp(self):
        self.library = ClipLibrary(ASSETS / "clips")
        self.addCleanup(self.library.close)

    def test_pouch_repairs_keep_the_face_feet_and_all_untouched_poses_pixel_exact(self):
        art = ASSETS.parents[1] / "docs/motion22-art"
        for path in POUCH_JOINS:
            name = "join-" + path
            with Image.open(art / ("original-" + self.library.specs[name]["file"])) as source:
                original = source.convert("RGBA")
            self.assertEqual(self.library.count(name), 35)
            for i in range(35):
                bank, step = divmod(i, 7)
                x, y = i % 8 * 192, i // 8 * 208
                before = original.crop((x, y, x+192, y+208))
                after = self.library.frame(name, i/FPS)
                if path.startswith("crying-"):
                    edited = bank in (1, 2) and 3 <= step <= 5
                else:
                    edited = (2 if path.startswith("thinking-") else 1) <= step <= 5
                self.assertEqual(before.tobytes() != after.tobytes(), edited, (path, i))
                for box in ((0, 0, 192, 91), (78, 83, 115, 109), (0, 177, 192, 208)):
                    self.assertTrue(before.crop(box).tobytes() == after.crop(box).tobytes(), (path, i, box))

    def test_both_pouch_eyes_stay_visible_while_the_wrist_moves_past_them(self):
        for path in POUCH_JOINS:
            for i in range(35):
                pouch = self.library.frame("join-"+path, i/FPS).crop((52, 139, 88, 156))
                pupils = sorted(x for x in range(pouch.width) for y in range(pouch.height)
                                if pouch.getpixel((x, y))[3] >= 160 and pouch.getpixel((x, y))[0] < 88)
                # In the smallest source pose each eye has only three dark
                # pixels. They must still be two separate groups of pixels.
                self.assertGreaterEqual(len(pupils), 6, (path, i, pupils))
                self.assertGreaterEqual(pupils[-3]-pupils[2], 9, (path, i, pupils))

    def test_no_isolated_hands_or_pouch_fragments_in_the_body_silhouette(self):
        for path in POUCH_JOINS:
            for i in range(35):
                frame = self.library.frame("join-"+path, i/FPS)
                mask = frame.crop((25, 93, 167, 165)).getchannel("A").point(lambda a: 255 if a >= 96 else 0)
                self.assertEqual(mask.getpixel((71, 28)), 255)
                ImageDraw.floodfill(mask, (71, 28), 0)
                self.assertIsNone(mask.getbbox(), (path, i, mask.getbbox()))


class EmotionJoinsMotion14Tests(unittest.TestCase):
    def test_all_six_transitions_ignore_the_detached_pixel_under_the_waving_arm(self):
        library = ClipLibrary(ASSETS / "clips")
        self.addCleanup(library.close)
        for state in ("crying", "angry", "waiting", "thinking", "talking", "failed"):
            name = "join-happy-" + state
            source = library.frame(name, 14/FPS)
            image = resize_sprite(source, (377, 409))
            mask, view = prepare_actor_frame(image, color_key=True, single_body=name in SINGLE_BODY_EXPRESSIONS)
            self.assertEqual(mask.getpixel((106, 305)), 0, state)
            self.assertEqual(view.getpixel((106, 305))[3], 0, state)
            self.assertEqual(mask.getpixel((184, 193)), 255, state)

    def test_local_join_repairs_leave_every_anchor_and_unedited_pose_intact(self):
        library = ClipLibrary(ASSETS / "clips")
        self.addCleanup(library.close)
        art = ASSETS.parents[1] / "docs/motion22-art"
        for name, edits in (("join-happy-waiting", (3, 4)), ("join-waiting-crying", (1, 2, 3, 4))):
            with Image.open(art / ("original-" + library.specs[name]["file"])) as source:
                original = source.convert("RGBA")
            for i in range(library.count(name)):
                x, y = i % 8 * 192, i // 8 * 208
                before = original.crop((x, y, x+192, y+208))
                after = library.frame(name, i/FPS)
                for box in ((0, 0, 192, 59), (84, 84, 108, 104), (0, 190, 192, 208)):
                    self.assertTrue(after.crop(box).tobytes() == before.crop(box).tobytes(), (name, i, box))
                self.assertEqual(before.tobytes() == after.tobytes(), i % 7 not in edits, (name, i))

    def test_waving_arm_bends_before_both_hands_meet_the_strap(self):
        library = ClipLibrary(ASSETS / "clips")
        self.addCleanup(library.close)
        for bank in range(5):
            edges = []
            for i in (3, 4, 5):
                frame = library.frame("join-happy-waiting", (bank*7+i)/FPS)
                mask = frame.getchannel("A").point(lambda v: 255 if v >= 96 else 0)
                edges.append(mask.crop((0, 124, 96, 128)).getbbox()[0])
                cheek = [mask.crop((0, y, 96, y+1)).getbbox()[0] for y in range(78, 106)]
                self.assertLessEqual(max(abs(a-b) for a, b in zip(cheek, cheek[1:])), 1, (bank, i))
            self.assertGreaterEqual(edges[1]-edges[0], 5, bank)
            self.assertLessEqual(abs(edges[2]-edges[1]), 3, bank)

    def test_both_pouch_eyes_survive_until_the_arms_drop(self):
        library = ClipLibrary(ASSETS / "clips")
        self.addCleanup(library.close)
        for bank in range(5):
            clip = "join-waiting-crying"
            pose = library.frame(clip, (bank*7+2)/FPS)
            for box in ((62, 141, 71, 149), (76, 145, 85, 154)):
                red = pose.crop(box).getchannel("R")
                self.assertGreaterEqual(sum(red.histogram()[:130]), 4, (bank, box))
            lowered = library.frame(clip, (bank*7+3)/FPS)
            edge = lowered.crop((0, 122, 80, 132)).getchannel("A").point(lambda v: 255 if v >= 96 else 0)
            self.assertLess(edge.getbbox()[0], 54, bank)

    def test_waiting_strap_keeps_its_diagonal_as_the_paws_close(self):
        library = ClipLibrary(ASSETS / "clips")
        for bank in range(len(HAPPY_ANCHORS)):
            line_before = None
            for index in range(7):
                with self.subTest(bank=bank, index=index):
                    image = library.frame("join-happy-waiting", (bank * 7 + index) / FPS)
                    line = []
                    for x in (92, 97, 102, 107, 112, 117, 122):
                        strap_y = []
                        for y in range(108, 146):
                            r, g, b, _ = image.getpixel((x, y))
                            if r - g < 32 and g - b > 30 and b > 68 and g > 140:
                                strap_y.append(y)
                        self.assertTrue(strap_y, "The exposed strap must stay continuous across the chest")
                        line.append(mean(strap_y))
                    self.assertTrue(all(a > b for a, b in zip(line, line[1:])))
                    if line_before is not None:
                        self.assertLessEqual(max(abs(a - b) for a, b in zip(line_before, line)), 3)
                    line_before = line

    def test_crying_lowers_raised_wrist_outside_the_cheek(self):
        library = ClipLibrary(ASSETS / "clips")
        for bank in (1, 2, 3):
            with self.subTest(bank=bank):
                def wrist_x(index):
                    frame = library.frame("join-happy-crying", (bank * 7 + index) / FPS)
                    left = frame.getchannel("A").point(lambda alpha: 255 if alpha >= 180 else 0)
                    return left.crop((22, 80, 55, 155)).getbbox()[0]

                self.assertLessEqual(wrist_x(2), wrist_x(0) - 4)
                self.assertLess(wrist_x(2), wrist_x(3))
                self.assertLess(wrist_x(3), wrist_x(4))
                self.assertLess(wrist_x(4), wrist_x(5))
                self.assertLessEqual(wrist_x(5), wrist_x(6))

    def test_player_keeps_the_painted_frame_during_both_interruptions(self):
        paths = {directory.name: sorted(directory.glob("frame_*.png"))
                 for directory in ASSETS.iterdir() if any(directory.glob("frame_*.png"))}
        for before, after in (("waiting", "crying"), ("crying", "waiting")):
            with self.subTest(before=before, after=after):
                actor = SpriteAnimator(paths, 0)
                happy_at = 100
                join_at = happy_at + (8 + HAPPY_ANCHORS[1]) / FPS + .001
                actor.render(("idle", 0), happy_at, "expression-happy", 0)
                happy = actor.render(("idle", 0), join_at, "expression-happy", 0)
                self.assertEqual(actor.dense_token, ("expression-happy", 18))
                first = actor.render(("idle", 0), join_at, "expression-" + before, 0)
                self.assertEqual(actor.dense_token, ("join-happy-" + before, 7))
                self.assertEqual(first.tobytes(), happy.tobytes())
                interrupt_at = join_at + .071
                rendered = actor.render(("idle", 0), interrupt_at, "expression-" + before, 0)
                old_token = actor.dense_token
                self.assertEqual(old_token, ("join-happy-" + before, 9))
                interruption = actor.render(("idle", 0), interrupt_at, "expression-" + after, 0)
                self.assertEqual(actor.dense_token, old_token)
                self.assertEqual(interruption.tobytes(), rendered.tobytes())
                actor.render(("idle", 0), interrupt_at + 4 / 45 + .001, "expression-" + after, 0)
                self.assertEqual(actor.dense_token, (f"join-{before}-{after}", 0))
                actor.render(("idle", 0), interrupt_at + .35, "expression-" + after, 0)
                self.assertEqual(actor.dense_token[0], "expression-" + after)
