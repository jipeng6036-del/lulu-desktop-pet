from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from lulu_pet.movement import Point
from lulu_pet.preferences import Preferences, PreferencesError, load_preferences, save_preferences


class NestPreferencesTests(unittest.TestCase):
    def test_nest_round_trip_keeps_home_and_creates_recoverable_v3_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            original = b'{"version":3,"position":[300,400],"work_mode":true}'
            path.write_bytes(original)
            old = load_preferences(path)
            value = replace(old, nest_position=Point(100, 200), nest_enabled=True)
            save_preferences(path, value)
            self.assertEqual(load_preferences(path), value)
            self.assertEqual(path.with_name("settings.v3-backup.json").read_bytes(), original)
            self.assertEqual(value.position, Point(300, 400))
            self.assertTrue(value.work_mode)
            self.assertEqual(json.loads(path.read_text())["version"], 3)

    def test_nest_defaults_off_and_rejects_invalid_types(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            self.assertFalse(load_preferences(path).nest_enabled)
            for values in ({"nest_enabled": "true"}, {"nest_position": [True, 5]}, {"nest_position": [1]},
                           {"nest_source_percent": False}, {"nest_source_percent": 59},
                           {"nest_source_percent": 141}, {"nest_source_percent": 100.0},
                           {"nest_work_area": "1,2,3,4"}, {"nest_work_area": [100, 200]},
                           {"nest_work_area": [0, 0, True, 600]}, {"nest_work_area": [0, 0, 0, 800]},
                           {"nest_work_area": [0, 0, 640, -1]}, {"nest_work_area": [1_000_001, 0, 50, 20]}):
                path.write_text(json.dumps({"version": 3, **values}))
                with self.assertRaises(PreferencesError):
                    load_preferences(path)
                invalid = path.read_bytes()
                with self.assertRaises(PreferencesError):
                    save_preferences(path, Preferences())
                self.assertEqual(path.read_bytes(), invalid)
