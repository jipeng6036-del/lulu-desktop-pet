import os
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from lulu_pet.pet_window import PetWindow, run_app
from lulu_pet.frame_pacing import InteractionTimer
import test_work_touch_preview as touch_preview


class PlaybackCacheTests(unittest.TestCase):
    setUp = touch_preview.WorkTouchPreviewTests.setUp

    def test_interaction_atlases_are_ready_and_survive_other_actions(self):
        library = self.pet.animator.clips
        names = ("touch-relax-enter", "touch-relax-hold", "touch-relax-exit",
                 "touch-nuzzle", "lift-enter", "lift-loop", "land")
        for name in ("feed-open", "dance-cheer", "rest-look"):
            self.assertIsNotNone(library.frame(name, 0))
        with patch("lulu_pet.clip_library.Image.open", wraps=Image.open) as opened:
            for name in names:
                with self.subTest(clip=name):
                    self.assertEqual(library.frame(name, 0).info["lulu_frame"], (name, 0))
            self.assertEqual(opened.call_count, 0, "An interaction must not decode an atlas on demand")
        self.assertLessEqual(len(library.cache), 2)


class PresentationPacingTests(unittest.TestCase):
    def test_normal_entry_uses_one_precise_clock_for_frame_selection_and_callbacks(self):
        # run_app enables per-monitor DPI for the entire Windows process.
        # Exercise the real entry point without changing later Tk fixtures.
        if sys.platform == "win32" and __name__ != "__main__":
            result = subprocess.run(
                [sys.executable, "-B", __file__, f"{type(self).__name__}.{self._testMethodName}"],
                env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
                capture_output=True, text=True, errors="replace", timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Ran 1 test", result.stderr)
            return
        clocks = []

        def mount(*args, **kwargs):
            window = PetWindow(*args, **kwargs)
            clocks.append((window._now, window.life._clock))
            return window

        with (patch("lulu_pet.pet_window.PetWindow", side_effect=mount),
              patch("lulu_pet.tray_bridge.TrayBridge.start")):
            self.assertEqual(run_app(touch_preview.ASSETS, smoke_ms=40), 0)

        self.assertEqual(clocks, [(time.perf_counter, time.perf_counter)])

    def test_timer_request_and_release_are_balanced(self):
        api = Mock()
        api.timeBeginPeriod.return_value = 0
        with patch("lulu_pet.frame_pacing._load_winmm", return_value=api):
            timer = InteractionTimer()
        timer.set_active(True)
        timer.set_active(True)
        timer.set_active(False)
        timer.set_active(False)
        api.timeBeginPeriod.assert_called_once_with(1)
        api.timeEndPeriod.assert_called_once_with(1)
        self.assertFalse(timer.active)

    def test_timer_failure_falls_back_without_repeated_requests(self):
        api = Mock()
        api.timeBeginPeriod.return_value = 97
        with patch("lulu_pet.frame_pacing._load_winmm", return_value=api):
            timer = InteractionTimer()
        timer.set_active(True)
        timer.set_active(True)
        timer.set_active(False)
        api.timeBeginPeriod.assert_called_once_with(1)
        api.timeEndPeriod.assert_not_called()
        self.assertFalse(timer.active)

    def test_skips_elapsed_slots_without_one_millisecond_catch_up(self):
        window = SimpleNamespace(presentation_deadline=1.0, root=Mock(), _queue_frame=Mock())
        with patch("lulu_pet.pet_window.time.perf_counter", return_value=1.05):
            PetWindow._schedule_frame(window)
        self.assertAlmostEqual(window.presentation_deadline, 1 + 2 / 30)
        window.root.after.assert_called_once_with(17, window._queue_frame)

    def test_expired_frame_timer_yields_to_pending_tk_paint(self):
        window = SimpleNamespace(root=Mock(), _advance_frame=Mock())
        PetWindow._queue_frame(window)
        window.root.after_idle.assert_called_once_with(window._advance_frame)
        self.assertEqual(window.frame_job, window.root.after_idle.return_value)


class PresentationWindowPacingTests(unittest.TestCase):
    setUp = touch_preview.WorkTouchPreviewTests.setUp

    def test_arms_single_next_frame_before_rendering(self):
        window = self.pet
        order = Mock()
        with (patch.object(window, "_schedule_frame", order.schedule),
              patch.object(window, "_show_current_frame", order.paint)):
            window._advance_frame()
        self.assertEqual([step[0] for step in order.mock_calls], ["schedule", "paint"])


if __name__ == "__main__":
    unittest.main()
