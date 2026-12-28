"""The fast first-frame path must publish exactly the same authored pixels."""

from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lulu_pet.ambient_motion import AmbientPose
from lulu_pet.clip_library import ClipLibrary, PAGE_ARCHIVE_LIMIT, PAGE_CACHE_LIMIT
from lulu_pet.gait import GaitPlayer, PHASES
from tools.build_motion_pages import NAMES


CLIPS = Path(__file__).resolve().parents[1]/"assets/lulu/clips"


class MotionPageTests(unittest.TestCase):
    def setUp(self):
        self.library = ClipLibrary(CLIPS)
        self.addCleanup(self.library.close)

    def test_all_base_pages_match_the_original_atlas_including_transparent_rgb(self):
        library = self.library
        for name in NAMES:
            with self.subTest(clip=name):
                spec = library.specs[name]
                count = library.count(name)
                self.assertEqual(spec["pages"], Path(spec["file"]).stem+"-pages.zip")
                original = library._decode(name, spec["file"], count)
                with ZipFile(CLIPS/spec["pages"]) as archive:
                    self.assertEqual(archive.namelist(), [f"{i}.webp" for i in range(count)])
                with patch.object(library, "_decode", side_effect=AssertionError("unexpected atlas fallback")):
                    for i, expected in enumerate(original):
                        frame = library.frame(name, i/library.fps)
                        self.assertEqual(frame.info["lulu_frame"], (name, i))
                        self.assertEqual(frame.tobytes(), expected.tobytes(), (name, i))
                self.assertLessEqual(len(library._page_archives), PAGE_ARCHIVE_LIMIT)
                self.assertLessEqual(len(library.pages), PAGE_CACHE_LIMIT)

    def test_sleep_loop_decodes_once_per_frame_without_expanding_the_atlas_cache(self):
        library = self.library
        library.cache_limit = 1
        name = "sleep-loop"
        count = library.count(name)
        first = library.frame(name, 0, loop=True)
        self.assertEqual(len(library.cache[name]), 1)
        for i in range(1, count):
            library.frame(name, i/library.fps, loop=True)
        with patch.object(library, "_page", side_effect=AssertionError("redecoded loop")):
            self.assertIs(library.frame(name, count/library.fps, loop=True), first)
            for i in range(count):
                frame = library.frame(name, (i+count)/library.fps, loop=True)
                self.assertEqual(frame.info["lulu_frame"], (name, i))
        library.frame("highfive-enter", 0)
        self.assertEqual(len(library.cache), 1)
        self.assertNotIn(name, library.cache)
        self.assertLessEqual(len(library.pages), PAGE_CACHE_LIMIT)

    def test_warming_gait_and_nuzzle_uses_only_initial_pages(self):
        gait = GaitPlayer(CLIPS)
        nuzzle = ClipLibrary(CLIPS, compact=True)
        self.addCleanup(nuzzle.close)
        self.addCleanup(gait.clips.close)
        with patch.object(ClipLibrary, "_decode", side_effect=AssertionError("startup atlas decode")):
            self.assertTrue(gait.warm())
            for name in ("gemini-nuzzle", "nuzzle-to-lift"):
                self.assertIsNotNone(nuzzle.frame(name, 0))
        self.assertEqual(len(gait.clips.pages), 2)
        self.assertEqual(len(nuzzle.pages), 2)
        self.assertFalse(gait.clips.cache)
        self.assertFalse(nuzzle.cache)

    def test_turning_around_reuses_stride_frames_with_a_fixed_memory_bound(self):
        gait = GaitPlayer(CLIPS)
        lib = gait.clips
        self.addCleanup(lib.close)
        names = ("gait-left", "gait-right")
        bank = [(name, index) for name in names for index in range(13, 13 + 2*PHASES)]
        original = [lib.frame(name, i/lib.fps) for name, i in bank]
        self.assertEqual(len(lib.pages), len(bank))
        for (name, i), expected in zip(bank, original):
            self.assertIs(lib.frame(name, i/lib.fps), expected)
        for name in names:
            for i in range(lib.count(name)):
                self.assertIsNotNone(lib.frame(name, i/lib.fps))
        self.assertEqual(len(lib.pages), 4*PHASES)
        self.assertEqual(self.library.page_cache_limit, PAGE_CACHE_LIMIT)
        gait.sample(AmbientPose(0, 0, 0, facing=1.0, walking=True), 100)
        for i in range(1, 11):
            gait.sample(None, 100+i/10)
        self.assertGreater(len(lib.pages), PAGE_CACHE_LIMIT)
        gait.sample(None, 102.1)
        self.assertEqual(len(lib.pages), PAGE_CACHE_LIMIT)
        for archive in list(lib._page_archives.values()):
            self.assertIsNotNone(archive.fp)
        handles = tuple(lib._page_archives.values())
        lib.close()
        self.assertTrue(all(archive.fp is None for archive in handles))
        self.assertFalse(lib.pages)

    def test_incomplete_loop_can_fall_back_mid_cycle_and_releases_every_archive(self):
        library = self.library
        name = "sleep-loop"
        spec = library.specs[name]
        original = library._decode(name, spec["file"], spec["frames"])
        library.frame(name, 0, loop=True)
        archive = library._page_archives[spec["pages"]]
        with patch.object(archive, "read", side_effect=KeyError("missing")):
            self.assertEqual(library.frame(name, 1/30, loop=True).tobytes(), original[1].tobytes())
        self.assertIsNone(archive.fp)
        self.assertIn(spec["pages"], library.unavailable_pages)
        self.assertFalse(library.pages)
        self.assertEqual(library.frame(name, 96/30, loop=True).tobytes(), original[0].tobytes())
        self.assertEqual(library.frame(name, 1000).tobytes(), original[-1].tobytes())
        library.close()
        self.assertFalse(library.cache)
        self.assertFalse(library.pages)
        self.assertFalse(library._page_archives)

    def test_crc_failure_releases_only_the_unusable_stride_pages(self):
        lib = GaitPlayer(CLIPS).clips
        self.addCleanup(lib.close)
        for i in range(71):
            lib.frame("gait-left", i/30)
        right = lib.frame("gait-right", 0)
        self.assertEqual(len(lib.pages), 72)
        left_file = lib.specs["gait-left"]["pages"]
        handle = lib._page_archives[left_file]
        handle.getinfo("71.webp").CRC ^= 1
        replacement = lib.frame("gait-left", 71/30)
        reference = self.library.frame("gait-left", 71/30)
        self.assertEqual(replacement.tobytes(), reference.tobytes())
        self.assertIsNone(handle.fp)
        self.assertEqual(list(lib.pages.values()), [right])
        self.assertIs(lib.frame("gait-right", 0), right)
        self.assertEqual(replacement.info["lulu_frame"], ("gait-left", 71))

    def test_repaired_page_or_atlas_recovers_without_retrying_every_frame(self):
        name = "gait-left"
        spec = self.library.specs[name]
        expected = self.library.frame(name, 17/30)
        for source in ("pages", "file"):
            with self.subTest(source=source), TemporaryDirectory() as folder:
                root = Path(folder)
                copyfile(CLIPS/"manifest.json", root/"manifest.json")
                (root/spec["pages"]).write_bytes(b"partial archive")
                with patch("time.monotonic", return_value=10) as clock:
                    lib = ClipLibrary(root)
                    try:
                        with self.assertLogs("lulu_pet.clip_library", "WARNING"):
                            self.assertIsNone(lib.frame(name, 0))
                        self.assertIn(name, lib.failed)
                        with patch.object(Path, "stat", side_effect=AssertionError("stat on every frame")):
                            for i in range(30):
                                self.assertIsNone(lib.frame(name, i/30))
                        clock.return_value = 20
                        with patch.object(lib, "_decode", side_effect=AssertionError("unchanged source")):
                            self.assertIsNone(lib.frame(name, 0))
                        copyfile(CLIPS/spec[source], root/spec[source])
                        clock.return_value = 30
                        recovered = lib.frame(name, 17/30)
                        self.assertIsNotNone(recovered)
                        self.assertEqual(recovered.tobytes(), expected.tobytes())
                        self.assertNotIn(name, lib.failed)
                    finally:
                        lib.close()

    def test_repaired_detail_archive_does_not_evict_the_base_pose(self):
        name = "ground-pass-left-catch"
        with TemporaryDirectory() as folder, patch("time.monotonic", return_value=50) as clock:
            root = Path(folder)
            spec = self.library.specs[name]
            copyfile(CLIPS/"manifest.json", root/"manifest.json")
            copyfile(CLIPS/spec["file"], root/spec["file"])
            lib = ClipLibrary(root)
            try:
                base = lib.frame(name, 0)
                self.assertIsNotNone(base)
                self.assertIsNone(lib.detail_frame((name, 0)))
                self.assertIn(name, lib.detail_failed)
                copyfile(CLIPS/spec["detail_pages"], root/spec["detail_pages"])
                clock.return_value = 60
                restored = lib.detail_frame((name, 0))
                self.assertEqual(restored.tobytes(), self.library.detail_frame((name, 0)).tobytes())
                self.assertNotIn(name, lib.detail_failed)
                self.assertIs(lib.frame(name, 0), base)
            finally:
                lib.close()

    def test_archive_repaired_while_atlas_was_cached_survives_loss_of_that_atlas(self):
        for name, detail in (("sleep-loop", False), ("ground-pass-left-catch", True)):
            with self.subTest(name=name), TemporaryDirectory() as folder:
                root = Path(folder)
                spec = self.library.specs[name]
                page = spec["detail_pages" if detail else "pages"]
                atlas = spec["detail_file" if detail else "file"]
                copyfile(CLIPS/"manifest.json", root/"manifest.json")
                copyfile(CLIPS/atlas, root/atlas)
                (root/page).write_bytes(b"not a zip")
                lib = ClipLibrary(root)
                try:
                    def get(index):
                        return lib.detail_frame((name, index)) if detail else lib.frame(name, index/30, loop=True)

                    self.assertIsNotNone(get(0))
                    self.assertIn(page, lib.unavailable_pages)
                    copyfile(CLIPS/page, root/page)
                    (root/atlas).unlink()
                    lib.cache.clear()
                    lib.detail_key = lib.detail_atlas = None
                    expected = (self.library.detail_frame((name, 1)) if detail
                                else self.library.frame(name, 1/30))
                    recovered = get(1)
                    self.assertIsNotNone(recovered)
                    self.assertEqual(recovered.tobytes(), expected.tobytes())
                    self.assertNotIn(page, lib.unavailable_pages)
                finally:
                    lib.close()

    def test_missing_wake_primary_does_not_bypass_the_configured_fallback(self):
        library = self.library
        spec = library.specs["wake"]
        spec["file"] = "missing.webp"
        expected = library._decode("wake", spec["fallback_file"], spec["frames"])[3]
        with self.assertLogs("lulu_pet.clip_library", "WARNING"):
            result = library.frame("wake", 3/30)
        self.assertEqual(result.tobytes(), expected.tobytes())

    def test_switching_a_partially_loaded_loop_to_atlas_preserves_full_length(self):
        library = self.library
        name = "sleep-loop"
        spec = library.specs[name]
        expected = library._decode(name, spec["file"], spec["frames"])
        library.frame(name, 5/30, loop=True)
        del spec["pages"]
        for index in (0, 95, 96, 104):
            current = library.frame(name, index/30, loop=True)
            self.assertEqual(current.tobytes(), expected[index % 96].tobytes())
            self.assertEqual(current.info["lulu_frame"], (name, index % 96))
        library.prepare([name])
        self.assertEqual(len(library.prepared[name]), 96)

    def test_warm_archive_and_partial_loop_respect_a_changed_primary(self):
        for name in ("sleep-enter", "wake"):
            for loop in (True, False):
                with self.subTest(clip=name, loop=loop):
                    library = ClipLibrary(CLIPS)
                    self.addCleanup(library.close)
                    spec = library.specs[name]
                    library.frame(name, 3/30, loop=loop)
                    self.assertIn(spec["pages"], library._page_archives)
                    spec["file"] = "missing-replacement.webp"
                    frames = library._decode(name, spec["fallback_file"], spec["frames"])
                    with self.assertLogs("lulu_pet.clip_library", "WARNING"):
                        current = library.frame(name, 3/30, loop=loop)
                    self.assertEqual(current.tobytes(), frames[3].tobytes())
                    with patch.object(library, "_decode", side_effect=AssertionError("repeated fallback")):
                        self.assertEqual(library.frame(name, 4/30, loop=loop).tobytes(), frames[4].tobytes())
