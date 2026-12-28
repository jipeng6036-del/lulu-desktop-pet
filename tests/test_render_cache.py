from dataclasses import replace
from math import cos, pi
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import ImageTk

from lulu_pet.ambient_motion import AmbientPose
from lulu_pet.companion import Action, begin
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.motion_feel import MotionStyle
from lulu_pet.pet_window import PetWindow


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"


class RenderCacheTests(unittest.TestCase):
    def test_enlarging_a_warm_idle_pose_does_not_reuse_low_resolution_art(self):
        animator = self.window.animator
        animator.idle_cache.clear()
        still = AmbientPose(0, 0, 0)
        animator.use_detail = False
        animator.render(("idle", 0), 100, "none", ambient=still)
        small = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertIn("lulu_render", small.info)
        self.assertNotIn("daily_detail", small.info)
        animator.use_detail = True
        large = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertIn("daily_detail", large.info)
        self.assertIs(large, animator.render(("idle", 0), 101, "none", ambient=still))
        animator.idle_cache.clear()
        reference = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertEqual(large.info["daily_detail"].tobytes(), reference.info["daily_detail"].tobytes())
        self.assertEqual(large.tobytes(), reference.tobytes())

    def test_idle_cache_keeps_breathing_and_does_not_cache_a_transition(self):
        animator = self.window.animator
        animator.render(("idle", 0), 100, "none")
        frames = [animator.render(("idle", 0), 101 + i / 30, "none", calm=True) for i in range(180)]
        self.assertGreater(len({frame.tobytes() for frame in frames}), 6)
        self.assertLessEqual(len(animator.idle_cache), 48)
        self.assertTrue(any(frame.info.get("lulu_render") for frame in frames))
        transitional = animator.render(("gaze", 1), 107.1, "none", calm=True)
        self.assertNotIn("lulu_render", transitional.info)
        self.window.close()
        self.assertFalse(animator.idle_cache)

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        display = Display("main", Rect(0, 0, 2560, 1440), Rect(0, 0, 2560, 1440), 1.5, True)
        self.window = PetWindow(self.root, ASSETS, display_provider=lambda: DesktopRegion((display,)))
        for job in (self.window.state_job, self.window.motion_job, self.window.frame_job):
            self.root.after_cancel(job)
        self.window.companion = replace(begin(self.window.companion, Action.PET, 100),
                                        touching_head=True, strokes=4)

    def tearDown(self):
        self.window.close()

    def show(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._show_current_frame()
        return self.window.display_frame

    def pixels(self, photo):
        return ImageTk.getimage(photo).convert("RGBa").tobytes()

    def test_dense_cache_and_motion_frames_do_not_mutate_displayed_photos(self):
        first = self.show(100.7)
        pixels = self.pixels(first)
        next_frame = self.show(100.8)
        self.assertIsNot(first, next_frame)
        self.assertNotEqual(pixels, self.pixels(next_frame))
        self.window.companion = replace(self.window.companion, started_at=100.8)
        self.assertIs(first, self.show(101.5))
        self.window.companion = begin(self.window.companion, Action.TICKLE, 102)
        moving = self.show(102.3)
        before = self.pixels(moving)
        following = self.show(102.4)
        self.assertIsNot(moving, following)
        self.assertNotEqual(before, self.pixels(following))
        self.assertEqual(before, self.pixels(moving), "The next frame mutated the currently displayed photo")
        self.assertEqual(pixels, self.pixels(first), "Mutable painting changed an immutable cached photo")

    def test_pause_resume_preserves_dense_phase_and_cached_image(self):
        first = self.show(100.7)
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._toggle_paused()
        self.assertIs(first, self.show(110))
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110.7):
            self.window._toggle_paused()
        self.assertIs(first, self.window.display_frame)
        self.assertIsNot(first, self.show(110.8))

    def test_resize_discards_old_cache_and_keeps_the_scaled_hit_mask(self):
        first = self.show(100.7)
        old_names = {str(entry[0]) for entry in self.window.photo_cache.values()}
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._apply_desktop_options(60, "main", True, False)
        self.root.update_idletasks()
        self.assertEqual(self.window.display_frame.width(), 173)
        self.assertEqual(self.window.animator.alpha.size, (173, 187))
        self.assertTrue(old_names.isdisjoint(str(entry[0]) for entry in self.window.photo_cache.values()))
        self.assertIsNot(first, self.window.display_frame)
        mask = self.window.animator.alpha
        for y in range(0, mask.height, 7):
            for x in range(0, mask.width, 7):
                self.assertEqual(self.window._opaque_at(x, y), mask.getpixel((x, y)) >= 48)
        self.assertFalse(self.window._opaque_at(-1, 0))
        self.assertFalse(self.window._opaque_at(mask.width, mask.height))
        self.window.companion = replace(self.window.companion, started_at=100.8)
        self.assertIs(self.window.display_frame, self.show(101.5))

    def test_dense_photo_cache_is_bounded_by_bytes_and_entries(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._apply_desktop_options(140, "main", True, False)
        for tick in range(24):
            self.show(100.6 + tick / 30)
        self.window.companion = begin(self.window.companion, Action.RELEASE, 102)
        for tick in range(24):
            self.show(102 + tick / 30)
        self.assertGreater(len(self.window.photo_cache), 0)
        self.assertLessEqual(len(self.window.photo_cache), 32)
        self.assertLessEqual(self.window.photo_cache_bytes, 24 * 1024 * 1024)
        self.assertEqual(self.window.photo_cache_bytes, sum(item[2] for item in self.window.photo_cache.values()))

    def test_reused_idle_photos_can_still_be_evicted_and_never_outlive_the_cache(self):
        w = self.window
        with (patch("lulu_pet.pet_window.PHOTO_CACHE_LIMIT", 8),
              patch("lulu_pet.pet_window.PHOTO_CACHE_BYTES", 80)):
            w.photo_cache.clear()
            w.photo_cache_bytes = 0
            w._reused_idle.clear()
            for key in range(8):
                w._cache_photo(key, object(), None, 10, None, idle=True)
            w._reused_idle.add(0)
            w._cache_photo(8, object(), None, 10, None, idle=True)
            self.assertIn(0, w.photo_cache)
            self.assertNotIn(1, w.photo_cache)
            self.assertEqual(len(w.photo_cache), 8)
            w._reused_idle.update(w.photo_cache)
            w._cache_photo(9, object(), None, 30, None, idle=True)
            self.assertEqual(list(w.photo_cache), [4, 5, 6, 7, 8, 9])
            self.assertEqual(w.photo_cache_bytes, 80)
            self.assertLessEqual(w._reused_idle, w.photo_cache.keys())
            w._cache_photo(10, object(), None, 80, None, idle=False)
            self.assertEqual(list(w.photo_cache), [10])
            self.assertFalse(w._reused_idle)
            w._cache_photo(11, object(), None, 81, None, idle=True)
            self.assertEqual(list(w.photo_cache), [10])
        w._reused_idle.add(10)
        w._apply_desktop_options(120, "main", True, False)
        self.assertFalse(w._reused_idle)

    def test_one_pose_breathing_keeps_turning_points_and_respects_small_photo_budgets(self):
        w = self.window

        def at(x, y):
            token = ("idle-render", ("idle", 0), 1+x*.0004, 1+y*.0004, True)
            return token, 1.5, 16, (0, 0), 0, None

        turning, brief = at(10, 18), at(1, 3)
        for slots, single_pose in ((12, True), (12, False), (4, True)):
            with (self.subTest(slots=slots, single_pose=single_pose),
                  patch("lulu_pet.pet_window.PHOTO_CACHE_BYTES", slots*10)):
                w.photo_cache.clear()
                w._reused_idle.clear()
                w.photo_cache_bytes = 0
                poses = [turning, brief, at(0, 0), at(-10, -18), at(1, 2), at(-1, -2),
                         at(2, 4), at(-2, -4), at(3, 5), at(-3, -5), at(4, 7), at(-4, -7), at(5, 9)]
                for key in poses[:slots+1]:
                    w._cache_photo(key, object(), None, 10, None, idle=True, single_pose_idle=single_pose)
                self.assertEqual(len(w.photo_cache), slots)
                self.assertEqual(w.photo_cache_bytes, slots*10)
                self.assertIn(poses[slots], w.photo_cache)
                self.assertEqual(turning in w.photo_cache, single_pose and slots == 12)
                self.assertEqual(brief in w.photo_cache, not single_pose or slots == 4)

    def test_one_pose_reuse_keeps_cached_breaths_pixel_identical_across_detail_changes(self):
        animator = self.window.animator
        animator.idle_cache.clear()
        for i in range(360):
            animator.use_detail = 120 <= i < 240
            pose = AmbientPose(-cos(i*2*pi/109.5), 0, 0)
            frame = animator.render(("idle", 0), 100+i/30, "none", ambient=pose, single_pose_idle=True)
            self.assertLessEqual(len(animator.idle_cache), 48)
            if i % 30 == 25:
                token = frame.info["lulu_render"]
                self.assertEqual(token[-1], animator.use_detail)
                self.assertEqual("daily_detail" in frame.info, animator.use_detail)
                self.assertEqual(animator.alpha.tobytes(), frame.getchannel("A").tobytes())
                cached = animator.render(("idle", 0), 100+i/30, "none", ambient=pose, single_pose_idle=True)
                self.assertIs(cached, frame)
                del animator.idle_cache[token]
                fresh = animator.render(("idle", 0), 100+i/30, "none", ambient=pose)
                self.assertEqual(cached.tobytes(), fresh.tobytes())
                if animator.use_detail:
                    self.assertEqual(cached.info["daily_detail"].tobytes(), fresh.info["daily_detail"].tobytes())

    def test_leaning_dense_frames_still_use_the_motion_renderer(self):
        animator = self.window.animator
        animator.render(("petting", 0), 100.7, "pet", 0.7, motion=MotionStyle(lean=0.8))
        self.assertFalse(animator.raw_dense, "Stationary cache suppressed the remaining movement lean")

    def test_close_releases_both_image_caches_and_remains_idempotent(self):
        self.show(100.7)
        self.assertTrue(self.window.photo_cache)
        self.window.close()
        self.assertFalse(self.window.photo_cache)
        self.assertEqual(self.window.photo_cache_bytes, 0)
        self.assertIsNone(self.window.render_photo)
        self.assertIsNone(self.window.render_photo_back)
        self.assertIsNone(self.window.display_frame)
        self.window.close()
