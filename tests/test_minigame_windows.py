import ctypes
from ctypes import wintypes
from dataclasses import replace
import sys
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import test_life_controller as reminder_tests
import test_orange_relay_window as orange_tests
from lulu_pet.displays import Rect
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.companion import Action, sleep
from lulu_pet.game_window import ACCENT, COMPLETE, MISSED, PANEL, TEXT, TRACK, GameCard, game_card_position
from lulu_pet.game_hints import roll_hint
from lulu_pet.minigames import RhythmGame, RhythmPhase
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.precision_roll import RollPhase
from lulu_pet.window_styles import NOACTIVATE, TRANSPARENT, NativeMouseState
from window_test_support import fail_call, overlay_input_style


class GamePlacementTests(unittest.TestCase):
    def test_prefer_above_then_use_a_free_side_on_a_short_display(self):
        work = Rect(-1200, -200, 1200, 720)
        actor = Rect(-750, 141, 300, 336)
        palm = RhythmGame.palm_bounds(actor)
        self.assertEqual(game_card_position(work, actor, 320, 200, (palm,)), Point(-760, -69))
        short = Rect(work.x, 120, work.width, 400)
        side = game_card_position(short, actor, 320, 200, (palm,))
        self.assertEqual(side, Point(actor.x-330, 209))
        self.assertEqual(short.clamp(side, 320, 200), side)

    def test_avoid_a_playable_target_even_when_it_is_outside_the_pet(self):
        work = Rect(-960, -80, 960, 720)
        actor = Rect(-660, 202, 250, 282)
        toy = Rect(-600, 104, 62, 62)
        position = game_card_position(work, actor, 300, 160, (toy,))
        # The default position above Lulu would cover the orange.
        self.assertLessEqual(position.x + 300, actor.x)
        self.assertEqual(work.clamp(position, 300, 160), position)


class MinigameWindowTests(unittest.TestCase):
    tearDown = orange_tests.OrangeRelayWindowTests.tearDown
    prepare = reminder_tests.LifeControllerTests.prepare
    tick = reminder_tests.LifeControllerTests.tick

    def setUp(self):
        orange_tests.OrangeRelayWindowTests.setUp(self)
        self.root.update()

    def open_game(self, label, now):
        menu = self.window.games_menu
        index = next(i for i in range(menu.index("end") + 1)
                     if menu.type(i) == "command" and menu.entrycget(i, "label") == label)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            menu.invoke(index)
        self.root.update_idletasks()

    def card_alpha(self, card):
        read = ctypes.WinDLL("user32").GetLayeredWindowAttributes
        read.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.COLORREF),
                         ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD)]
        read.restype = wintypes.BOOL
        value, flags = ctypes.c_ubyte(), wintypes.DWORD()
        hwnd = int(card.window.wm_frame(), 16)
        self.assertTrue(read(hwnd, None, ctypes.byref(value), ctypes.byref(flags)))
        self.assertTrue(flags.value & 2)
        return value.value

    @unittest.skipUnless(sys.platform == "win32", "Windows layered game cards")
    def test_first_paint_waits_for_both_labels_without_changing_game_card_input(self):
        self.window.label.focus_force()
        self.root.update()
        work, actor = Rect(0, 0, 1200, 850), Rect(560, 340, 192, 208)
        card = GameCard(self.root, work, actor, stable_layout=True)
        actions = []

        def check_mapping(_event):
            samples.append(self.card_alpha(card))

        samples = []
        card.heading.bind("<Map>", check_mapping, add="+")
        card.detail.bind("<Map>", check_mapping, add="+")
        buttons = (("结束", lambda: actions.append("end")),)
        try:
            card.progress(2, ())
            card.show("示范 · 2 拍", "先看亮条和掌心", buttons)
            self.root.update()
            self.assertEqual(samples, [0, 0])
            self.assertEqual(self.card_alpha(card), 255)
            for label in (card.heading, card.detail):
                self.assertTrue(label.winfo_viewable())
                self.assertGreater(label.winfo_width(), 1)
            for enabled in (True, False, True):
                card.show("轮到你", "按空格击拍", buttons if enabled else ())
                self.root.update()
                style = overlay_input_style(card.window)
                self.assertTrue(style & NOACTIVATE)
                self.assertEqual(bool(style & TRANSPARENT), not enabled)
                self.assertEqual(self.card_alpha(card), 255)
                self.assertIs(self.root.focus_get(), self.window.label)
            card.controls.winfo_children()[0].invoke()
            self.assertEqual(actions, ["end"])
        finally:
            card.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows layered game cards")
    def test_passive_hint_waits_for_owner_and_paints_before_showing(self):
        self.root.withdraw()
        card = GameCard(self.root, Rect(0, 0, 1200, 850), Rect(560, 340, 192, 208))
        samples = []
        card.detail.bind("<Map>", lambda _: samples.append(self.card_alpha(card)), add="+")
        hint = ("玩丢橘子", "拖动橘子甩出去，或按空格轻抛。")
        try:
            card.show(*hint)
            self.assertFalse(card.window.winfo_viewable())
            self.root.deiconify()
            self.root.update()
            card.show(*hint)
            self.root.update()
            self.assertEqual(samples, [0])
            self.assertEqual(self.card_alpha(card), 255)
            self.assertTrue(overlay_input_style(card.window) & TRANSPARENT)
            self.assertTrue(overlay_input_style(card.window) & NOACTIVATE)
        finally:
            card.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows layered game cards")
    def test_close_between_mapping_and_idle_cancels_first_paint(self):
        card = GameCard(self.root, Rect(0, 0, 1200, 850), Rect(560, 340, 192, 208), stable_layout=True)
        pending = []

        def close_early(_event):
            if card._reveal_job is not None:
                pending.append(card._reveal_job)
                card.close()

        for label in (card.heading, card.detail):
            label.bind("<Map>", close_early, add="+")
        card.show("示范 · 2 拍", "先看亮条和掌心")
        self.root.update()
        self.assertEqual(len(pending), 1)
        self.assertNotIn(pending[0], self.root.tk.call("after", "info"))
        self.assertFalse(card.window.winfo_exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows layered game cards")
    def test_reveal_failure_retires_the_round_and_allows_a_fresh_game(self):
        from lulu_pet.window_styles import set_card_visible
        w = self.window

        def fail_reveal(window, visible):
            if visible:
                raise OSError("display removed")
            set_card_visible(window, False)

        with patch("time.monotonic", return_value=100), self.assertLogs("lulu_pet", level="ERROR"), \
                patch("lulu_pet.game_window.set_card_visible", new=fail_reveal):
            w._begin_fetch(100, mode="rhythm")
            self.root.update()
            w._sync_minigames(100.1)
        self.assertIsNone(w.game_card)
        self.assertFalse(w.game_busy)
        w._begin_fetch(101, mode="rhythm")
        self.root.update()
        self.assertEqual(self.card_alpha(w.game_card), 255)

    def advance_game(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._sync_minigames(now)
            self.window._show_current_frame()
        self.root.update_idletasks()

    def palm_event(self, x=0.26, y=0.46):
        label = self.window.label
        return SimpleNamespace(x_root=label.winfo_rootx() + round(label.winfo_width() * x),
                               y_root=label.winfo_rooty() + round(label.winfo_height() * y))

    def press_palm(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._on_press(self.palm_event())

    def send_key(self, symbol, now, *, release=True, modifiers=0):
        with patch("time.monotonic", return_value=now):
            target = self.root.focus_get()
            target.event_generate(f"<KeyPress-{symbol}>", state=modifiers)
            if release:
                target.event_generate(f"<KeyRelease-{symbol}>", state=modifiers)
            self.root.update()

    def test_rhythm_uses_one_space_per_press_and_never_steals_focus(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100)
        w = self.window
        game = w.rhythm_game
        self.send_key("space", 100.5, release=False)
        self.advance_game(102)
        self.assertIn("空格", w.game_card.detail.cget("text"))
        self.send_key("space", 102.1)
        self.assertEqual(game.hits, 0)
        self.send_key("space", 102.3, modifiers=4)
        self.assertEqual(game.hits, 0)
        self.send_key("space", 102.4, release=False)
        self.send_key("space", 103.01)
        self.assertEqual(game.hits, 1)
        self.send_key("space", 103.06)
        self.assertEqual(game.phase, RhythmPhase.NEXT)
        self.assertIs(self.root.focus_get(), self.root)
        self.advance_game(104)
        self.advance_game(107)
        self.advance_game(115)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 115.1)
        self.assertEqual(game.phase, RhythmPhase.DEMO)
        self.assertFalse(game.retry_available)
        self.send_key("Escape", 115.3)
        self.assertFalse(w.game_busy)
        self.assertFalse(w.closed)

    def test_held_shortcuts_cannot_become_a_beat_or_retry_after_releasing_the_modifier(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        game = self.window.rhythm_game
        # A previous clean key-up has already retired the menu repeat guard.
        for key in ("space", "Return"):
            self.root.event_generate(f"<KeyRelease-{key}>")
        self.send_key("space", 103.1, modifiers=4, release=False)
        self.send_key("space", 103.2, release=False)
        self.send_key("space", 103.3)
        self.assertEqual(game.hits, 0)
        self.send_key("space", 103.4)
        self.assertEqual(game.hits, 1)
        self.advance_game(104.5)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 104.6, modifiers=1, release=False)
        self.send_key("Return", 104.7)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 104.8)
        self.assertEqual(game.phase, RhythmPhase.DEMO)
        self.assertFalse(game.retry_available)

    def test_keyboard_roll_and_result_restart_never_compete_with_an_active_drag(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        game, card = w.precision_game, w.game_card
        self.root.update()
        bounds = card.window.geometry()
        self.send_key("Up", 100.1)
        self.assertEqual(game.phase, RollPhase.AIM)
        self.assertIn("5%", card.detail.cget("text"))
        self.send_key("Down", 100.2)
        self.assertEqual(game.power, 0)
        self.send_key("space", 100.3)
        self.assertEqual(game.shots, 0)
        for index, steps in enumerate((13, 18, 15)):
            now = 101+4*index
            for _ in range(steps):
                self.send_key("Up", now)
            self.assertEqual(card.meter_key[0], "power")
            self.assertAlmostEqual(game.power, steps*.05)
            self.send_key("space", now+.1)
            self.assertEqual(game.shots, index+1)
            w._advance_precision(now+2)
            w._advance_precision(now+3.5)
            self.root.update()
            self.assertEqual(card.window.geometry(), bounds)
        self.assertEqual(game.score, 3)
        self.assertIn("回车", card.detail.cget("text"))
        self.send_key("Return", 113)
        self.assertIsNot(w.precision_game, game)
        with patch("time.monotonic", return_value=113.1):
            self.assertTrue(w._grab_precision(w.precision_game.ball_position))
        self.send_key("Up", 113.2)
        self.send_key("space", 113.3)
        self.assertEqual(w.precision_game.phase, RollPhase.AIM)
        self.assertEqual(w.precision_game.shots, 0)

    def test_switching_focus_pauses_keyboard_input_without_resetting_the_aim(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        for _ in range(9):
            self.send_key("Up", 100.1)
        game = w.precision_game
        before = game.ball_position
        other = tk.Toplevel(self.root)
        field = tk.Entry(other)
        field.pack()
        self.root.update()
        try:
            field.focus_force()
            self.root.update()
            self.assertIn("已保留", w.game_card.detail.cget("text"))
            self.send_key("Up", 101.1)
            self.send_key("space", 101.2)
            self.send_key("Return", 101.3)
            self.assertEqual(game.shots, 0)
            self.assertEqual(game.ball_position, before)
            self.assertIs(self.root.focus_get(), field)
            with patch("time.monotonic", return_value=101.5):
                x, y = w.label.winfo_width() // 2, w.label.winfo_height() // 2
                for _ in range(2):
                    w.label.event_generate("<ButtonPress-1>", x=x, y=y)
                    w.label.event_generate("<ButtonRelease-1>", x=x, y=y)
                self.root.update()
            self.assertIs(w.precision_game, game)
            self.assertIsNone(w.drag_offset)
            self.assertTrue(w.game_keys.focused())
            self.assertIn("45%", w.game_card.detail.cget("text"))
            self.assertIn("空格", w.game_card.detail.cget("text"))
            self.send_key("space", 102.2)
            self.assertEqual(game.shots, 1)
        finally:
            other.destroy()

    def test_moving_lulu_during_an_aim_still_takes_over_the_game(self):
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        event = self.palm_event(.5, .5)
        with patch("time.monotonic", return_value=100.1):
            w._on_press(event)
            self.assertIsNotNone(w.precision_game)
            self.assertIsNotNone(w.drag_offset)
            w._on_drag(SimpleNamespace(x_root=event.x_root+2, y_root=event.y_root))
            self.assertIsNotNone(w.precision_game)
            end = SimpleNamespace(x_root=event.x_root+48, y_root=event.y_root)
            w._on_drag(end)
            self.assertTrue(w.drag_active)
            self.assertFalse(w.game_busy)
            self.assertIsNone(w.game_card)
            w._on_release(end)
        self.assertIsNone(w.drag_offset)

    def test_precision_keys_do_not_fire_while_the_pet_is_held(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        for _ in range(10):
            self.send_key("Up", 100.1)
        game = w.precision_game
        power = game.power
        press = self.palm_event(.55, .68)
        with patch("time.monotonic", return_value=100.2):
            w._on_press(press)
        self.assertIsNotNone(w.drag_offset)
        self.send_key("Up", 100.3)
        self.send_key("space", 100.4, release=False)
        self.assertEqual((game.power, game.shots), (power, 0))
        with patch("time.monotonic", return_value=100.5):
            w._on_release(press)
        self.send_key("space", 100.6)
        self.assertEqual(game.shots, 0)
        self.send_key("space", 100.7)
        self.assertEqual(game.shots, 1)

    def test_settings_drafts_do_not_disable_keys_after_focusing_the_pet_again(self):
        w = self.window
        w._open_settings("reminders")
        panel = w.settings_window.reminders
        panel.water_minutes.set("42")
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子投篮 · 三投", 100)
        self.assertTrue(w._settings_visible())
        self.assertTrue(w.game_keys.focused())
        self.assertIn("方向键", w.game_card.detail.cget("text"))
        game = w.fetch_game
        self.send_key("Up", 100.1)
        self.assertTrue(game.basket_aim)
        position = game.ball_position
        panel.focus_input(panel.water_minutes)
        field = panel.inputs[str(panel.water_minutes)][1]
        field.focus_force()
        self.root.update()
        self.send_key("Up", 100.2)
        self.assertEqual(panel.water_minutes.get(), "43")
        self.assertEqual(game.ball_position, position)
        self.root.focus_force()
        self.root.update()
        self.send_key("space", 100.3)
        self.assertEqual(game.basket.shots, 1)
        self.assertTrue(w.settings_window.dirty)
        self.assertEqual(panel.water_minutes.get(), "43")

    def test_failed_card_construction_releases_the_window_and_allows_another_game(self):
        w = self.window
        for mode in ("basket", "rhythm", "precision"):
            with self.subTest(mode=mode):
                children = self.root.winfo_children()
                with self.assertLogs("lulu_pet.pet_window", level="ERROR"), patch(
                    "lulu_pet.game_window.forward_overlay_close", new=fail_call(tk.TclError, "display removed")
                ):
                    w._begin_fetch(100, mode=mode)
                self.assertFalse(w.game_busy)
                self.assertIsNone(w.game_card)
                self.assertEqual(self.root.winfo_children(), children)
        w._begin_fetch(101, mode="rhythm")
        self.assertIsNotNone(w.rhythm_game)
        self.assertIsNotNone(w.game_card)

    def test_failed_orange_hint_retires_the_game_without_interrupting_tk(self):
        w = self.window
        with patch("time.monotonic", return_value=100):
            w._start_fetch()
            with self.assertLogs("lulu_pet.pet_window", level="ERROR"), patch.object(
                GameCard, "show", new=fail_call(tk.TclError, "display removed")
            ):
                w._sync_orange_hint(100.1)
        self.root.update()
        self.assertIsNone(w.game_card)
        self.assertFalse(w.game_busy)
        self.assertFalse(w.toy_window.window.winfo_viewable())
        self.assertFalse(w.pending_fetch)

    def test_a_failed_hoop_does_not_leave_a_card_or_an_invisible_game(self):
        w = self.window
        for function in ("set_passthrough", "overlay_background"):
            with self.subTest(function=function):
                children = self.root.winfo_children()
                with self.assertLogs("lulu_pet.pet_window", level="ERROR"), \
                        patch("lulu_pet.game_window."+function, new=fail_call(tk.TclError, "display removed")):
                    w._begin_fetch(100, mode="basket")
                self.assertFalse(w.game_busy)
                self.assertIsNone(w.game_card)
                self.assertIsNone(w.hoop_window)
                self.assertEqual(self.root.winfo_children(), children)

    def test_click_restores_keys_when_the_active_window_has_lost_native_focus(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 focus queue")
        from ctypes import WinDLL, wintypes

        set_focus = WinDLL("user32", use_last_error=True).SetFocus
        set_focus.argtypes = [wintypes.HWND]
        set_focus.restype = wintypes.HWND
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子滚准 · 三球", 100)
        self.send_key("Up", 100.1)
        self.assertTrue(set_focus(None))
        self.root.update()
        self.assertIsNone(self.root.focus_get())
        self.advance_game(100.2)
        w = self.window
        self.assertIn("已保留 5%", w.game_card.detail.cget("text"))
        with patch("time.monotonic", return_value=100.3):
            event = self.palm_event(.5, .5)
            w._on_press(event)
            w._on_release(event)
            self.root.update()
        self.assertTrue(w.game_keys.focused())
        self.assertIn("↑", w.game_card.detail.cget("text"))
        self.send_key("Up", 100.4)
        self.assertAlmostEqual(w.precision_game.power, .10)

    def test_both_rhythm_inputs_refresh_the_prompt_at_phase_changes(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100)
        w = self.window
        for method in ("palm", "space"):
            with self.subTest(method=method):
                game, card = w.rhythm_game, w.game_card
                start = game.phase_at
                hit = self.press_palm if method == "palm" else lambda now: self.send_key("space", now)
                with patch.object(w, "_opaque_at", return_value=True):
                    hit(start + 1.85)
                    self.assertEqual(game.hits, 0)
                    self.assertIn("轮到你", card.heading.cget("text"))
                    hit(start + 2)
                    self.assertEqual(game.hits, 1)
                    hit(start + 3)
                self.assertEqual(game.phase, RhythmPhase.MISSED)
                self.assertIn("没跟上", card.heading.cget("text"))
                self.assertIsNotNone(card.replay_action)
                self.send_key("Return", start + 3.01)
                self.assertEqual(w.rhythm_game.phase, RhythmPhase.DEMO)

    def test_result_buttons_do_not_restart_after_their_deadline(self):
        for mode in ("precision", "basket", "retry", "rhythm"):
            with self.subTest(mode=mode):
                w = self.window
                if mode == "precision":
                    self.open_game("橘子滚准 · 三球", 100)
                    game = w.precision_game
                    game.phase, game.phase_at = RollPhase.RESULTS, 110
                    deadline = 110 + game.result_seconds
                elif mode == "basket":
                    self.open_game("橘子投篮 · 三投", 100)
                    w.basket_game.result_until = deadline = 122
                else:
                    self.open_game("节奏击掌", 100)
                    self.advance_game(102)
                    w.rhythm_game.retry_available = mode == "retry"
                    deadline = 110 + w.rhythm_game.panel_timeout
                self.advance_game(110)
                button = w.game_card.controls.winfo_children()[0]
                self.assertEqual(button.cget("text"), "再试一次" if mode == "retry" else "再来一局")
                with patch("time.monotonic", return_value=deadline):
                    button.invoke()
                try:
                    self.assertFalse(w.game_busy)
                    self.assertIsNone(w.game_card)
                finally:
                    w._cancel_fetch(restore=False)

    def test_precision_expires_even_when_the_menu_stops_the_motion_clock(self):
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        deadline = 100 + w.precision_game.input_seconds
        with patch.object(w.menu, "winfo_ismapped", return_value=True):
            self.advance_game(deadline)
        self.assertFalse(w.game_busy)
        self.assertFalse(w.precision_toy.visible)
        self.assertIsNone(w.game_card)

    def test_basket_deadline_closes_the_toy_and_card_between_motion_ticks(self):
        w = self.window
        for action in ("menu", "grab", "release", "lost"):
            with self.subTest(action=action):
                with patch("time.monotonic", return_value=100):
                    w._begin_fetch(100, mode="basket")
                game, basket = w.fetch_game, w.basket_game
                point = game.ball_position
                when = game.deadline
                if action in ("release", "lost"):
                    with patch("time.monotonic", return_value=101):
                        self.assertTrue(w._grab_toy(point))
                        w._drag_toy(Point(basket.hoop.x, basket.hoop.y - 60))
                    when = game.hold_deadline
                with patch("time.monotonic", return_value=when):
                    if action == "menu":
                        with patch.object(w.menu, "winfo_ismapped", return_value=True):
                            w._sync_minigames(when)
                    elif action == "grab":
                        self.assertFalse(w._grab_toy(point))
                    elif action == "lost":
                        w._abort_toy_drag()
                    else:
                        w._release_toy(Point(basket.hoop.x, basket.hoop.y - 60))
                try:
                    self.assertEqual(basket.shots, 0)
                    self.assertIsNone(w.fetch_game)
                    self.assertIsNone(w.basket_game)
                    self.assertIsNone(w.game_card)
                    self.assertFalse(w.toy_window.visible)
                finally:
                    w._cancel_fetch(restore=False)

    def test_return_does_not_resurrect_an_expired_rhythm_result(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100)
        self.advance_game(102)
        self.advance_game(110)
        self.assertEqual(self.window.rhythm_game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 120)
        self.assertIsNone(self.window.rhythm_game)
        self.assertIsNone(self.window.game_card)
        self.assertFalse(self.window.closed)

    def test_game_card_wraps_all_instructions_inside_a_narrow_high_dpi_work_area(self):
        scaling = self.root.tk.call("tk", "scaling")
        try:
            self.root.tk.call("tk", "scaling", 2*96/72)
            self.check_narrow_game_cards()
        finally:
            self.root.tk.call("tk", "scaling", scaling)

    def check_narrow_game_cards(self):
        for width in (300, 375, 450):
            with self.subTest(width=width):
                work = Rect(-width, 0, width, 740)
                actor = Rect(-width, 460, 200, 208)
                card = GameCard(self.root, work, actor, stable_layout=True)
                try:
                    bounds = None
                    for heading, detail, buttons in (
                            ("橘子投篮 · 第 1 / 3 投 · 0 球", "把橘子拖到篮圈上方。\n松手后下落入篮才得分。", (("结束", self.fail),)),
                            ("这一拍没跟上", "再看一次示范，或结束。\n回车再试一次，Esc 结束。",
                             (("再试一次", self.fail), ("结束", self.fail))),
                            ("轮到你 · 0 / 4 拍", "点掌心或按空格，跟上节拍。", (("结束", self.fail),))):
                        card.show(heading, detail, buttons)
                        self.root.update()
                        win = card.window
                        self.assertLessEqual(win.winfo_x()+win.winfo_width(), work.right)
                        self.assertGreaterEqual(win.winfo_x(), work.x)
                        end = card.controls.winfo_children()[-1]
                        current = win.geometry(), end.winfo_rootx(), end.winfo_rooty(), card.meter.winfo_rooty()
                        bounds = bounds or current
                        self.assertEqual(bounds, current)
                        for label in (card.heading, card.detail):
                            natural = tk.Label(self.root, text=label.cget("text"), font=label.cget("font"),
                                               wraplength=label.cget("wraplength"))
                            self.assertLessEqual(natural.winfo_reqheight(), label.winfo_height()+1)
                            self.assertLessEqual(natural.winfo_reqwidth(), label.winfo_width()+1)
                            natural.destroy()
                        for button in card.controls.winfo_children():
                            self.assertTrue(button.winfo_viewable())
                            self.assertLessEqual(button.winfo_reqwidth(), button.winfo_width()+1)
                finally:
                    card.close()

    def test_compact_basket_card_keeps_the_target_and_both_result_actions_available(self):
        scaling = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 2*96/72)
        work = Rect(-300, -80, 300, 440)
        target = Rect(-213, 107, 68, 68)
        card = GameCard(self.root, work, Rect(-292, -25, 284, 310), stable_layout=True)
        card.targets = (target,)
        actions = []
        close = ("结束", lambda: actions.append("exit"))
        again = ("再来一局", lambda: actions.append("again"))
        try:
            previous = None
            for buttons, hints in (((close,), ("第1投·0分", "方向键+空格")),
                                   ((), ("第1投·0分", "等噜噜捡回来")),
                                   ((again, close), ("1/3", "命中"))):
                card.show("橘子投篮 · 第 1 / 3 投 · 0 球", "拖到篮圈上方松手。\n也可用方向键和空格。",
                          buttons, compact=hints)
                self.root.update()
                self.assertTrue(card.compact)
                win = card.window
                bounds = Rect(win.winfo_x(), win.winfo_y(), win.winfo_width(), win.winfo_height())
                self.assertEqual(work.clamp(Point(bounds.x, bounds.y), bounds.width, bounds.height),
                                 Point(bounds.x, bounds.y))
                self.assertTrue(bounds.bottom <= target.y or bounds.y >= target.bottom)
                for label, text in zip((card.heading, card.detail), hints):
                    self.assertEqual(label.cget("text"), text)
                    font = card.title_font if label == card.heading else card.body_font
                    self.assertGreaterEqual(label.winfo_width(), font.measure(text))
                    self.assertGreaterEqual(label.winfo_height(), font.metrics("linespace"))
                if buttons:
                    end = card.controls.winfo_children()[-1]
                    current = bounds, end.winfo_rootx(), end.winfo_rooty()
                    if previous:
                        self.assertEqual(current, previous)
                    previous = current
            self.assertIs(card.replay_action, again[1])
            for child in card.controls.winfo_children():
                self.assertGreaterEqual(child.winfo_width(), child.winfo_reqwidth())
                child.invoke()
            self.assertEqual(actions, ["again", "exit"])
        finally:
            card.close()
            self.root.tk.call("tk", "scaling", scaling)

    def test_smallest_high_dpi_cards_keep_scores_controls_and_shortcuts_inside(self):
        scaling = self.root.tk.call("tk", "scaling")
        done = (("结束", self.fail),)
        again = (("再来一局", self.fail),) + done
        try:
            for scale, width in ((1.965, 264), (2.25, 264), (2.25, 300), (2.25, 320)):
                self.root.tk.call("tk", "scaling", scale*96/72)
                for game in ("precision", "basket", "rhythm"):
                    with self.subTest(scale=scale, width=width, game=game):
                        work = Rect(-width, 0, width, 440 if game == "basket" else 640)
                        actor = Rect(-width, 60, width-22, 348)
                        card = GameCard(self.root, work, actor, stable_layout=True)
                        if game == "basket":
                            card.targets = (Rect(-width+width//3, 186, 63, 60),)
                            states = (
                                ("橘子投篮 · 第 1 / 3 投 · 0 球", "拖到篮圈上方松手。", done, ("第1投·0分", "拖到筐上方")),
                                ("投篮结束 · 2 / 3 球", "想再投三球吗？", again, ("2/3", "命中")),
                            )
                        elif game == "precision":
                            ready = SimpleNamespace(phase=RollPhase.READY, lane=SimpleNamespace(direction=1))
                            instructions = roll_hint(ready, True, short=card.short_detail)
                            self.assertEqual(instructions.splitlines()[-1], "空格出手")
                            states = (
                                ("橘子滚准 · 第 1 / 3 球 · 得分 0", instructions, done, None),
                                ("滚准结束 · 2 / 3 球", "整颗停在框里才得分。\n回车重开 · Esc 结束", again, None),
                            )
                        else:
                            states = (
                                ("示范 · 2 拍", "先看噜噜抬掌，记住间隔。", done, None),
                                ("轮到你 · 1 / 4 拍", "跟着节拍点掌心或按空格。", done, None),
                                ("完成四拍", "最后一轮完成了。\n回车重开 · Esc 结束", again, None),
                            )
                        try:
                            fixed = None
                            for title, detail, buttons, compact in states:
                                card.show(title, detail, buttons, compact=compact)
                                self.root.update()
                                for label in (card.heading, card.detail):
                                    natural = tk.Label(self.root, text=label.cget("text"), font=label.cget("font"),
                                                       wraplength=label.cget("wraplength"), padx=0, pady=0,
                                                       borderwidth=0)
                                    size = natural.winfo_reqwidth(), natural.winfo_reqheight()
                                    natural.destroy()
                                    self.assertLessEqual(size[0], label.winfo_width()+1, label.cget("text"))
                                    self.assertLessEqual(size[1], label.winfo_height()+1, label.cget("text"))
                                visible = card.controls.winfo_children()
                                for button in visible:
                                    self.assertTrue(button.winfo_viewable())
                                    self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
                                    self.assertGreaterEqual(button.winfo_height(), button.winfo_reqheight())
                                spot = (card.window.winfo_geometry(), visible[-1].winfo_rootx(), visible[-1].winfo_rooty())
                                self.assertEqual(spot, fixed or spot)
                                fixed = spot
                        finally:
                            card.close()
        finally:
            self.root.tk.call("tk", "scaling", scaling)

    def test_mapped_basket_round_uses_real_toy_handlers_and_offers_restart(self):
        self.open_game("橘子投篮 · 三投", 100.0)
        hoop_window = self.window.hoop_window.window
        card = self.window.game_card
        card_geometry = card.window.winfo_geometry()
        self.assertEqual(overlay_input_style(hoop_window) & (TRANSPARENT | NOACTIVATE), TRANSPARENT | NOACTIVATE)
        self.assertFalse(overlay_input_style(card.window) & TRANSPARENT)
        self.assertEqual([button.cget("text") for button in card.controls.winfo_children()], ["结束"])
        basket = self.window.basket_game
        game = self.window.fetch_game
        toy = self.window.toy_window
        now = 101.0
        for x in (basket.hoop.x, basket.hoop.x + basket.hoop.width, basket.hoop.x):
            game.advance(now, game.origin)
            self.window._advance_fetch(now, 1 / 60)
            self.root.update_idletasks()
            position = game.ball_position
            side = toy.image.width()
            event = SimpleNamespace(x=side // 2, y=side // 2, x_root=position.x, y_root=position.y)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now), \
                    patch("lulu_pet.toy_window.native_mouse_state",
                          return_value=NativeMouseState(position, True, 1, None)):
                toy._press(event)
            end = SimpleNamespace(x_root=x, y_root=basket.hoop.y - 60)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 0.1):
                toy._drag(end)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 0.4):
                toy._release(end)
            self.assertEqual(game.phase, FetchPhase.FLIGHT)
            self.advance_game(now + 0.4)
            self.assertTrue(overlay_input_style(card.window) & TRANSPARENT)
            self.assertEqual(card.window.winfo_geometry(), card_geometry)
            now += 0.4
            for _ in range(1800):
                now += 1 / 60
                with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
                    self.window._advance_fetch(now, 1 / 60)
                self.root.update_idletasks()
                if game.phase in {FetchPhase.READY, FetchPhase.DONE}:
                    break
            self.assertIn(game.phase, {FetchPhase.READY, FetchPhase.DONE})
            self.assertTrue(self.window.game_busy)
        self.assertEqual((basket.shots, basket.score), (3, 2))
        self.assertIsNone(self.window.fetch_game)
        self.assertFalse(hoop_window.winfo_exists())
        self.assertIsNone(self.window.hoop_window)
        self.assertFalse(overlay_input_style(card.window) & TRANSPARENT)
        self.assertEqual(card.window.winfo_geometry(), card_geometry)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 1.5):
            self.window._advance_state()
            self.root.after_cancel(self.window.state_job)
            self.window._show_current_frame()
        self.assertEqual(self.window.state.mood, PetMood.IDLE)
        self.assertIn(self.window.source_frame, self.window.frames["idle"])
        self.assertTrue(self.window.game_busy)
        with patch("time.monotonic", return_value=now + 1.6):
            event = self.palm_event(.5, .5)
            self.window._on_press(event)
            self.window._on_release(event)
            self.assertIs(self.window.basket_game, basket)
            self.assertEqual(basket.score, 2)
        buttons = {button.cget("text"): button for button in card.controls.winfo_children()}
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 2):
            buttons["再来一局"].invoke()
        self.assertAlmostEqual(self.window.state.last_interaction_at, now + 2)
        self.assertEqual(self.window.basket_game.shots, 0)
        self.assertTrue(self.window.hoop_window.window.winfo_exists())
        self.assertFalse(self.window.pending_fetch)
        self.window._on_close(None)
        self.assertFalse(self.window.game_busy)
        self.assertFalse(self.window.closed)

    def test_basket_tap_keeps_the_shot_and_the_grab_position(self):
        self.open_game("橘子投篮 · 三投", 100.0)
        game = self.window.fetch_game
        center = game.ball_position
        game.grab(100.1, center)
        game.release(100.2, Point(center.x, center.y + 2))
        self.assertEqual(game.phase, FetchPhase.READY)
        self.assertEqual(game.ball_position, center)
        self.assertEqual(game.basket.shots, 0)

    def test_basket_scorecard_keeps_actions_but_no_props_or_unrequested_meal(self):
        w = self.window
        for mode in ("quiet", "reduced", "normal"):
            with self.subTest(mode=mode), patch("time.monotonic", return_value=102.):
                w.state = replace(w.state, quiet_mode=mode == "quiet")
                w.preferences = replace(w.preferences,
                                        behavior=replace(w.preferences.behavior, reduced_motion=mode == "reduced"))
                w._start_fetch("basket")
                basket, game, card = w.basket_game, w.fetch_game, w.game_card
                hoop = w.hoop_window.window
                basket.shots, basket.score = 3, 2
                basket.results, basket.in_flight, basket.hit = (True, False), True, True
                game.phase, game.phase_at, game.delivered = FetchPhase.DELIVER, 100., True
                game.advance(102., game.origin)
                w._advance_fetch(102., 0)
                self.root.update_idletasks()
                self.assertFalse(hoop.winfo_exists())
                self.assertIsNone(w.hoop_window)
                self.assertFalse(w.toy_window.visible)
                self.assertIs(w.game_card, card)
                self.assertEqual(basket.results, (True, False, True))
                self.assertEqual(w.companion.action, Action.NOD if mode == "normal" else Action.NONE)
                self.assertEqual(w.companion.feed_available_at, 0)
                self.assertEqual(basket.result_until, 111.)
                self.assertIsNotNone(card.replay_action)
                w._sync_minigames(111.)
                self.assertFalse(w.game_busy)
                self.assertIsNone(w.game_card)
                self.assertIsNone(w.hoop_window)

    def test_drag_feedback_changes_only_when_the_whole_orange_enters_or_leaves_the_hoop(self):
        self.open_game("橘子投篮 · 三投", 100.)
        w = self.window
        basket, game, card = w.basket_game, w.fetch_game, w.game_card
        self.advance_game(100.1)
        start = game.ball_position
        above = Point(basket.hoop.x, basket.hoop.y-60)
        rim = Point(basket.hoop.x+basket.hoop.width//2, above.y)
        with patch("time.monotonic", return_value=100.2):
            self.assertTrue(w._grab_toy(start))
            bounds = card.window.winfo_geometry()
            with patch.object(card, "show", new=Mock(wraps=card.show)) as repaint:
                w._drag_toy(above)
                self.assertIn("对准", card.detail.cget("text"))
                self.assertNotIn("进球", card.detail.cget("text"))
                w._drag_toy(Point(above.x+2, above.y))
                w._drag_toy(Point(above.x-3, above.y-5))
                self.assertEqual(repaint.call_count, 1)
                w._drag_toy(rim)
                self.assertNotIn("对准", card.detail.cget("text"))
                w._drag_toy(above)
                self.assertEqual(repaint.call_count, 3)
                self.assertIn("对准", card.detail.cget("text"))
            w._abort_toy_drag()
            self.root.update()
            self.assertNotIn("对准", card.detail.cget("text"))
            self.assertEqual(card.window.winfo_geometry(), bounds)
            self.assertEqual(game.ball_position, start)
            self.assertEqual((basket.shots, basket.score, basket.results), (0, 0, ()))

    def test_basket_return_at_results_starts_once_and_does_not_reuse_old_hoop(self):
        self.open_game("橘子投篮 · 三投", 100.)
        w = self.window
        basket, game = w.basket_game, w.fetch_game
        hoop = w.hoop_window.window
        basket.shots = 3
        basket.results, basket.in_flight = (False, False), True
        game.phase, game.phase_at, game.delivered = FetchPhase.DELIVER, 100., True
        with patch("time.monotonic", return_value=102.):
            w._advance_fetch(102., 0.)
            w.label.focus_force()
            self.root.update()
        self.assertFalse(hoop.winfo_exists())
        self.assertEqual(basket.results, (False, False, False))
        self.send_key("Return", 103., release=False)
        restarted = w.basket_game
        self.assertIsNot(restarted, basket)
        self.assertTrue(w.hoop_window.window.winfo_exists())
        self.send_key("Return", 103.2)
        self.assertIs(w.basket_game, restarted)
        self.assertEqual((restarted.shots, restarted.score), (0, 0))

    def test_basket_arrow_keys_aim_drop_and_recover_without_a_mouse_grab(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子投篮 · 三投", 100)
        w = self.window
        game, basket, card = w.fetch_game, w.basket_game, w.game_card
        self.assertIn("方向键", card.detail.cget("text"))
        self.send_key("space", 100.01)
        self.assertEqual(basket.shots, 0)
        start = game.ball_position
        self.send_key("Left", 100.02, modifiers=4)
        self.assertEqual(game.ball_position, start)
        for _ in range(18):
            if game.ball_position.y < basket.hoop.y:
                break
            self.send_key("Up", 100.1)
        self.assertIn("对准篮圈", card.detail.cget("text"))
        for _ in range(32):
            if game.over_basket:
                break
            self.send_key("Right" if game.ball_position.x < basket.hoop.x else "Left", 100.2)
        self.assertIn("对准了", card.detail.cget("text"))
        self.assertTrue(game.over_basket)
        self.assertFalse(w.toy_window.dragging)
        self.assertIsNone(w.label.grab_current())
        fruit = w.toy_window.label
        self.assertLessEqual(abs(fruit.winfo_rootx()+fruit.winfo_width()/2-game.ball_position.x), 1)
        self.assertLessEqual(abs(fruit.winfo_rooty()+fruit.winfo_height()/2-game.ball_position.y), 1)
        self.send_key("space", 100.3, release=False)
        self.assertEqual(game.phase, FetchPhase.FLIGHT)
        self.assertEqual(basket.shots, 1)
        self.assertEqual(basket.score, 0)
        shown_hit = False
        for tick in range(1, 1000):
            now = 100.3 + tick/60
            with patch("time.monotonic", return_value=now):
                w._advance_fetch(now, 1/60)
            if basket.hit and not shown_hit:
                self.assertIn("进球", card.detail.cget("text"))
                self.assertEqual(card.meter_key, ("progress", 3, (True,), None))
                self.assertEqual(basket.results, ())
                self.assertEqual(basket.score, 1)
                shown_hit = True
            if game.phase == FetchPhase.READY:
                break
        self.assertTrue(shown_hit)
        self.assertEqual(game.phase, FetchPhase.READY)
        self.assertEqual(basket.results, (True,))
        self.assertEqual(basket.score, 1)
        self.assertEqual(card.meter_key, ("progress", 3, (True,), 1))
        self.assertEqual(game.ball_position, start)
        self.assertFalse(card.passthrough)
        self.assertIn("方向键", card.detail.cget("text"))
        with patch("time.monotonic", return_value=now):
            self.root.update()
            w._sync_minigames(now)
        self.assertTrue(w.game_keys.focused())
        self.assertFalse(overlay_input_style(card.window) & TRANSPARENT)
        self.send_key("Down", now+.1)
        self.send_key("space", now+.2)
        self.assertEqual(basket.shots, 1, "a held space must not release the next ball")
        self.send_key("space", now+.3)
        self.assertEqual(basket.shots, 2)
        self.send_key("Escape", now+.4)
        self.assertFalse(w.game_busy)

    def test_basket_aim_survives_focus_loss_and_mouse_takeover(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("橘子投篮 · 三投", 100)
        w = self.window
        game, card = w.fetch_game, w.game_card
        self.send_key("Up", 100.1)
        prepared = game.ball_position
        other = tk.Toplevel(self.root)
        field = tk.Entry(other)
        field.pack()
        try:
            field.focus_force()
            self.root.update()
            self.assertIn("位置已保留", card.detail.cget("text"))
            for key in ("Up", "Down", "Left", "Right", "space"):
                self.send_key(key, 100.2)
            self.assertEqual(game.ball_position, prepared)
            self.assertEqual(game.basket.shots, 0)
            with patch("time.monotonic", return_value=100.3):
                press = self.palm_event(.55, .68)
                w._on_press(press)
                w._on_release(press)
                self.root.update()
            self.assertTrue(w.game_keys.focused())
            self.assertIs(w.fetch_game, game)
            with patch("time.monotonic", return_value=100.4):
                self.assertTrue(w._grab_toy(prepared))
            self.assertNotIn("方向键", card.detail.cget("text"))
            self.send_key("Left", 100.5)
            self.send_key("space", 100.6)
            self.assertEqual(game.phase, FetchPhase.DRAGGING)
            self.assertEqual(game.ball_position, prepared)
            with patch("time.monotonic", return_value=100.7):
                w._drag_toy(Point(prepared.x-60, prepared.y))
                w._abort_toy_drag()
            self.assertEqual(game.phase, FetchPhase.READY)
            self.assertEqual(game.ball_position, prepared)
            self.assertIn("方向键", card.detail.cget("text"))
            self.send_key("space", 100.8)
            self.assertEqual(game.basket.shots, 1)
            self.assertTrue(card.passthrough)
        finally:
            other.destroy()

    def test_pending_basket_shows_what_is_happening_and_can_be_cancelled(self):
        self.window.companion = sleep(self.window.companion, 98.0)
        self.open_game("橘子投篮 · 三投", 100.0)
        self.assertTrue(self.window.pending_fetch)
        self.assertIsNone(self.window.fetch_game)
        self.assertEqual(self.window.game_card.heading.cget("text"), "噜噜在准备")
        menu = self.window.games_menu
        self.window._sync_games_menu()
        self.assertEqual(menu.entrycget(3, "state"), "disabled")
        self.assertIn("准备中", menu.entrycget(3, "label"))
        self.assertEqual(menu.entrycget(self.window.cancel_fetch_index, "state"), "normal")
        menu.invoke(self.window.cancel_fetch_index)
        self.assertFalse(self.window.pending_fetch)
        self.assertIsNone(self.window.game_card)

    def test_pending_basket_card_is_destroyed_when_another_interaction_wins(self):
        for interaction in (self.window._pat_from_menu, self.window._highfive_from_menu):
            with self.subTest(interaction=interaction.__name__):
                self.window.companion = sleep(self.window.companion, 98.0)
                self.open_game("橘子投篮 · 三投", 100.0)
                card = self.window.game_card.window
                with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
                    interaction()
                self.assertFalse(self.window.pending_fetch)
                self.assertIsNone(self.window.game_card)
                self.assertFalse(card.winfo_exists())
                cancel = self.window.cancel_fetch_index
                self.assertEqual(self.window.games_menu.entrycget(cancel, "state"), "disabled")
                with patch("lulu_pet.pet_window.time.monotonic", return_value=105.0):
                    self.window._advance_state()
                self.assertFalse(self.window.game_busy)
                self.assertIsNone(self.window.game_card)
                self.open_game("橘子投篮 · 三投", 106.0)
                self.assertTrue(self.window.pending_fetch or self.window.game_busy)
                self.window.games_menu.invoke(cancel)
                self.assertFalse(self.window.pending_fetch or self.window.game_busy)
                self.assertIsNone(self.window.game_card)

    def test_rhythm_uses_rendered_palm_and_can_retry_or_cancel(self):
        self.open_game("节奏击掌", 100.0)
        rhythm = self.window.rhythm_game
        self.assertEqual(rhythm.phase, RhythmPhase.DEMO)
        self.advance_game(103.0)
        self.assertEqual(rhythm.phase, RhythmPhase.INPUT)
        non_hand = self.palm_event(0.55, 0.57)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=103.1):
            self.window._on_press(non_hand)
        self.assertEqual(rhythm.hits, 0)
        self.assertIsNone(self.window.drag_offset)
        self.press_palm(103.2)
        self.assertEqual(rhythm.hits, 1)
        self.advance_game(104.2)
        self.assertEqual(rhythm.phase, RhythmPhase.MISSED)
        buttons = {button.cget("text"): button for button in self.window.game_card.controls.winfo_children()}
        with patch("lulu_pet.pet_window.time.monotonic", return_value=104.3):
            buttons["再试一次"].invoke()
        self.assertEqual(rhythm.phase, RhythmPhase.DEMO)
        self.assertFalse(rhythm.retry_available)
        self.window.paused_var.set(True)
        self.window._toggle_paused()
        self.assertFalse(self.window.game_busy)
        self.assertIsNone(self.window.game_card)

    def test_rhythm_body_tap_keeps_the_turn_and_only_a_real_drag_takes_over(self):
        self.open_game("节奏击掌", 100.)
        w = self.window
        rhythm = w.rhythm_game
        original = w.bond
        for now in (100.1, 103.):
            self.advance_game(now)
            with patch("time.monotonic", return_value=now+.01):
                press = self.palm_event(.54, .57)
                w._on_press(press)
                self.assertIsNone(w.drag_offset)
                w._on_drag(SimpleNamespace(x_root=press.x_root-2, y_root=press.y_root))
                self.assertIsNone(w.drag_offset)
                w._on_release(press)
                self.assertIsNone(w.drag_start)
                self.assertIs(w.rhythm_game, rhythm)
                self.assertEqual(rhythm.hits, 0)
                self.assertEqual(w.bond, original)
        with patch("time.monotonic", return_value=103.2):
            press = self.palm_event(.54, .57)
            start = Point(self.root.winfo_x(), self.root.winfo_y())
            w._on_press(press)
            moved = SimpleNamespace(x_root=press.x_root-56, y_root=press.y_root-15)
            w._on_drag(moved)
            self.root.update_idletasks()
            self.assertTrue(w.drag_active)
            self.assertFalse(w.game_busy)
            self.assertIsNone(w.game_card)
            self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), Point(start.x-56, start.y-15))
            w._on_release(moved)
        self.assertEqual(rhythm.hits, 0)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(w.bond, original)

    def test_rhythm_palm_press_and_its_motion_can_never_begin_a_body_drag(self):
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        w = self.window
        game = w.rhythm_game
        with patch("time.monotonic", return_value=103.1):
            w._on_press(self.palm_event())
            self.assertEqual(game.hits, 1)
            self.assertIsNone(w.drag_start)
            moved = self.palm_event(.66, .53)
            w._on_drag(moved)
            w._on_release(moved)
            self.assertEqual(game.hits, 1)
            self.assertFalse(w.drag_active)
            self.assertIs(w.rhythm_game, game)

    def test_rhythm_retry_and_restart_drop_a_body_press_from_the_result_card(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100.)
        w = self.window
        for start, retry in ((100., True), (111.2, False)):
            self.advance_game(start+3)
            self.advance_game(start+11)
            game = w.rhythm_game
            self.assertEqual(game.phase, RhythmPhase.MISSED)
            self.assertEqual(game.retry_available, retry)
            with patch("time.monotonic", return_value=start+11.1):
                press = self.palm_event(.54, .57)
                w._on_press(press)
                self.assertIsNotNone(w.drag_start)
                self.assertIsNone(w.drag_offset)
            self.send_key("Return", start+11.2)
            self.assertEqual(w.rhythm_game.phase, RhythmPhase.DEMO)
            with patch("time.monotonic", return_value=start+11.3):
                later = self.palm_event(.16, .53)
                w._on_drag(later)
                w._on_release(later)
            self.assertIsNotNone(w.rhythm_game)
            self.assertEqual(w.rhythm_game.phase, RhythmPhase.DEMO)
            self.assertEqual(w.rhythm_game is game, retry)
            self.assertEqual(w.capture_diagnostics()["outcome"], "cancelled")
            self.assertIsNone(w.drag_start)
            self.assertFalse(w.drag_active)

    def test_rhythm_body_hold_defers_shortcuts_and_display_changes_but_keeps_the_beat(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100.)
        w = self.window
        rhythm = w.rhythm_game
        self.advance_game(103.)
        calls = []

        def detect_display():
            calls.append("check")
            return w.region

        def shortcuts():
            w._menu_shortcut(None)
            w._settings_shortcut(None)
            w._refresh_displays(104.)

        with patch("time.monotonic", new=lambda: 103.1), \
                patch.object(w, "_post_context_menu", new=lambda *a, **k: calls.append("menu")), \
                patch.object(w, "_open_settings", new=lambda: calls.append("settings")), \
                patch.object(w, "display_provider", new=detect_display):
            press = self.palm_event(.54, .57)
            w._on_press(press)
            self.assertIsNotNone(w.drag_start)
            self.assertIsNone(w.drag_offset)
            w.next_display_check = 0.
            shortcuts()
            self.assertEqual(calls, [])
            self.assertTrue(w._game_key("space"))
            self.assertEqual(rhythm.hits, 1)
            w._on_release(press)
            shortcuts()
            self.assertEqual(calls, ["menu", "settings", "check"])
            self.assertIs(w.rhythm_game, rhythm)

    @unittest.skipUnless(sys.platform == "win32", "Win32 keypad extended-key flag")
    def test_game_return_and_keypad_return_remain_independent_during_a_retry(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        self.advance_game(111.)
        game = self.window.rhythm_game
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 111.1, modifiers=4, release=False)
        self.send_key("Return", 111.2, modifiers=0x40008)
        self.assertEqual(game.phase, RhythmPhase.DEMO)
        self.assertFalse(game.retry_available)
        self.advance_game(114.)
        self.advance_game(122.)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.send_key("Return", 122.1)
        self.assertIs(self.window.rhythm_game, game)
        self.send_key("Return", 122.2)
        self.assertIsNot(self.window.rhythm_game, game)

    def test_rhythm_body_hold_allows_keyboard_beats_and_escape_cancels_only_the_hold(self):
        self.root.focus_force()
        self.root.update()
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        w = self.window
        game = w.rhythm_game
        with patch("time.monotonic", return_value=103.1):
            w._on_press(self.palm_event(.54, .57))
        self.send_key("space", 103.2)
        self.assertEqual(game.hits, 1)
        with patch("time.monotonic", return_value=103.3):
            w._on_escape(None)
            w._on_release(self.palm_event(.12, .58))
        self.assertIsNone(w.drag_start)
        self.assertIs(w.rhythm_game, game)
        self.assertEqual(w.capture_diagnostics()["outcome"], "cancelled")
        self.send_key("space", 103.85)
        self.assertEqual(game.phase, RhythmPhase.NEXT)
        self.assertEqual(game.hits, 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows implicit mouse capture")
    def test_rhythm_body_capture_loss_discards_a_queued_jump_and_late_release(self):
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        w = self.window
        game = w.rhythm_game
        press = self.palm_event(.54, .57)
        press.time = 1000
        jump = self.palm_event(.16, .56)
        jump.time = 1050
        origin = self.root.geometry()
        with patch("time.monotonic", return_value=103.1), patch(
                "lulu_pet.window_styles.native_mouse_state") as native:
            native.return_value = NativeMouseState(Point(press.x_root, press.y_root), True, 1, w.label.winfo_id())
            w._on_press(press)
            self.assertIsNotNone(w.drag_start)
            native.return_value = NativeMouseState(Point(jump.x_root, jump.y_root), True, 2, None)
            w._on_drag(jump)
            w._on_release(jump)
        self.assertEqual(w.capture_diagnostics()["outcome"], "cancelled")
        self.assertIsNone(w.drag_start)
        self.assertEqual(self.root.geometry(), origin)
        self.assertIs(w.rhythm_game, game)
        self.assertEqual(game.hits, 0)

    def test_rhythm_double_press_scores_only_the_palm_and_honors_a_release_only_drag(self):
        self.open_game("节奏击掌", 100.)
        self.advance_game(103.)
        w = self.window
        game = w.rhythm_game
        with patch("time.monotonic", return_value=103.1):
            w._on_double_click(self.palm_event())
            self.assertEqual(game.hits, 1)
            w._on_release(self.palm_event())
        start = Point(self.root.winfo_x(), self.root.winfo_y())
        with patch("time.monotonic", return_value=103.2):
            press = self.palm_event(.54, .57)
            w._on_double_click(press)
            self.assertEqual(game.hits, 1)
            self.assertNotEqual(w.companion.action, Action.TICKLE)
            w._on_release(SimpleNamespace(x_root=press.x_root-46, y_root=press.y_root-17))
        self.root.update_idletasks()
        self.assertEqual(Point(self.root.winfo_x(), self.root.winfo_y()), Point(start.x-46, start.y-17))
        self.assertFalse(w.game_busy)
        self.assertIsNone(w.drag_start)
        self.assertIsNone(w.drag_offset)

    def test_rhythm_expiry_cannot_turn_a_held_body_tap_into_a_delayed_drag(self):
        self.open_game("节奏击掌", 100.)
        w = self.window
        with patch("time.monotonic", return_value=100.1):
            w._on_press(self.palm_event(.54, .57))
        self.advance_game(103.)
        self.advance_game(112.)
        self.advance_game(122.)
        self.assertIsNone(w.rhythm_game)
        self.assertIsNone(w.drag_start)
        moved = self.palm_event(.18, .57)
        w._on_drag(moved)
        w._on_release(moved)
        self.assertFalse(w.drag_active)
        self.assertIsNone(w.drag_offset)

    def test_mapped_rhythm_finishes_two_three_and_four_beats_then_closes(self):
        self.open_game("节奏击掌", 100.0)
        rhythm = self.window.rhythm_game
        now = 100.0
        for beats in (2, 3, 4):
            self.assertEqual(rhythm.beats, beats)
            now += 3.6
            self.advance_game(now)
            self.assertEqual(rhythm.phase, RhythmPhase.INPUT)
            for offset in rhythm.patterns[rhythm.level]:
                self.advance_game(now + offset)
                self.press_palm(now + offset)
            self.assertEqual(rhythm.hits, beats)
            now += rhythm.patterns[rhythm.level][-1]
            if beats < 4:
                self.assertEqual(rhythm.phase, RhythmPhase.NEXT)
                now += 0.8
                self.advance_game(now)
        self.assertEqual(rhythm.phase, RhythmPhase.DONE)
        self.assertTrue(self.window.game_busy)
        self.advance_game(now + 10)
        self.assertFalse(self.window.game_busy)
        self.assertIsNone(self.window.game_card)

    def test_due_reminders_wait_for_the_entire_minigame(self):
        life = self.prepare()
        self.tick(30)
        self.open_game("节奏击掌", 59.5)
        self.advance_game(62.0)
        self.assertTrue(self.window.game_busy)
        self.assertIsNone(self.window.fetch_game)
        self.tick(62.0)
        self.assertEqual(life.model.pending, ())
        with patch("lulu_pet.pet_window.time.monotonic", return_value=63):
            self.window._cancel_fetch()
        self.tick(63)
        self.tick(65)
        self.assertEqual(life.model.pending, ("water", "toilet"))
        self.assertTrue(life.prompt.visible)

    def test_rhythm_card_keeps_controls_in_place_and_restarts_after_retry(self):
        self.open_game("节奏击掌", 100)
        self.root.update()
        card = self.window.game_card
        game = self.window.rhythm_game
        def bounds():
            self.root.update()
            button = next(b for b in card.controls.winfo_children() if b.cget("text") == "结束")
            return card.window.geometry(), button.winfo_rootx(), button.winfo_rooty()

        initial = bounds()
        self.advance_game(100.60)
        self.assertEqual(card.meter_key, ("progress", 2, (), 0))
        self.assertEqual(bounds(), initial)
        self.advance_game(101.25)
        self.assertEqual(card.meter_key, ("progress", 2, (), 1))
        self.advance_game(102.1)
        self.press_palm(102.2)
        self.assertEqual(card.meter_key, ("progress", 2, (True,), 1))
        self.assertEqual(bounds(), initial)
        self.advance_game(103.3)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.assertEqual(card.meter_key, ("progress", 2, (True, False), None))
        self.assertEqual(bounds(), initial)
        with patch("time.monotonic", return_value=103.4):
            card.controls.winfo_children()[0].invoke()
        self.assertFalse(game.retry_available)
        self.advance_game(106)
        self.advance_game(115)
        self.assertEqual(game.phase, RhythmPhase.MISSED)
        self.assertEqual(card.meter_key, ("progress", 2, (False,), None))
        self.assertEqual(bounds(), initial)
        restart = card.controls.winfo_children()[0]
        self.assertEqual(restart.cget("text"), "再来一局")
        with patch("time.monotonic", return_value=115.1):
            restart.invoke()
        self.assertIsNot(self.window.rhythm_game, game)
        self.assertEqual(self.window.rhythm_game.beats, 2)
        self.assertTrue(self.window.rhythm_game.retry_available)
        self.assertIs(self.window.game_card, card)
        self.assertEqual(bounds(), initial)

    def test_capture_loss_while_aiming_restores_the_same_shot_and_score(self):
        self.open_game("橘子滚准 · 三球", 100)
        w = self.window
        game, toy, card = w.precision_game, w.precision_toy, w.game_card
        lane = game.lane
        start = lane.start
        with patch("time.monotonic", return_value=100):
            self.assertTrue(w._grab_precision(start))
            w._release_precision(Point(start.x-round(lane.direction*lane.pull_limit*.66), start.y))
        w._advance_precision(102)
        w._advance_precision(104)
        self.root.update()
        self.assertEqual(game.results, (True,))
        self.assertTrue(toy.label.winfo_viewable())
        side = toy.image.width()
        down = SimpleNamespace(x=side//2, y=side//2, x_root=start.x, y_root=start.y, time=3000)
        with patch("time.monotonic", return_value=105), patch("lulu_pet.toy_window.native_mouse_state") as sample:
            sample.return_value = NativeMouseState(start, True, 1, toy.label.winfo_id())
            toy._press(down)
            self.assertEqual(game.phase, RollPhase.AIM)
            w._aim_precision(Point(start.x-round(lane.direction*lane.pull_limit), start.y))
            self.assertEqual(card.meter_key[0], "power")
            sample.return_value = NativeMouseState(start, True, 1, None)
            toy.window.after_cancel(toy._drag_job)
            toy._poll_drag(toy._gesture)
            toy._release(SimpleNamespace(x_root=start.x-60, y_root=start.y, time=3100))
        self.assertIs(w.precision_game, game)
        self.assertEqual(game.phase, RollPhase.READY)
        self.assertEqual((game.shots, game.score, game.ball_position), (1, 1, start))
        self.assertEqual(card.meter_key, ("progress", 3, (True,), 1))
        self.assertTrue(toy.visible)
        with patch("time.monotonic", return_value=106):
            self.assertTrue(w._grab_precision(start))
            w._cancel_fetch(restore=False)
        self.assertFalse(w.game_busy)

    @staticmethod
    def meter_color(canvas, x, y):
        # Sample the top visible fill at a point, independent of the number
        # of primitives used to draw the marks.
        layers = canvas.find_overlapping(x, y, x, y)
        return canvas.itemcget(layers[-1], "fill") if layers else canvas.cget("background")

    def test_each_miss_has_one_continuous_outline_and_a_hollow_center(self):
        self.open_game("橘子投篮 · 三投", 100.)
        self.root.update()
        card = self.window.game_card
        meter = card.meter
        width, height = meter.winfo_width(), meter.winfo_height()
        mid = height / 2
        for marks in ((True, False, True), (False, False, False), (True, False)):
            card.progress(3, marks)
            for index in range(3):
                x = (index + .5) * width/3
                color = TRACK if index >= len(marks) else COMPLETE if marks[index] else MISSED
                self.assertEqual(self.meter_color(meter, x, .5), color)
                self.assertEqual(self.meter_color(meter, x, height-.5), color)
                self.assertEqual(self.meter_color(meter, x, mid), PANEL if color == MISSED else color)

    def test_precision_pull_meter_tracks_actual_drag_and_each_shot(self):
        self.open_game("橘子滚准 · 三球", 100)
        self.root.update()
        w, game, card = self.window, self.window.precision_game, self.window.game_card
        initial = card.window.geometry()
        lane = game.lane
        now = 100
        for i, (power, text) in enumerate(((.05, "再松手"), (.25, "没滚够远"), (1, "滚过"), (.77, "得一分"))):
            start = game.ball_position
            end = Point(start.x-round(lane.direction * lane.pull_limit * power), start.y)
            with patch("time.monotonic", return_value=now):
                self.assertTrue(w._grab_precision(start))
                w._aim_precision(end)
                self.assertEqual(card.meter_key, ("power", game.power, game.minimum_pull/lane.pull_limit))
                self.assertIn("白线", card.detail.cget("text"))
                canvas = card.meter
                width, height = canvas.winfo_width(), canvas.winfo_height()
                mark = round(width*game.minimum_pull/lane.pull_limit)
                self.assertEqual(self.meter_color(canvas, mark, height/2), TEXT)
                for edge in (mark-1.5, mark+1.5):
                    self.assertEqual(self.meter_color(canvas, edge, height/2), PANEL)
                self.assertEqual(self.meter_color(canvas, 3, height/2),
                                 ACCENT if game.pull >= game.minimum_pull else MISSED)
                w._release_precision(end)
            self.assertEqual(game.shots, i)
            if i:
                self.assertEqual(len(game.results), i-1)
                self.assertEqual(card.meter_key[3], i-1)
            now += 2
            w._advance_precision(now)
            self.root.update()
            self.assertIn(text, card.detail.cget("text"))
            self.assertEqual(card.window.geometry(), initial)
            self.assertEqual(len(game.results), i)
            now += 2
            w._advance_precision(now)
        self.assertEqual(game.results, (False, False, True))
        self.assertEqual(card.meter_key, ("progress", 3, game.results, None))
        self.assertEqual(game.score, 1)
        self.assertFalse(w.precision_toy.visible)
        self.assertFalse(w.roll_target_window.window.winfo_viewable())
