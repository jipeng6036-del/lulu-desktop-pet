"""Startup, diagnostic frame access and the basic renderer share the same artwork."""

from collections import deque
from pathlib import Path
from random import Random
import tkinter as tk
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

from lulu_pet.animation import head_landmark
from lulu_pet.asset_loader import validate_required_states
from lulu_pet.companion import Action
from lulu_pet.pet_window import LIVELY_STATES, REQUIRED_STATES, PetWindow


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "lulu"


def reference_landmark(image):
    """Flood-fill individual pixels in scan order as an independent reference."""
    r, g, b, a = image.resize((96, 104), Image.Resampling.BILINEAR).split()
    red = ImageChops.subtract(r, g).point(lambda p: 255 if p > 22 else 0)
    gold = ImageChops.subtract(g, b).point(lambda p: 255 if p > 35 else 0)
    mask = ImageChops.multiply(ImageChops.multiply(red, gold), a).crop((0, 15, 96, 66))
    active = bytearray(mask.tobytes())
    best, box = 0, (30, 10, 66, 50)
    for i in range(len(active)):
        if active[i] < 64:
            continue
        queue = deque([i])
        active[i] = 0
        points = []
        while queue:
            pos = queue.popleft()
            y, x = divmod(pos, 96)
            points.append((x, y))
            for a, b in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if 0 <= a < 96 and 0 <= b < 51 and active[b*96+a] >= 64:
                    active[b*96+a] = 0
                    queue.append(b*96+a)
        if len(points) > best:
            best = len(points)
            xs, ys = zip(*points)
            box = min(xs), min(ys), max(xs)+1, max(ys)+1
    l, t, r, b = box
    return l+r, t+b+30, 2*(r-l), 2*(b-t)


class LandmarkTests(TestCase):
    def test_all_actor_landmarks_match_the_pixel_reference(self):
        paths = validate_required_states(ASSETS, REQUIRED_STATES + LIVELY_STATES)
        for name, files in paths.items():
            if name == "props":
                continue
            for path in files:
                with self.subTest(name=name, path=path.name), Image.open(path) as source:
                    im = source.convert("RGBA")
                    self.assertEqual(head_landmark(im), reference_landmark(im))

    def test_scan_order_ties_diagonal_contacts_and_thresholds(self):
        rng = Random(691)
        for mode in ("empty", "diagonal", "corners", "speckles", "bridges"):
            with self.subTest(mode=mode):
                image = Image.new("RGBA", (96, 104))
                draw = ImageDraw.Draw(image)
                orange = (200, 145, 20, 64)
                if mode == "diagonal":
                    draw.rectangle((0, 15, 15, 30), fill=orange)
                    draw.rectangle((16, 31, 31, 46), fill=orange)
                    draw.line((0, 42, 95, 42), fill=orange[:3]+(63,))
                elif mode == "corners":
                    draw.rectangle((0, 15, 95, 65), outline=orange)
                elif mode == "speckles":
                    image = Image.frombytes("RGBA", image.size, rng.randbytes(96*104*4))
                elif mode == "bridges":
                    for x in range(0, 96, 3):
                        draw.line((x, 15, x, 65), fill=orange)
                    draw.line((0, 65, 95, 65), fill=orange)
                self.assertEqual(head_landmark(image), reference_landmark(image))


class StartupFrameTests(TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()

    def open_pet(self):
        w = PetWindow(self.root, ASSETS)
        self.addCleanup(w.close)
        self.root.deiconify()
        self.root.update_idletasks()
        return w

    def test_smooth_renderer_does_not_duplicate_all_tk_photos_or_defer_the_cost_to_touch(self):
        loaded = []
        original = tk.PhotoImage.__init__

        def record(photo, *args, **kwargs):
            if "file" in kwargs:
                loaded.append(Path(kwargs["file"]))
            return original(photo, *args, **kwargs)

        with patch.object(tk.PhotoImage, "__init__", record):
            w = self.open_pet()
            self.assertIsNotNone(w.animator)
            self.assertLessEqual(len(loaded), 3)
            initial = list(loaded)
            press = SimpleNamespace(x_root=w.label.winfo_rootx()+round(96*w.render_scale),
                                    y_root=w.label.winfo_rooty()+round(75*w.render_scale))
            w._on_press(press)
            self.assertEqual(w.companion.action, Action.PET)
            w._on_release(press)
            w._feed_from_menu()
            self.assertEqual(w.companion.action, Action.FEED)
            self.assertEqual(loaded, initial)
            source = w.source_frame
            self.assertIn(source, w.frames["feeding"])
            self.assertIs(w.source_frame, source)
            self.assertTrue(source.transparency_get(0, 0))
            self.assertIs(w.frames["idle"][-1], w.frames["idle"][:][-1])
            self.assertEqual(loaded, initial)
        w.close()
        self.assertIsNone(w.source_frame)

    def test_basic_renderer_still_shows_original_tk_photos(self):
        with patch("lulu_pet.pet_window.SpriteAnimator", None):
            w = self.open_pet()
            self.assertIsNone(w.animator)
            self.assertIs(w.display_frame, w.source_frame)
            self.assertIsInstance(w.display_frame, tk.PhotoImage)
            self.assertIs(w.prop_frames, w.frames["props"])
            self.assertFalse(w._opaque_at(0, 0))
            w._feed_from_menu()
            self.assertIn(w.display_frame, w.frames["feeding"])
