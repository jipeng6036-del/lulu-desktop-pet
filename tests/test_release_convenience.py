from pathlib import Path
from types import SimpleNamespace
import tempfile
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.shortcut import create_shortcut
from lulu_pet.window_styles import TRANSPARENT
from lulu_pet.single_instance import DesktopInstance
from window_test_support import overlay_input_style


class ObservationTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown

    def test_refuses_without_recovery_and_restores_without_changing_preferences(self):
        window = self.window
        window._set_observation(True)
        self.assertFalse(window.observation)
        window.tray = SimpleNamespace(ready=True, drain=lambda: [], stop=lambda: None)
        preferences = window.preferences
        window._set_observation(True)
        self.assertTrue(overlay_input_style(self.root) & TRANSPARENT)
        self.assertTrue(window.observation)
        window._toggle_hidden()
        window._restore_interaction()
        self.assertFalse(window.hidden)
        self.assertFalse(window.observation)
        self.assertFalse(overlay_input_style(self.root) & TRANSPARENT)
        self.assertEqual(window.preferences, preferences)

    def test_tray_loss_and_duplicate_launch_both_recover(self):
        window = self.window
        window.tray = SimpleNamespace(ready=True, drain=lambda: [], stop=lambda: None)
        window._set_observation(True)
        window.tray.ready = False
        window._poll_tray()
        self.assertFalse(window.observation)
        with tempfile.TemporaryDirectory() as folder:
            window.instance_guard = DesktopInstance(Path(folder) / "run.lock")
            window.tray.ready = True
            window._set_observation(True)
            window._toggle_hidden()
            window.instance_guard.request_restore()
            window._poll_tray()
            self.assertFalse(window.observation)
            self.assertFalse(window.hidden)
        window.instance_guard = None

    def test_native_failure_rolls_back_and_does_not_claim_enabled(self):
        self.window.tray = SimpleNamespace(ready=True, drain=lambda: [], stop=lambda: None)
        attempts = []

        def fail_once(root, enabled):
            attempts.append(enabled)
            if len(attempts) == 1:
                raise OSError("denied")

        with patch("lulu_pet.window_styles.set_passthrough", new=fail_once):
            with self.assertLogs("lulu_pet.pet_window", level="ERROR"):
                self.window._set_observation(True)
        self.assertEqual(attempts, [True, False])
        self.assertFalse(self.window.observation)
        self.assertFalse(self.window.observation_var.get())


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "win32":
            self.enterContext(patch.dict(os.environ, {"SYSTEMROOT": os.sep}))
            self.enterContext(patch("lulu_pet.shortcut.subprocess.CREATE_NO_WINDOW", 0x08000000, create=True))

    def test_default_source_and_frozen_targets_and_timeout(self):
        response = SimpleNamespace(returncode=0, stdout=json.dumps({"path": "C:/temp/Lulu.lnk"}).encode())
        with patch("lulu_pet.shortcut.subprocess.run", return_value=response) as run:
            create_shortcut()
            self.assertTrue(run.call_args.kwargs["env"]["LULU_LINK_TARGET"].endswith("Start-Lulu.cmd"))
            with patch("lulu_pet.shortcut.sys.frozen", True, create=True):
                create_shortcut()
                self.assertEqual(Path(run.call_args.kwargs["env"]["LULU_LINK_TARGET"]),
                                 Path(sys.executable).resolve())
        with patch("lulu_pet.shortcut.subprocess.run", side_effect=subprocess.TimeoutExpired("powershell", 20)):
            with self.assertRaises(OSError):
                create_shortcut(Path(__file__))

    @unittest.skipUnless(sys.platform == "win32", "Windows Shell shortcut integration")
    def test_unicode_paths_idempotence_and_unrelated_shortcut_preserved(self):
        with tempfile.TemporaryDirectory(prefix="Lulu 中文 空格 ") as directory:
            folder = Path(directory)
            target = folder / "噜噜.exe"
            target.touch()
            existing = folder / "Lulu.lnk"
            existing.write_bytes(b"unrelated shortcut")
            # Use a valid unrelated link so COM can inspect its target.
            unrelated = folder / "Other.exe"
            unrelated.touch()
            existing.unlink()
            self.assertEqual(create_shortcut(unrelated, folder), existing)
            before = existing.read_bytes()
            result = create_shortcut(target, folder)
            self.assertEqual(result.name, "Lulu-2.lnk")
            self.assertEqual(create_shortcut(target, folder), result)
            self.assertEqual(existing.read_bytes(), before)

    def test_missing_target_and_process_failure_are_reported(self):
        with self.assertRaises(FileNotFoundError):
            create_shortcut(Path("does-not-exist.exe"))
        with patch("lulu_pet.shortcut.subprocess.run", return_value=SimpleNamespace(returncode=1)):
            with self.assertRaises(OSError):
                create_shortcut(Path(__file__))
