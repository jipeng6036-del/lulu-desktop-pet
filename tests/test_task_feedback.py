import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.preferences import Preferences, load_preferences, save_preferences, seed_preview_profile
from lulu_pet.single_instance import DesktopInstance
from lulu_pet.task_feedback import TaskFeedback
from lulu_pet.version import PROFILE_DIRECTORY


class TaskFeedbackTests(unittest.TestCase):
    def make_reader(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        wall = 1_800_000_000_000
        reader = TaskFeedback(Path(temp.name), started_ms=wall)

        def mark(offset, session, sequence, phase):
            path = reader.inbox / f"{wall+offset:013}-{session*32}-{sequence:08}-{phase}.evt"
            path.touch()
            return path

        return reader, wall, mark

    def test_a_locked_old_marker_cannot_resurrect_a_finished_turn(self):
        for retry in (.4, 4., 29.):
            with self.subTest(retry=retry):
                reader, wall, mark = self.make_reader()
                old = mark(0, "a", 1, "thinking")
                mark(30, "a", 2, "talking")
                mark(70, "a", 3, "done")
                unlink = Path.unlink

                def locked(path):
                    if path == old:
                        raise PermissionError("publisher still closing the marker")
                    unlink(path)

                with patch.object(Path, "unlink", locked):
                    reader.poll(10., wall_ms=wall+100)
                self.assertTrue(old.exists())
                if retry > 3.:
                    with patch.object(Path, "unlink", locked):
                        reader.poll(13.5, wall_ms=wall+3500)
                reader.poll(10.+retry, wall_ms=wall+round(1000*retry))
                self.assertFalse(old.exists())
                after = max(4., retry)
                self.assertIsNone(reader.pose(10.+after))
                mark(round(1000*after)+600, "a", 4, "thinking")
                reader.poll(10.+after+.6, wall_ms=wall+round(1000*after)+600)
                self.assertEqual(reader.pose(10.+after+.6)[0], "thinking")

    def test_result_takes_a_short_turn_then_the_other_session_returns_between_polls(self):
        for first, second in (("a", "b"), ("b", "a")):
            for end in ("failed", "done"):
                with self.subTest(first=first, end=end):
                    reader, wall, mark = self.make_reader()
                    mark(2, first, 1, "thinking")
                    mark(10, second, 1, end)
                    reader.poll(5., wall_ms=wall+100)
                    self.assertEqual(reader.pose(5.)[0], "happy" if end == "done" else "failed")
                    self.assertEqual(reader.pose(8.1)[0], "thinking")
                    self.assertIsNone(reader.pose(905.1))

    def test_brief_reply_survives_a_tool_start_and_failure_can_interrupt_it(self):
        reader, wall, mark = self.make_reader()
        mark(10, "a", 1, "talking")
        mark(10, "a", 2, "thinking")
        mark(10, "a", 3, "done")
        reader.poll(10., wall_ms=wall+10)
        self.assertEqual(reader.pose(10.8)[0], "talking")
        self.assertEqual(reader.pose(10.95)[0], "happy")
        mark(1210, "a", 4, "talking")
        reader.poll(11.2, wall_ms=wall+1210)
        self.assertEqual(reader.pose(11.2)[0], "talking")
        mark(1610, "a", 5, "failed")
        reader.poll(11.6, wall_ms=wall+1610)
        self.assertEqual(reader.pose(11.6)[0], "failed")

    def test_duplicate_does_not_extend_a_terminal_or_interrupt_a_newer_failure(self):
        reader, wall, mark = self.make_reader()
        mark(30, "a", 1, "done")
        mark(30, "b", 1, "failed")
        reader.poll(2., wall_ms=wall+80)
        self.assertEqual(reader.pose(2.)[0], "failed")
        mark(30, "a", 1, "done")
        reader.poll(4.9, wall_ms=wall+2980)
        self.assertEqual(reader.pose(4.9)[0], "failed")
        self.assertIsNone(reader.pose(5.1))

    def test_short_reply_and_result_both_begin_after_the_same_work_nap(self):
        reader, wall, mark = self.make_reader()
        mark(12, "a", 1, "talking")
        reader.poll(100., wall_ms=wall+50, result_delay=8.)
        mark(1050, "a", 2, "thinking")
        mark(1060, "a", 3, "done")
        reader.poll(101., wall_ms=wall+1080, result_delay=7.)
        self.assertIsNone(reader.pose(107.9))
        self.assertEqual(reader.pose(108.1)[0], "talking")
        self.assertEqual(reader.pose(109.)[0], "happy")
        self.assertIsNone(reader.pose(111.1))

    def test_failure_overrides_a_queued_reply_and_is_never_delayed_indefinitely(self):
        reader, wall, mark = self.make_reader()
        mark(12, "a", 1, "talking")
        mark(20, "a", 2, "failed")
        reader.poll(1., wall_ms=wall+30, result_delay=800.)
        self.assertIsNone(reader.pose(8.9))
        self.assertEqual(reader.pose(9.)[0], "failed")
        self.assertIsNone(reader.pose(12.1))

    def test_a_revised_work_deadline_moves_both_intervals_before_the_next_file_poll(self):
        reader, wall, mark = self.make_reader()
        mark(10, "a", 1, "talking")
        mark(20, "a", 2, "done")
        reader.poll(1., wall_ms=wall+30, result_delay=8.)
        reader.poll(1.1, wall_ms=wall+130, result_delay=0.)
        self.assertEqual(reader.pose(1.1), ("talking", 0))
        self.assertEqual(reader.pose(2.1)[0], "happy")
        # Once visible, a later gesture must not requeue a spent result.
        reader.poll(3., wall_ms=wall+2030, result_delay=8.)
        self.assertEqual(reader.pose(3.)[0], "happy")
        self.assertIsNone(reader.pose(4.2))

    def test_a_longer_work_action_cannot_extend_the_original_eight_second_limit(self):
        reader, wall, mark = self.make_reader()
        mark(10, "a", 1, "done")
        reader.poll(1., wall_ms=wall+10, result_delay=2.)
        reader.poll(2., wall_ms=wall+1010, result_delay=8.)
        reader.poll(8., wall_ms=wall+7010, result_delay=8.)
        self.assertIsNone(reader.pose(8.9))
        self.assertEqual(reader.pose(9.), ("happy", 0))
        self.assertFalse(reader.pending(12.1))

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell task feedback bridge")
    def test_cli_pipeline_preserves_output_and_reports_a_short_reply_before_done(self):
        source = Path(__file__).resolve().parents[1]
        payload = [
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "sample text"}},
            {"type": "turn.completed"},
        ]
        lines = [json.dumps(e, separators=(",", ":")) for e in payload]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}):
            guard = DesktopInstance()
            self.assertTrue(guard.acquire())
            try:
                reader = TaskFeedback(guard.path.parent)
                env = {**os.environ, "LULU_TEST_SINK": str(source / "tools/Show-LuluTask.ps1")}
                ps = Path(env["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command",
                    "$events = [Console]::In.ReadToEnd() -split '[\\r\\n]+'; "
                    "$events | Where-Object { $_ } | & $env:LULU_TEST_SINK"],
                    input="\n".join(lines), text=True, capture_output=True, env=env, timeout=12)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), lines)
                self.assertEqual(len(list(reader.inbox.iterdir())), 3)
                self.assertTrue(all(p.stat().st_size == 0 for p in reader.inbox.iterdir()))
                reader.poll(5)
                self.assertEqual(reader.pose(5)[0], "talking")
                self.assertEqual(reader.pose(6.2)[0], "happy")
                self.assertIsNone(reader.pose(9))
                interrupted = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command",
                    "[Console]::In.ReadToEnd() | & $env:LULU_TEST_SINK"],
                    input=lines[0], text=True, capture_output=True, env=env, timeout=12)
                self.assertEqual(interrupted.returncode, 0, interrupted.stderr)
                self.assertEqual(interrupted.stdout.splitlines(), [lines[0]])
                reader.poll(11)
                self.assertEqual(reader.pose(11)[0], "failed")
            finally:
                guard.close()

    def test_stale_and_concurrent_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            ms = int(time.time() * 1000)
            reader = TaskFeedback(Path(folder), started_ms=ms)
            def mark(stamp, session, seq, phase):
                (reader.inbox / f"{stamp:013}-{session * 32}-{seq:08}-{phase}.evt").touch()
            mark(ms-1, "a", 1, "talking")
            reader.poll(1, wall_ms=ms)
            self.assertIsNone(reader.pose(1))
            mark(ms, "a", 2, "thinking")
            mark(ms, "b", 1, "thinking")
            reader.poll(2, wall_ms=ms)
            self.assertEqual(reader.pose(2)[0], "thinking")
            mark(ms+900, "b", 2, "failed")
            reader.poll(3, wall_ms=ms+900)
            self.assertEqual(reader.pose(3)[0], "failed")
            reader.poll(7, wall_ms=ms+4900)
            self.assertEqual(reader.pose(7)[0], "thinking")

    def test_preview_inherits_reminders_only_before_its_first_save(self):
        with tempfile.TemporaryDirectory() as folder:
            official = Path(folder) / "LuluPet" / "settings.json"
            preview = Path(folder) / PROFILE_DIRECTORY / "settings.json"
            old = Preferences(quiet_mode=True, life_reminders=ReminderOptions(water_minutes=46, toilet_minutes=59))
            save_preferences(official, old)
            original = official.read_bytes()
            seed_preview_profile(preview)
            self.assertEqual(load_preferences(preview), old)
            save_preferences(preview, Preferences())
            seed_preview_profile(preview)
            self.assertEqual(load_preferences(preview), Preferences())
            self.assertEqual(official.read_bytes(), original)
