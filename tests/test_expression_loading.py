"""Expression anticipation must neither stall the Tk thread nor change poses."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event, get_ident
import unittest
from unittest.mock import patch

from lulu_pet.animation import SpriteAnimator
from lulu_pet.clip_library import ClipLibrary


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"
ANGRY = "expression-angry"
WAITING = "expression-waiting"
JOIN = "join-waiting-angry"


class ExpressionLoadingTests(unittest.TestCase):
    def setUp(self):
        self.pool = self.enterContext(ThreadPoolExecutor(1))
        self.lib = ClipLibrary(ASSETS/"clips")
        self.addCleanup(self.lib.close)

    def test_preparing_a_clip_does_not_publish_it_or_evict_current_poses(self):
        current = self.lib.frame(WAITING, 0)
        owner = get_ident()
        threads = []
        original = self.lib._decode

        def track(*args):
            threads.append(get_ident())
            return original(*args)

        with patch.object(self.lib, "_decode", side_effect=track):
            self.lib.expect_expression(JOIN, self.pool)
            self.pool.submit(lambda: None).result(timeout=5)
            self.assertEqual(list(self.lib.cache), [WAITING])
            self.assertIs(self.lib.frame(WAITING, 0), current)
            self.lib.expect_expression(JOIN, self.pool)
            frame = self.lib.frame(JOIN, 10/30)
        self.assertEqual(frame.info["lulu_frame"], (JOIN, 10))
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], owner)
        self.assertEqual(list(self.lib.cache), [WAITING, JOIN])
        self.assertIsNone(self.lib._expected)

    def test_stalled_load_does_not_block_a_foreground_request_or_publish_late(self):
        owner = get_ident()
        entered, release = Event(), Event()
        original = self.lib._decode
        timed_out = []

        def stall(*args):
            if get_ident() != owner:
                entered.set()
                if not release.wait(5):
                    timed_out.append(True)
            return original(*args)

        with patch.object(self.lib, "_decode", side_effect=stall):
            try:
                self.lib.expect_expression(ANGRY, self.pool)
                self.assertTrue(entered.wait(5))
                chosen = self.lib.frame(ANGRY, 0)
            finally:
                release.set()
        self.pool.submit(lambda: None).result(timeout=5)
        self.assertFalse(timed_out)
        self.assertIs(self.lib.frame(ANGRY, 0), chosen)
        self.assertIsNone(self.lib._expected)

    def test_submission_and_decode_errors_allow_a_normal_fallback(self):
        with patch.object(self.pool, "submit", side_effect=RuntimeError("closed")):
            self.lib.expect_expression(JOIN, self.pool)
            self.assertIsNotNone(self.lib.frame(JOIN, 0))
        with patch.object(self.lib, "_decode", side_effect=OSError("read failed")):
            self.lib.expect_expression(ANGRY, self.pool)
            self.pool.submit(lambda: None).result(timeout=5)
        self.assertIsNotNone(self.lib.frame(ANGRY, 0))
        self.assertFalse(self.lib.failed)

    def test_changing_the_file_cannot_adopt_the_old_decoded_atlas(self):
        self.lib.expect_expression(JOIN, self.pool)
        self.pool.submit(lambda: None).result(timeout=5)
        old = self.lib._expected.future.result()
        spec = self.lib.specs[JOIN]
        reference = self.lib._decode(JOIN, spec["fallback_file"], spec["frames"])
        changed = next(i for i, (a, b) in enumerate(zip(old, reference)) if a.tobytes() != b.tobytes())
        spec["file"] = "missing.webp"
        with self.assertLogs("lulu_pet.clip_library", "WARNING"):
            result = self.lib.frame(JOIN, changed/30)
        self.assertTrue(result.tobytes() == reference[changed].tobytes())
        self.assertIsNone(self.lib._expected)

    def test_cancelling_a_busy_read_keeps_the_other_gaze_worker_available(self):
        pool = self.enterContext(ThreadPoolExecutor(2))
        entered, release = Event(), Event()
        original = self.lib._decode
        reads = []

        def hold(name, *args):
            reads.append(name)
            entered.set()
            release.wait(5)
            return original(name, *args)

        with patch.object(self.lib, "_decode", side_effect=hold):
            try:
                self.lib.expect_expression(JOIN, pool)
                self.assertTrue(entered.wait(5))
                self.lib.cancel_expected()
                self.assertFalse(self.lib.expect_expression(WAITING, pool))
                self.assertEqual(pool.submit(lambda: "gaze").result(timeout=2), "gaze")
            finally:
                release.set()
        self.assertEqual(reads, [JOIN])
        self.assertIsNone(self.lib._expected)

    def test_replacing_the_same_path_and_repairing_both_broken_sources(self):
        source = self.lib.root
        spec = self.lib.specs[JOIN]
        primary, backup = spec["file"], spec["fallback_file"]
        with TemporaryDirectory() as folder, patch("lulu_pet.clip_library.time") as clock:
            clock.monotonic.return_value = 10
            root = Path(folder)
            copyfile(source/"manifest.json", root/"manifest.json")
            copyfile(source/primary, root/primary)
            library = ClipLibrary(root)
            try:
                library.expect_expression(JOIN, self.pool)
                self.pool.submit(lambda: None).result(timeout=5)
                (root/primary).write_bytes(b"partial")
                (root/backup).write_bytes(b"not webp")
                with self.assertLogs("lulu_pet.clip_library", "WARNING"):
                    self.assertIsNone(library.frame(JOIN, 0))
                with patch.object(self.pool, "submit", side_effect=AssertionError("repeated a bad read")):
                    library.expect_expression(JOIN, self.pool)
                    self.assertIsNone(library.frame(JOIN, 0))
                copyfile(source/primary, root/primary)
                clock.monotonic.return_value = 16
                self.assertTrue(library.frame(JOIN, 0).tobytes() == self.lib.frame(JOIN, 0).tobytes())
                self.assertNotIn(JOIN, library.failed)
            finally:
                library.close()

    def test_interrupting_at_the_first_pose_consumes_the_prepared_join_before_its_successor(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        self.addCleanup(actor.clips.close)

        def show(name, at):
            result = actor.render(("idle", 0), at, name, pose_worker=self.pool)
            self.pool.submit(lambda: None).result(timeout=5)
            return result

        show(WAITING, 10)
        start = 10 + (actor.clips.count("notice-waiting")+18)/30+.001
        show(WAITING, start)
        first = show(ANGRY, start)
        self.assertEqual(actor.dense_token, (JOIN, 7))
        owner = get_ident()
        original = actor.clips._decode

        def background_only(*args):
            self.assertNotEqual(get_ident(), owner, "re-decoded an already prepared handoff")
            return original(*args)

        with patch.object(actor.clips, "_decode", side_effect=background_only):
            interrupted = show("expression-failed", start+.002)
            self.assertEqual(actor.dense_token, (JOIN, 7))
            self.assertTrue(interrupted.tobytes() == first.tobytes())
            show("expression-failed", start+.002+6/45+.001)
            self.assertEqual(actor.dense_token, ("join-angry-failed", 0))

    def test_interrupting_during_decode_keeps_the_displayed_anchor_and_the_pending_read(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        self.addCleanup(actor.clips.close)
        actor.render(("idle", 0), 10, WAITING)
        start = 10 + (actor.clips.count("notice-waiting")+18)/30+.001
        actor.render(("idle", 0), start, WAITING)
        owner = get_ident()
        original = actor.clips._decode
        entered, release = Event(), Event()
        reads = []

        def hold(name, *args):
            if name == JOIN:
                reads.append(get_ident())
                if get_ident() != owner:
                    entered.set()
                    release.wait(5)
            return original(name, *args)

        with patch.object(actor.clips, "_decode", side_effect=hold):
            try:
                first = actor.render(("idle", 0), start, ANGRY, pose_worker=self.pool)
                self.assertTrue(entered.wait(5))
                pending = actor.clips._expected
                latest = actor.render(("idle", 0), start+.01, "expression-failed", pose_worker=self.pool)
                self.assertEqual(actor.dense_token, (JOIN, 7))
                self.assertTrue(first.tobytes() == latest.tobytes())
                self.assertNotIn(owner, reads)
                self.assertIs(actor.clips._expected, pending)
            finally:
                release.set()
            self.pool.submit(lambda: None).result(timeout=5)
            actor.render(("idle", 0), start+.04, "expression-failed", pose_worker=self.pool)
            self.assertEqual(actor.dense_token, (JOIN, 8))
            self.assertEqual(len(reads), 1)
            self.pool.submit(lambda: None).result(timeout=5)
            actor.render(("idle", 0), start+.15, "expression-failed", pose_worker=self.pool)
            self.assertEqual(actor.dense_token, ("join-angry-failed", 0))

    def test_skipping_the_handoff_drops_its_atlas_and_leaves_the_source_unmodified(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        self.addCleanup(actor.clips.close)
        actor.render(("idle", 0), 10, WAITING)
        start = 10 + (actor.clips.count("notice-waiting")+18)/30+.001
        actor.render(("idle", 0), start, WAITING)
        anchor = actor.clips.frame(WAITING, 18/30)
        original = anchor.tobytes()
        first = actor.render(("idle", 0), start, ANGRY, pose_worker=self.pool)
        self.assertIsNot(first, anchor)
        self.assertEqual(first.info["lulu_frame"], (JOIN, 7))
        self.assertIs(actor.clips.frame(WAITING, 18/30), anchor)
        self.assertEqual(anchor.info["lulu_frame"], (WAITING, 18))
        self.assertTrue(anchor.tobytes() == original)
        self.pool.submit(lambda: None).result(timeout=5)
        actor.render(("idle", 0), start+.21, ANGRY, pose_worker=self.pool)
        self.assertEqual(actor.dense_token, (ANGRY, 0))
        self.assertIsNone(actor.clips._expected)

    def test_all_join_entry_anchors_have_the_same_visible_pixels_as_the_outgoing_pose(self):
        self.lib.cache_limit = 8
        for name in self.lib.specs:
            if not name.startswith("join-"):
                continue
            old = "expression-" + name.split("-")[1]
            for slot in range(5):
                index = round(slot*(self.lib.count(old)-1)/4)
                anchor = self.lib.frame(old, index/30)
                first = self.lib.frame(name, slot*7/30)
                self.assertTrue(first.convert("RGBa").tobytes() == anchor.convert("RGBa").tobytes(), (name, slot))

    def test_a_slightly_early_refresh_does_not_drop_the_pose_between_two_ticks(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        self.addCleanup(actor.clips.close)
        actor.render(("idle", 0), 10, "expression-crying")
        start = 10 + actor.clips.count("notice-crying")/30+.001
        actor.render(("idle", 0), start, "expression-crying")
        steps = []
        # Measured 125% presentation ticks, with an extra repaint at 32.6 ms.
        for ms in (0, 12.43, 32.6, 32.6, 66.87, 99.99, 133.12, 166.28, 199.47):
            actor.render(("idle", 0), start+ms/1000, "expression-failed")
            name, step = actor.dense_token
            self.assertEqual(name, "join-crying-failed")
            steps.append(step)
        self.assertEqual(steps, sorted(steps))
        self.assertEqual(set(steps), set(range(6)))
        actor.render(("idle", 0), start+.201, "expression-failed")
        self.assertEqual(actor.dense_token, ("expression-failed", 0))

    def test_a_new_pose_is_not_skipped_even_just_before_the_next_deadline(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        self.addCleanup(actor.clips.close)
        actor.render(("idle", 0), 10, "expression-crying")
        start = 10 + actor.clips.count("notice-crying")/30+.001
        actor.render(("idle", 0), start, "expression-crying")
        actor.render(("idle", 0), start, "expression-failed")
        actor.render(("idle", 0), start+.0659, "expression-failed")
        self.assertEqual(actor.dense_token, ("join-crying-failed", 1))

    def test_animator_uses_the_outgoing_anchor_while_preparing_the_next_two_clips(self):
        paths = {p.name: sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir() if any(p.glob("frame_*.png"))}
        actor = SpriteAnimator(paths, 0)
        clips = actor.clips
        self.addCleanup(clips.close)
        owner = get_ident()
        on_main = []
        original = clips._decode

        def decode(name, *args):
            if get_ident() == owner:
                on_main.append(name)
            return original(name, *args)

        def show(name, at):
            result = actor.render(("idle", 0), at, name, pose_worker=self.pool)
            self.pool.submit(lambda: None).result(timeout=5)
            return result

        with patch.object(clips, "_decode", side_effect=decode):
            show(WAITING, 10)
            start = 10 + (clips.count("notice-waiting")+18)/30+.001
            outgoing = show(WAITING, start)
            self.assertEqual(actor.dense_token, (WAITING, 18))
            for step in range(6):
                image = show(ANGRY, start+step/30)
                self.assertEqual(actor.dense_token, (JOIN, 7+step))
                if not step:
                    self.assertTrue(outgoing.tobytes() == image.tobytes())
            show(ANGRY, start+.205)
            self.assertEqual(actor.dense_token, (ANGRY, 0))
        self.assertEqual(on_main, ["notice-waiting"])
        self.assertLessEqual(len(clips.cache), clips.cache_limit)
