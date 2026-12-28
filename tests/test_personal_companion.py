from dataclasses import replace
from datetime import date
from pathlib import Path
import random
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.action_director import ActionDirector
from lulu_pet.bond import Bond
from lulu_pet.companion import Action, begin
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import Preferences, load_preferences, save_preferences


class PersonalCompanionTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def tick(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)

    def test_dance_invitation_needs_click_and_drag_never_accepts_it(self):
        self.window.companion = begin(self.window.companion, Action.INVITE_DANCE, 100)
        self.tick(101)
        self.assertIsNone(self.window.dance_session)
        press = self.event(112, 150)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.1):
            self.window._on_press(press)
            self.window._on_release(press)
        self.assertIsNotNone(self.window.dance_session)
        self.window._stop_dance(102)
        self.window.companion = begin(self.window.companion, Action.INVITE_DANCE, 103)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104):
            self.window._on_press(press)
            moved = self.event(170, 150)
            self.window._on_drag(moved)
            self.window._on_release(moved)
        self.assertIsNone(self.window.dance_session)

    def test_only_completed_dance_earns_preference(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._play_from_menu(Action.DANCE)
        self.window._stop_dance(102)
        self.assertEqual(self.window.bond.dances, 0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110):
            self.window._play_from_menu(Action.DANCE)
        self.window._sync_dance(118)
        self.window._sync_dance(119)
        self.assertEqual(self.window.bond.dances, 1)

    def test_work_preference_requires_five_active_minutes_and_is_awarded_once(self):
        self.window.work_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._toggle_work()
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.tick(399)
        self.assertEqual(self.window.bond.work_sessions, 0)
        self.window._shift_action_clock(100)
        self.tick(499)
        self.assertEqual(self.window.bond.work_sessions, 0)
        self.tick(501)
        self.tick(900)
        self.assertEqual(self.window.bond.work_sessions, 1)

    def test_saving_merges_all_counts_and_keeps_latest_greeting_day(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_preferences(path, Preferences(bond=Bond(dances=8, work_sessions=7), last_greeting_day="2026-10-20"))
            self.window.settings_path = path
            self.window.last_greeting_day = "2026-10-19"
            self.window.bond = Bond(pets=12)
            self.window._persist_preferences()
            stored = load_preferences(path)
            self.assertEqual(stored.bond, Bond(pets=12, dances=8, work_sessions=7))
            self.assertEqual(stored.last_greeting_day, "2026-10-20")
            self.window.settings_path = None


class DailyGreetingTests(unittest.TestCase):
    def open_once(self, path, day):
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()  # Deliver the initial theme change before this short-lived Tk is destroyed.
        with patch("lulu_pet.pet_window.date") as calendar:
            calendar.today.return_value = day
            window = PetWindow(root, desktop_tests.ASSETS, settings_path=path)
        try:
            return window.companion.action, window.companion.after
        finally:
            window.close()

    def test_daily_greeting_matches_preference_and_does_not_repeat_on_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_preferences(path, Preferences(bond=Bond(dances=8)))
            first, after = self.open_once(path, date(2026, 10, 19))
            self.assertIn(first, {Action.GREET, Action.WAVE, Action.NOD})
            self.assertEqual(after, (Action.INVITE_DANCE,))
            self.assertEqual(self.open_once(path, date(2026, 10, 19))[0], Action.NONE)
            self.assertEqual(self.open_once(path, date(2026, 10, 18))[0], Action.NONE)
            self.assertNotEqual(self.open_once(path, date(2026, 10, 20))[0], Action.NONE)
            self.assertEqual(load_preferences(path).bond.dances, 8)

    def test_quiet_work_and_quiet_frequency_do_not_consume_daily_greeting(self):
        with tempfile.TemporaryDirectory() as folder:
            for mode in (dict(quiet_mode=True), dict(work_mode=True), dict(interaction_frequency="quiet")):
                path = Path(folder) / "settings.json"
                save_preferences(path, Preferences(bond=Bond(pets=8), **mode))
                self.assertEqual(self.open_once(path, date(2026, 10, 19))[0], Action.NONE)
                self.assertIsNone(load_preferences(path).last_greeting_day)

    def test_preferred_stories_never_start_full_dance_or_override_work(self):
        director = ActionDirector(desktop_tests.ASSETS, rng=random.Random(2))
        seen = {director.choose("story", i * 200, "dance") for i in range(80)}
        self.assertIn(Action.INVITE_DANCE, seen)
        self.assertNotIn(Action.DANCE, seen)
        for i in range(20):
            self.assertIn(director.choose("story", i * 200, "work"), {Action.WORK_BREATHE, Action.WORK_STRETCH})
