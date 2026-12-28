import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lulu_pet.movement import Point
from lulu_pet.preferences import Preferences, PreferencesError, load_preferences, save_preferences


class PreferencesTests(unittest.TestCase):
    def test_missing_file_uses_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_preferences(Path(folder) / "missing.json"), Preferences())

    def test_position_and_modes_round_trip_without_a_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "LuluPet" / "settings.json"
            preferences = Preferences(position=Point(300, 200), chase_enabled=False, quiet_mode=True)
            save_preferences(path, preferences)
            self.assertEqual(load_preferences(path), preferences)
            self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_invalid_types_are_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            for payload in (
                {"version": 1, "position": [True, 3], "chase_enabled": True, "quiet_mode": False},
                {"version": 1, "position": [3, 4], "chase_enabled": "false", "quiet_mode": False},
                {"version": 9},
            ):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(PreferencesError):
                    load_preferences(path)

    def test_failed_replace_preserves_previous_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_preferences(path, Preferences(position=Point(30, 40)))
            before = path.read_bytes()
            with patch("lulu_pet.preferences.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    save_preferences(path, Preferences(position=Point(50, 60)))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_writing_never_replaces_an_unreadable_or_newer_document(self):
        samples = (b'{"version":3,', b'{"version":4,"future":true}', b'\xff\x00',
                   b'{"version":3,"size_percent":false}', b" "*65536+b"{}",
                   b'{"version":3,"unused":'+b"["*2000+b"]"*2000+b"}",
                   b'{"version":3,"reminder_state":{"water_due":'+b'9'*500+b'}}')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"settings.json"
            for raw in samples:
                with self.subTest(sample=raw[:36]):
                    path.write_bytes(raw)
                    with self.assertRaises(PreferencesError):
                        load_preferences(path)
                    with self.assertRaises(PreferencesError):
                        save_preferences(path, Preferences())
                    self.assertEqual(path.read_bytes(), raw)
                    self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
