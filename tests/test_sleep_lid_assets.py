from pathlib import Path
import unittest

from PIL import Image

from lulu_pet.animation import SpriteAnimator
from lulu_pet.clip_library import ClipLibrary


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"
FPS = 30
EDITED = range(28, 34)


def visible(frame):
    return frame.convert("RGBa").tobytes()


class SleepLidAssetsTests(unittest.TestCase):
    def setUp(self):
        self.library = ClipLibrary(ASSETS / "clips")

    def test_descent_keeps_the_original_clip_duration_feet_and_seated_join(self):
        clip = "sleep-enter"
        spec = self.library.specs[clip]
        self.assertEqual(self.library.count(clip), 45)
        baseline = self.library._decode(clip, spec["fallback_file"], 45)
        for index, before in enumerate(baseline):
            with self.subTest(frame=index):
                after = self.library.frame(clip, index / FPS)
                self.assertEqual(after.info["lulu_frame"], (clip, index))
                if index in EDITED:
                    self.assertNotEqual(visible(after), visible(before))
                    soles = (0, 177, 192, 208)
                    if 30 <= index <= 33:
                        # The previously blended legs are the edited region.
                        # Keep both planted bounds and the floor as that shape resolves.
                        old_box, new_box = (frame.crop(soles).getchannel("A")
                            .point(lambda alpha: 255 if alpha >= 96 else 0).getbbox()
                            for frame in (before, after))
                        self.assertEqual(new_box[3], old_box[3])
                        self.assertLessEqual(abs(new_box[0] - old_box[0]), 1)
                        self.assertLessEqual(abs(new_box[2] - old_box[2]), 1)
                    else:
                        self.assertEqual(visible(after.crop(soles)), visible(before.crop(soles)))
                        center_hem = (78, 163, 113, 184)
                        self.assertEqual(visible(after.crop(center_hem)), visible(before.crop(center_hem)))
                elif 5 <= index <= 10:
                    # motion.18 repaired only the soft matte at the two sides.
                    restored = after.copy()
                    for box in ((37, 110, 67, 160), (125, 110, 151, 162)):
                        restored.paste(before.crop(box), box[:2])
                    self.assertEqual(visible(restored), visible(before))
                else:
                    self.assertEqual(after.tobytes(), before.tobytes())
        self.assertEqual(visible(self.library.frame(clip, 44 / FPS)),
                         visible(self.library.frame("sleep-loop", 0)))
        self.assertEqual(visible(self.library.frame("sleep-loop", 100)),
                         visible(self.library.frame("wake", 0)))

    def test_solid_lids_have_no_dark_pupil_above_the_closed_eye_line(self):
        for index, eye_line in zip(range(31, 34), (75, 77, 80), strict=True):
            for x in (76, 116):
                with self.subTest(frame=index, eye=x):
                    frame = self.library.frame("sleep-enter", index / FPS)
                    pupil_area = frame.crop((x - 4, eye_line - 6, x + 5, eye_line - 1))
                    lid_area = frame.crop((x - 4, eye_line, x + 5, eye_line + 5))
                    self.assertGreater(pupil_area.getchannel("R").getextrema()[0], 228)
                    self.assertLess(lid_area.getchannel("R").getextrema()[0], 50)

    def test_edited_descent_is_the_shared_first_frame_for_wake_and_lift(self):
        images = {path.name: sorted(path.glob("frame_*.png")) for path in ASSETS.iterdir() if path.is_dir()}
        images = {name: frames for name, frames in images.items() if frames}
        animator = SpriteAnimator(images, 0)
        for index in EDITED:
            with self.subTest(frame=index):
                expected = self.library.frame("sleep-enter", index / FPS)
                animator.render(("sleep", 0), 1, "sleep", index / FPS)
                waking = animator.render(("idle", 0), 1.01, "wake", 0)
                self.assertEqual(animator.dense_token, ("sleep-enter", index))
                self.assertEqual(visible(waking), visible(expected))
                animator.lift_bridge = ("sleep-enter", index)
                self.assertEqual(visible(animator._lift_frame(0)), visible(expected))
                animator.lift_bridge = None

    def test_wake_and_held_rise_still_share_the_first_32_visible_frames(self):
        for index in range(32):
            with self.subTest(frame=index):
                wake = self.library.frame("wake", index / FPS)
                held = self.library.frame("rise-to-hand", index / FPS)
                # Transparent RGB can differ in the packaged atlases.
                covered = wake.getchannel("A").point([0] + [255] * 255)
                self.assertEqual(wake.getchannel("A").tobytes(), held.getchannel("A").tobytes())
                blank = Image.new("RGBA", wake.size)
                self.assertEqual(Image.composite(wake, blank, covered).tobytes(),
                                 Image.composite(held, blank, covered).tobytes())

    def test_missing_repaint_uses_the_prior_single_seat_contour(self):
        clip = "sleep-enter"
        self.library.specs[clip]["file"] = "missing-sleep-atlas.webp"
        fallback = self.library.specs[clip]["fallback_file"]
        before = self.library._decode(clip, fallback, 45)
        with self.assertLogs("lulu_pet.clip_library", "WARNING"):
            selected = self.library.frame(clip, 32 / FPS)
        self.assertEqual(visible(selected), visible(before[32]))
