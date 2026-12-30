"""The UI, decoder and Tk photos must agree when only one ZIP page fails."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageTk

import test_render_cache as window_tests
from lulu_pet.clip_library import ClipLibrary
from lulu_pet.companion import Action, begin
from lulu_pet.desktop_image import DetailLookahead
from lulu_pet.pet_state import PetMood


SOURCE = Path(__file__).resolve().parents[1] / "assets/lulu/clips"
ANGRY = "expression-angry"
MEAL = "feed-open"
OLD = (17, 42, 126, 255)
NEW = (32, 145, 82, 255)


class DetailRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        copyfile(SOURCE/"manifest.json", self.folder/"manifest.json")
        self.clips = ClipLibrary(self.folder)
        self.addCleanup(self.clips.close)
        for clip in (ANGRY, "notice-angry"):
            file = self.clips.specs[clip]["file"]
            copyfile(SOURCE/file, self.folder/file)
        self.clips.frame(ANGRY, 0)
        self.now = 100.
        self.enterContext(patch("lulu_pet.clip_library.time", SimpleNamespace(monotonic=lambda: self.now)))
        self.size = (240, 260)

    def archive(self, name, color, *, broken=None):
        image = Image.new("RGBA", (384, 416), color)
        if color == NEW:
            ImageDraw.Draw(image).rectangle((0, 0, 43, 43), fill=(0, 0, 0, 0))
        stream = BytesIO()
        image.save(stream, "WEBP", lossless=True)
        page = self.clips.specs[name]["detail_pages"]
        with ZipFile(self.folder/page, "w") as archive:
            for i in range(17):
                archive.writestr(f"{i}.webp", b"bad page" if i == broken else stream.getvalue())
        return page

    def decoder(self):
        reader = DetailLookahead(self.clips, (MEAL,))
        self.addCleanup(reader.close)
        return reader

    def request(self, reader, name, index):
        if name == ANGRY:
            reader.request_expression((name, index-1), self.size,
                                      {(name, i) for i in range(index+1, index+6)}, keep=28)
        else:
            reader.request_after((name, index-1), self.size)
        for job in tuple(reader._pending.values()):
            job.result(timeout=5)

    def test_repair_between_page_read_and_decode_cannot_pin_the_new_zip_as_broken(self):
        page = self.archive(ANGRY, OLD, broken=10)
        reader = self.decoder()
        self.clips.detail_frame((ANGRY, 9))
        handle = self.clips._page_archives[page]
        read = handle.read

        def repair_after_read(member):
            data = read(member)
            self.archive(ANGRY, NEW)
            return data

        with patch.object(handle, "read", side_effect=repair_after_read):
            self.clips.detail_frame((ANGRY, 10))
        for _ in range(2):
            self.now += 6
            self.request(reader, ANGRY, 11)
            ready = reader.take((ANGRY, 11), self.size)
            frame = self.clips.detail_frame((ANGRY, 10))
        self.assertIsNotNone(frame)
        self.assertEqual(frame.getpixel((12, 90)), NEW)
        self.assertEqual(ready[1].getpixel((10, 60)), NEW)

    def test_recheck_while_a_missing_page_returns_cannot_blacklist_the_repaired_generation(self):
        self.archive(ANGRY, OLD, broken=10)
        reader = self.decoder()
        self.request(reader, ANGRY, 10)
        self.assertIsNone(reader.take((ANGRY, 10), self.size))
        page = self.clips._page
        misses = []

        def cross_retry_deadline(*args):
            frame = page(*args)
            misses.append(frame is None)
            if len(misses) == 1:
                self.archive(ANGRY, NEW)
                self.now += 6
            return frame

        with patch.object(self.clips, "_page", side_effect=cross_retry_deadline):
            first = self.clips.detail_frame((ANGRY, 10))
        self.assertEqual(misses, [True, False])
        self.assertEqual(first.getpixel((12, 90)), NEW)
        self.assertNotIn(ANGRY, self.clips.detail_failed)
        self.now += 6
        self.request(reader, ANGRY, 11)
        self.assertEqual(reader.take((ANGRY, 11), self.size)[1].getpixel((10, 60)), NEW)
        frame = self.clips.detail_frame((ANGRY, 10))
        self.assertIsNotNone(frame)
        self.assertEqual(frame.getpixel((12, 90)), NEW)

    def test_direct_display_retires_cached_photo_and_fallback_atlas_without_starting_a_worker(self):
        self.archive(ANGRY, OLD, broken=5)
        atlas = self.clips.specs[ANGRY]["detail_file"]
        copyfile(SOURCE/atlas, self.folder/atlas)
        window_tests.RenderCacheTests.setUp(self)
        w = self.window
        self.addCleanup(w.close)
        w.animator.clips.close()
        w.animator.clips = self.clips
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=100)
        w.companion = begin(w.companion, Action.NONE, 100)
        with patch.object(w, "_task_pose", return_value=("angry", 0)), \
                patch("lulu_pet.pet_window.PREPARED_EXPRESSIONS", ()):
            show = window_tests.RenderCacheTests.show
            show(self, 100)
            t = 100 + 17.1/30
            old = show(self, t)
            self.assertTrue(w._opaque_at(15, 15))
            self.assertIsNotNone(self.clips.detail_frame((ANGRY, 5)))
            self.assertEqual(self.clips.detail_key, ANGRY)
            self.assertIsNot(show(self, t+.001), old)
            self.assertFalse(w._opaque_at(15, 15))
            self.archive(ANGRY, NEW)
            self.now += 6
            repaired = show(self, t+.002)
            self.assertEqual(ImageTk.getimage(repaired).getpixel((15, 60)), NEW)
            self.assertFalse(w._opaque_at(15, 15))
            self.assertTrue(w._opaque_at(15, 60))
            self.assertIsNone(w.meal_detail)

    def test_switching_clips_after_foreground_failure_releases_the_workers_old_handle(self):
        page = self.archive(ANGRY, OLD, broken=10)
        self.archive(MEAL, OLD)
        reader = self.decoder()
        self.request(reader, ANGRY, 11)
        handle = reader._clips._page_archives[page]
        self.assertIsNone(self.clips.detail_frame((ANGRY, 10)))
        reader.clear()
        self.request(reader, MEAL, 9)
        self.assertIsNone(handle.fp)
        self.assertIsNotNone(reader.take((MEAL, 9), self.size))
        backup = self.folder/"retired.zip"
        (self.folder/page).replace(backup)
        self.archive(ANGRY, NEW)
        self.now += 6
        self.assertEqual(self.clips.detail_frame((ANGRY, 10)).getpixel((12, 90)), NEW)

    def test_busy_worker_retires_the_previous_handle_before_processing_a_new_clip(self):
        page = self.archive(ANGRY, OLD, broken=10)
        self.archive(MEAL, OLD)
        reader = self.decoder()
        prepared, release = Event(), Event()
        original = reader._prepare
        retired = []

        def paused(token, *args):
            if token[0] == MEAL:
                retired.append(handle.fp is None)
            result = original(token, *args)
            if token == (ANGRY, 11):
                prepared.set()
                release.wait(5)
            return result

        reader._prepare = paused
        try:
            reader.request_expression((ANGRY, 10), self.size, {(ANGRY, i) for i in range(12, 17)}, keep=28)
            self.assertTrue(prepared.wait(5))
            handle = reader._clips._page_archives[page]
            self.assertIsNone(self.clips.detail_frame((ANGRY, 10)))
            reader.clear()
            reader.request_after((MEAL, 8), self.size)
            self.assertIsNotNone(handle.fp)
        finally:
            release.set()
        for job in tuple(reader._pending.values()):
            job.result(timeout=5)
        self.assertTrue(retired[0])

    def test_executor_failure_while_clearing_handles_disables_prefetch_and_releases_its_reader(self):
        page = self.archive(ANGRY, OLD, broken=10)
        reader = self.decoder()
        self.request(reader, ANGRY, 11)
        reader._executor.submit(lambda: None).result(timeout=5)
        handle = reader._clips._page_archives[page]
        self.assertIsNone(self.clips.detail_frame((ANGRY, 10)))
        with patch.object(reader._executor, "submit", side_effect=RuntimeError("unavailable")):
            with self.assertLogs("lulu_pet.desktop_image", "WARNING"):
                reader.clear()
        reader._executor.shutdown(wait=True)
        self.assertTrue(reader._disabled)
        self.assertIsNone(handle.fp)
        self.assertFalse(reader._pending)

    def test_a_disabled_worker_releases_its_open_zip_as_soon_as_the_running_decode_exits(self):
        page = self.archive(MEAL, OLD)
        reader = self.decoder()
        prepared, release = Event(), Event()
        original = reader._prepare

        def gated(token, *args):
            if token == (MEAL, 9):
                raise RuntimeError("decode failed")
            result = original(token, *args)
            prepared.set()
            release.wait(5)
            return result

        reader._prepare = gated
        try:
            reader.request_after((MEAL, 8), self.size)
            self.assertTrue(prepared.wait(5))
            handle = reader._clips._page_archives[page]
            with self.assertLogs("lulu_pet.desktop_image", "WARNING"):
                self.assertIsNone(reader.take((MEAL, 9), self.size))
            self.assertTrue(reader._disabled)
            self.assertIsNotNone(handle.fp)
        finally:
            release.set()
        reader._executor.shutdown(wait=True)
        self.assertIsNone(handle.fp)
        self.assertFalse(reader._pending)

    def test_a_fallback_installed_during_a_failed_open_is_retried_without_a_second_repair(self):
        self.archive(ANGRY, OLD, broken=10)
        atlas = self.clips.specs[ANGRY]["detail_file"]
        target = self.folder / atlas
        original = Image.open

        def install_on_failure(fp, *args, **kwargs):
            try:
                return original(fp, *args, **kwargs)
            except FileNotFoundError:
                if fp == target:
                    copyfile(SOURCE/atlas, target)
                raise

        with patch.object(Image, "open", side_effect=install_on_failure):
            self.assertIsNone(self.clips.detail_frame((ANGRY, 10)))
        self.now += 6
        self.assertIsNotNone(self.clips.detail_frame((ANGRY, 10)))

    def late_failure(self, *, cached):
        """Let another reader report a bad page at the end of this exact paint."""
        self.archive(ANGRY, OLD, broken=5)
        window_tests.RenderCacheTests.setUp(self)
        w = self.window
        self.addCleanup(w.close)
        w.animator.clips.close()
        w.animator.clips = self.clips
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=100)
        w.companion = begin(w.companion, Action.NONE, 100)
        reader = self.clips.detail_reader()
        self.addCleanup(reader.close)
        with patch.object(w, "_task_pose", return_value=("angry", 0)), ThreadPoolExecutor(1) as pool:
            show = window_tests.RenderCacheTests.show
            show(self, 100)
            t = 100 + 17.1/30
            if cached:
                old = show(self, t)
                self.assertEqual(ImageTk.getimage(old).getpixel((15, 15)), OLD)
            owner, method = (w.photo_cache, "get") if cached else (ImageTk, "PhotoImage")
            original = getattr(owner, method)
            observed = []

            def finish_and_fail(*args, **kwargs):
                value = original(*args, **kwargs)
                if not observed:
                    self.assertIsNotNone(value)
                    frame = value[0] if cached else value
                    observed.append(ImageTk.getimage(frame).getpixel((15, 15)))
                    self.assertIsNone(pool.submit(reader.detail_page, ANGRY, 5).result(timeout=5))
                return value

            with patch.object(owner, method, new=finish_and_fail):
                photo = show(self, t+.001)
            self.assertEqual(observed, [OLD])
            self.assertFalse(w._opaque_at(15, 15))
            self.assertEqual(ImageTk.getimage(photo).getpixel((15, 15))[3], 0)
            self.assertEqual(w.label.cget("image"), str(photo))

    def test_cache_hit_is_revalidated_before_publishing_a_photo_and_mask(self):
        self.late_failure(cached=True)

    def test_new_photo_is_revalidated_before_publishing_it_and_its_mask(self):
        self.late_failure(cached=False)

    def test_foreground_failure_retires_already_prepared_results_before_repair(self):
        for name in (ANGRY, MEAL):
            with self.subTest(name=name):
                page = self.archive(name, OLD, broken=10)
                reader = self.decoder()
                token = name, 11
                self.request(reader, name, 11)
                self.assertIsNotNone(reader._pending[token, self.size].result()[0])
                self.assertIsNone(self.clips.detail_frame((name, 10)))
                self.assertIsNone(reader.take(token, self.size))
                self.request(reader, name, 11)
                self.assertIsNone(reader.take(token, self.size))
                self.assertNotIn(page, reader._clips._page_archives)
                self.archive(name, NEW)
                self.now += 6
                self.request(reader, name, 11)
                mask, frame = reader.take(token, self.size)
                self.assertEqual(frame.getpixel((10, 60)), NEW)
                self.assertEqual(mask.getpixel((10, 10)), 0)
                self.assertEqual(self.clips.detail_frame(token).getpixel((12, 100)), NEW)
                reader.close()

    def test_failed_worker_falls_back_only_for_its_archive_and_recovers_mid_loop(self):
        self.archive(ANGRY, OLD, broken=10)
        self.archive(MEAL, OLD)
        reader = self.decoder()
        self.assertIsNotNone(self.clips.detail_frame((ANGRY, 9)))
        self.request(reader, ANGRY, 10)
        self.assertIsNone(reader.take((ANGRY, 10), self.size))
        self.assertIsNone(self.clips.detail_frame((ANGRY, 9)))
        with patch.object(Path, "stat", side_effect=AssertionError("per-frame stat")):
            for _ in range(12):
                self.request(reader, ANGRY, 9)
                self.assertIsNone(self.clips.detail_frame((ANGRY, 9)))
        self.assertEqual(self.clips.detail_frame((MEAL, 11)).getpixel((10, 10)), OLD)
        self.archive(ANGRY, NEW)
        self.now += 6
        for size in ((240, 260), (377, 409)):
            self.size = size
            self.request(reader, ANGRY, 9)
            mask, frame = reader.take((ANGRY, 9), size)
            self.assertEqual(frame.getpixel((10, 60)), NEW)
            self.assertEqual(mask.getpixel((10, 10)), 0)
            reader.clear()

    def test_reentering_the_same_size_cannot_reuse_an_abandoned_job(self):
        reader = self.decoder()
        started, release = Event(), Event()

        def slow_first(*args):
            if not started.is_set():
                started.set()
                release.wait(5)
                return "first"
            return "last"

        reader._prepare = slow_first
        token = ANGRY, 9
        cached = {(ANGRY, i) for i in range(10, 15)}
        reader.request_expression((ANGRY, 8), self.size, cached)
        try:
            self.assertTrue(started.wait(5))
            first = reader._pending[token, self.size]
            reader.request_expression((ANGRY, 8), (377, 409), cached)
            reader.request_expression((ANGRY, 8), self.size, cached)
        finally:
            release.set()
        self.assertEqual(first.result(timeout=5), "first")
        reader._pending[token, self.size].result(timeout=5)
        self.assertEqual(reader.take(token, self.size), "last")

    def test_old_tk_photo_and_hit_mask_are_not_reused_after_a_fallback_or_repair(self):
        self.archive(ANGRY, OLD, broken=5)
        window_tests.RenderCacheTests.setUp(self)
        w = self.window
        self.addCleanup(w.close)
        w.animator.clips.close()
        w.animator.clips = self.clips
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=100)
        w.companion = begin(w.companion, Action.NONE, 100)
        with patch.object(w, "_task_pose", return_value=("angry", 0)):
            show = window_tests.RenderCacheTests.show
            show(self, 100)
            t = 100 + 17.1/30
            old = show(self, t)
            self.assertEqual(w.animator.dense_token, (ANGRY, 9))
            self.assertEqual(ImageTk.getimage(old).getpixel((15, 15)), OLD)
            self.assertTrue(w._opaque_at(15, 15))
            self.assertIsNone(self.clips.detail_frame((ANGRY, 5)))
            fallback = show(self, t+.001)
            self.assertIsNot(fallback, old)
            self.assertFalse(w._opaque_at(15, 15))
            for job in tuple(w.meal_detail._pending.values()):
                job.result(timeout=5)
            self.archive(ANGRY, NEW)
            self.now += 6
            repaired = show(self, t+.002)
            self.assertEqual(ImageTk.getimage(repaired).getpixel((15, 60)), NEW)
            self.assertFalse(w._opaque_at(15, 15))
            self.assertTrue(w._opaque_at(15, 60))
