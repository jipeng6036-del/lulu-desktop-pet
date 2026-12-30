from dataclasses import replace
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, begin
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.ground_game import GroundPhase
from lulu_pet.ground_geometry import ground_anchor, cushion_origin
from lulu_pet.movement import Point
from lulu_pet.preferences import Preferences, load_preferences, save_preferences


class GroundWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def tick(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._advance_fetch(now, 1 / 30)
            self.window._show_current_frame()
        self.root.update_idletasks()

    def wait_for_pass(self, game, now):
        for frame in range(1, 361):
            at = now+frame/30
            self.window._advance_fetch(at, 1/30)
            if game.phase == GroundPhase.WAIT:
                self.root.update_idletasks()
                return at
        self.fail(f"Pass did not stop for input, phase was {game.phase}")

    def send_pet_key(self, vk, *, repeat=False, release=False, extended=False):
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        frame = wintypes.HWND(self.root.winfo_id())
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(frame, ctypes.byref(pid))
        self.assertEqual(pid.value, os.getpid())
        flags = 1 | (user.MapVirtualKeyW(vk, 0) << 16)
        if extended:
            flags |= 1 << 24
        if release or repeat:
            flags |= 1 << 30
        if release:
            flags |= 1 << 31
        self.assertTrue(user.PostMessageW(frame, 0x101 if release else 0x100, vk, flags))
        self.root.update()

    @unittest.skipUnless(os.name == "nt", "Windows native repeat flag")
    def test_native_return_guards_do_not_release_the_other_enter_key(self):
        w = self.window
        w.label.focus_force()
        self.root.update()
        actions = []
        with patch.object(w.game_keys, "command", new=lambda key: actions.append(key) or True):
            for keypad in (False, True):
                with self.subTest(keypad=keypad):
                    actions.clear()
                    w.game_keys.begin_game()
                    self.send_pet_key(13, extended=not keypad, release=True)
                    self.send_pet_key(13, extended=keypad, repeat=True)
                    self.assertEqual(actions, [])
                    self.send_pet_key(13, extended=keypad)
                    self.send_pet_key(13, extended=not keypad)
                    self.assertEqual(actions, ["Return", "Return"])
                    self.send_pet_key(13, extended=not keypad, release=True)
                    self.send_pet_key(13, extended=keypad, repeat=True)
                    self.assertEqual(len(actions), 2)
                    self.send_pet_key(13, extended=keypad, release=True)
                    self.send_pet_key(13, extended=keypad)
                    self.send_pet_key(13, extended=keypad, release=True)
                    self.assertEqual(len(actions), 3)

    @unittest.skipUnless(os.name == "nt", "Windows native repeat flag")
    def test_menu_confirmation_does_not_launch_the_first_orange_on_repeat(self):
        w = self.window
        now = 100.
        with patch("time.monotonic", side_effect=lambda: now):
            w.label.focus_force()
            self.root.update()
            w._menu_shortcut(None)
            for key in ("Down", "Right", "space"):
                w.menu._key(SimpleNamespace(keysym=key))
                self.root.update()
            game = w.fetch_game
            self.assertTrue(w.game_keys.focused())
            self.assertEqual(game.mode, "fetch")
            now += 1.3
            w._advance_fetch(now, 1/30)
            self.assertEqual(game.phase, FetchPhase.READY)
            self.send_pet_key(32, repeat=True)
            self.assertEqual(game.phase, FetchPhase.READY)
            self.send_pet_key(32, release=True)
            self.send_pet_key(32)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.send_pet_key(32, release=True)

    @unittest.skipUnless(os.name == "nt", "Windows native repeat flag")
    def test_pass_ignores_a_held_space_repeat_across_focus_changes(self):
        w = self.window
        other = tk.Toplevel(self.root)
        field = tk.Entry(other)
        field.pack()
        now = 100.
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch("pass")
            game = w.fetch_game
            w.label.focus_force()
            self.root.update()
            self.send_pet_key(32)
            self.assertIn("space", w.game_keys.held)
            field.focus_force()
            self.root.update()
            self.assertFalse(w.game_keys.focused())
            now = self.wait_for_pass(game, now)
            w.label.focus_force()
            self.root.update()
            self.send_pet_key(32, repeat=True)
            self.assertEqual(game.phase, GroundPhase.WAIT)
            self.send_pet_key(32, release=True)
            self.send_pet_key(32)
            self.assertEqual(game.phase, GroundPhase.BACK)
            self.send_pet_key(32, release=True)
        other.destroy()

    @unittest.skipUnless(os.name == "nt", "Windows native repeat flag")
    def test_released_elsewhere_allows_fresh_actions_and_arrows_still_repeat(self):
        w = self.window
        editor = tk.Toplevel(self.root)
        field = tk.Entry(editor)
        field.pack()
        actions = []
        with patch.object(w.game_keys, "command", side_effect=lambda key: actions.append(key) or True):
            for key, code in (("space", 32), ("Return", 13)):
                w.label.focus_force()
                self.root.update()
                actions.clear()
                self.send_pet_key(code)
                field.focus_force()
                self.root.update()
                field.event_generate("<KeyPress-space>")
                field.event_generate("<KeyRelease-space>")
                self.assertEqual(actions, [key])
                w.label.focus_force()
                self.root.update()
                self.send_pet_key(code, repeat=True)
                self.assertEqual(actions, [key])
                self.send_pet_key(code)
                self.assertEqual(actions, [key, key])
                self.send_pet_key(code, release=True)
            actions.clear()
            self.send_pet_key(37)
            self.send_pet_key(37, repeat=True)
            self.send_pet_key(37, release=True)
            self.assertEqual(actions, ["Left", "Left"])
        self.assertEqual(field.get(), "  ")
        editor.destroy()

    def test_space_returns_each_pass_once_and_early_holds_do_not_play_the_next_round(self):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch("pass")
            w.label.focus_force()
            self.root.update()
            game, toy = w.fetch_game, w.toy_window
            w.label.event_generate("<KeyPress-space>")
            for i in range(3):
                now = self.wait_for_pass(game, now)
                self.assertEqual(game.round_index, i)
                self.assertIn("空格", w.game_card.key[1])
                self.assertIn(f"{i+1}/3", w.game_card.key[0])
                w.label.event_generate("<KeyPress-space>")
                self.assertEqual(game.phase, GroundPhase.WAIT)
                w.label.event_generate("<KeyRelease-space>")
                w.label.event_generate("<Control-space>")
                self.assertEqual(game.phase, GroundPhase.WAIT)
                # Releasing Ctrl leaves Space physically down. Only the
                # next independent Space press may send the orange back.
                w.label.event_generate("<KeyPress-space>")
                self.assertEqual(game.phase, GroundPhase.WAIT)
                w.label.event_generate("<KeyRelease-space>")
                w.label.event_generate("<KeyPress-space>")
                self.assertEqual(game.phase, GroundPhase.BACK)
                self.assertIsNone(w.game_card)
                self.assertIs(w.toy_window, toy)
                self.assertEqual(len(game.space.bodies), 1)
            w.label.event_generate("<KeyRelease-space>")
            for _ in range(360):
                now += 1/30
                w._advance_fetch(now, 1/30)
                if not game.active:
                    break
            self.assertEqual(game.round_index, 3)
            self.assertFalse(game.active)
            self.assertIsNone(w.fetch_game)
            self.assertIsNone(w.game_card)
            self.assertEqual(w.bond.games, 3)

    def check_late_pass(self, using_key):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch("pass")
            game = w.fetch_game
            now = self.wait_for_pass(game, now)+8.01
            if using_key:
                w.label.focus_force()
                self.root.update()
                w.label.event_generate("<KeyPress-space>")
                w.label.event_generate("<KeyRelease-space>")
            else:
                w._grab_toy(game.ball_position)
            self.assertEqual(game.phase, GroundPhase.RETIRE)
            self.assertEqual(game.opacity, 1.0)
            self.assertEqual(game.round_index, 0)
            self.assertIsNone(w.game_card)

    def test_a_late_key_cannot_revive_a_timed_out_pass(self):
        self.check_late_pass(True)

    def test_a_late_click_cannot_revive_a_timed_out_pass(self):
        self.check_late_pass(False)

    def test_fetch_hint_does_not_age_on_focus_changes_during_pause(self):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch()
            w.paused_var.set(True)
            w._toggle_paused()
            card = w.game_card
            self.assertIsNotNone(card)
            now += 30
            w._refresh_game_hints()
            self.assertIs(w.game_card, card)
            w.paused_var.set(False)
            w._toggle_paused()
            self.assertIs(w.game_card, card)

    def test_holding_space_during_pause_never_plays_the_resumed_turn(self):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch("pass")
            w.label.focus_force()
            self.root.update()
            game = w.fetch_game
            now = self.wait_for_pass(game, now)
            w.paused_var.set(True)
            w._toggle_paused()
            self.assertIn("暂停", w.game_card.key[1])
            self.assertNotIn("空格", w.game_card.key[1])
            w.label.event_generate("<KeyPress-space>")
            now += 90
            self.assertEqual(game.phase, GroundPhase.WAIT)
            w.paused_var.set(False)
            w._toggle_paused()
            self.assertIn("空格", w.game_card.key[1])
            w.label.event_generate("<KeyPress-space>")
            self.assertEqual(game.phase, GroundPhase.WAIT)
            w.label.event_generate("<KeyRelease-space>")
            w.label.event_generate("<KeyPress-space>")
            w.label.event_generate("<KeyRelease-space>")
            self.assertEqual(game.phase, GroundPhase.BACK)
            self.assertIsNone(w.game_card)

    def test_pass_does_not_capture_keys_from_an_editor_and_can_regain_focus(self):
        w = self.window
        now = 100
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_fetch("pass")
            game = w.fetch_game
            now = self.wait_for_pass(game, now)
            other = tk.Toplevel(self.root)
            field = tk.Entry(other)
            field.pack()
            self.root.update()
            try:
                field.focus_force()
                self.root.update()
                self.assertNotIn("空格", w.game_card.key[1])
                field.event_generate("<KeyPress-space>")
                field.event_generate("<KeyRelease-space>")
                self.assertEqual(field.get(), " ")
                self.assertEqual(game.phase, GroundPhase.WAIT)
                x, y = w.label.winfo_width()//2, w.label.winfo_height()//2
                w.label.event_generate("<ButtonPress-1>", x=x, y=y)
                w.label.event_generate("<ButtonRelease-1>", x=x, y=y)
                self.root.update()
                self.assertTrue(w.game_keys.focused())
                self.assertIs(w.fetch_game, game)
                self.assertIn("空格", w.game_card.key[1])
                self.assertIsNone(w.drag_offset)
                # Windows may activate the pet before delivering the press.
                w.label.event_generate("<ButtonPress-1>", x=x, y=y)
                w.label.event_generate("<ButtonRelease-1>", x=x, y=y)
                self.root.update()
                self.assertIs(w.fetch_game, game)
                w.label.event_generate("<KeyPress-space>")
                w.label.event_generate("<KeyRelease-space>")
                self.assertEqual(game.phase, GroundPhase.BACK)
            finally:
                other.destroy()

    def test_pass_uses_actual_toy_click_and_keeps_one_prop_during_repeated_requests(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch("pass")
        game, toy = self.window.fetch_game, self.window.toy_window
        for tick in range(400):
            now = 100 + tick / 30
            self.tick(now)
            if game.phase == GroundPhase.WAIT:
                break
        self.assertEqual(game.phase, GroundPhase.WAIT)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 0.01):
            self.window._start_fetch("pass")
            point = game.ball_position
            side = toy.image.width()
            toy._press(SimpleNamespace(x=side // 2, y=side // 2, x_root=point.x, y_root=point.y))
        self.assertEqual(game.phase, GroundPhase.BACK)
        self.assertIs(self.window.fetch_game, game)
        self.assertIs(self.window.toy_window, toy)
        self.assertIsNone(toy.label.grab_current())
        for tick in range(1, 250):
            self.tick(now + 0.01 + tick / 30)
            if game.round_index:
                break
        self.assertEqual(self.window.bond.games, 1)
        self.assertEqual(game.round_index, 1)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 10):
            self.window._pat_from_menu()
        self.assertIsNone(self.window.fetch_game)
        self.assertEqual(self.window.companion.action, Action.PET)
        self.assertTrue(toy.retiring)
        self.root.after(250, self.root.quit)
        self.root.mainloop()
        self.assertFalse(toy.visible)

    def test_pause_resume_keeps_contact_deadline_and_drag_cancels_without_teleport(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._start_fetch("roll")
        self.tick(100.6)
        game = self.window.fetch_game
        phase_at, point = game.phase_at, game.ball_position
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._toggle_paused()
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=200.7):
            self.window._toggle_paused()
        self.assertAlmostEqual(game.phase_at, phase_at + 100)
        self.assertEqual(game.ball_position, point)
        press = self.event(96, 80)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=201):
            self.window._on_press(press)
        moved = SimpleNamespace(x_root=press.x_root + 80, y_root=press.y_root + 20)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=201.1):
            self.window._on_drag(moved)
            self.window._on_release(moved)
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.label.grab_current())

    def test_nest_contact_follows_client_origin_scale_and_monitor_mapping(self):
        self.root.overrideredirect(False)
        self.root.update()
        self.window._set_nest()
        anchor = self.window.nest_anchor
        for percent in (60, 140, 100):
            self.window._apply_desktop_options(percent, "main", True, False)
            self.root.update_idletasks()
            self.assertEqual(self.window.nest_anchor, anchor)
            target = self.window._nest_target()
            offset = self.window._client_offset()
            contact = ground_anchor(target, self.window.render_scale, offset)
            mat = self.window.nest_window.window
            self.assertLessEqual(abs(mat.winfo_x() + round(80 * self.window.render_scale) - contact.x), 1)
            self.assertLessEqual(abs(mat.winfo_y() + round(12 * self.window.render_scale) - contact.y), 1)
        self.window._apply_desktop_options(100, "left", True, False)
        self.root.update_idletasks()
        self.assertLess(self.window.nest_anchor.x, 0)
        self.assertEqual(self.window.nest_display, "left")
        self.assertTrue(self.window.region.contains_window(self.window._nest_target(), 240, 260))


class FrequencyPreferencesTests(unittest.TestCase):
    def test_v31_migration_preserves_original_bytes_and_defaults_to_occasional(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            old = {"version": 3, "position": [40, 80], "work_mode": True,
                   "nest_position": [400, 300], "nest_enabled": True,
                   "bond": {"visits": 12, "pets": 5, "games": 8, "highfives": 3}}
            path.write_text(json.dumps(old), encoding="utf-8")
            original = path.read_bytes()
            settings = load_preferences(path)
            self.assertEqual(settings.interaction_frequency, "occasional")
            save_preferences(path, replace(settings, interaction_frequency="lively", nest_anchor=Point(496, 487)))
            new = load_preferences(path)
            self.assertEqual(new.bond, settings.bond)
            self.assertTrue(new.work_mode)
            self.assertEqual(new.position, settings.position)
            self.assertEqual(new.interaction_frequency, "lively")
            self.assertEqual(path.with_name("settings.before-v3.2-backup.json").read_bytes(), original)


class FrequencyWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown

    def test_frequency_changes_timing_not_manual_action_or_duration(self):
        for name, interval in (("quiet", 120), ("occasional", 45), ("lively", 20)):
            self.window.companion = begin(self.window.companion, Action.FEED, 100)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=101):
                self.window._change_frequency(name)
            self.assertEqual(self.window.companion.started_at, 100)
            self.assertEqual(self.window.companion.action, Action.FEED)
            self.assertEqual(self.window.companion.next_habit_at, 101 + interval)

    def test_quiet_mode_wins_and_work_mode_never_invites_a_game(self):
        self.window._change_frequency("lively")
        self.window.state = replace(self.window.state, quiet_mode=True, work_mode=True)
        self.window.companion = replace(self.window.companion, next_habit_at=0, next_story_at=0)
        self.window.work_buddy = replace(self.window.work_buddy, next_action_at=0)
        self.window.ambient_motion.look(97, 600, 500, "work", allowed=True, crown=False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.window.state = replace(self.window.state, quiet_mode=False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.assertIn(self.window.companion.action, {Action.IDLE_LOOK, Action.IDLE_DOZE})
        self.assertIsNone(self.window.fetch_game)
