"""Exercise settings through the same menu and tray callbacks as the desktop pet."""

import gc
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from weakref import ref

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, begin
from lulu_pet.preferences import load_preferences, save_preferences
from lulu_pet.session_presence import SessionPresence
from window_test_support import fail_call


class SettingsFlowTests(TestCase):
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown

    def test_settings_wait_for_mapped_children_then_reveal_the_latest_page(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 compositor")
        seen = []
        ready = False

        def defer(window, *, revision):
            def reveal():
                s = self.window.settings_window
                page = s.notebook.nametowidget(s.notebook.select())
                seen.append(window.winfo_viewable() and page.winfo_ismapped())
                return ready
            return reveal

        with patch("lulu_pet.settings_window.defer_window_visibility", new=defer):
            self.window._open_settings("companion")
            s = self.window.settings_window
            self.root.update_idletasks()
            if not s.pages["companion"].winfo_ismapped():
                self.assertFalse(seen)
            self.root.update()
            self.assertTrue(seen and all(seen))
            self.assertIsNotNone(s._reveal_job)
            s.size_var.set(120)
            self.window._open_settings("reminders")
            self.assertIs(s, self.window.settings_window)
            ready = True
            self.root.after(35, self.root.quit)
            self.root.mainloop()
            self.assertIsNone(s._reveal_job)
            self.assertIsNone(s._reveal)
            self.assertTrue(all(seen))
            self.assertEqual(s.notebook.select(), str(s.pages["reminders"]))
            self.assertEqual(s.size_var.get(), 120)
            self.assertTrue(s.dirty)

    def test_closing_before_the_first_settings_paint_retires_queued_callbacks(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 compositor")
        for escape in (False, True):
            with patch("lulu_pet.settings_window.defer_window_visibility", new=lambda _, **kw: lambda: False):
                self.window._open_settings("companion")
                s = self.window.settings_window
                if escape:
                    self.root.update_idletasks()
                job = s._reveal_job
                self.assertIsNotNone(job)
                s.close(escape=escape)
                self.assertNotIn(job, self.root.tk.call("after", "info"))
                self.assertIsNone(s._reveal)
                self.root.update()
                self.assertIsNone(self.window.settings_window)
                self.assertFalse(self.window.closed)

    def test_a_failed_settings_reveal_releases_the_window_and_retry_uses_plain_mapping(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 compositor")
        attempts = []

        def defer(_window, *, revision):
            attempts.append(1)
            def reveal():
                raise OSError("simulated compositor failure")
            return reveal

        with patch("lulu_pet.settings_window.defer_window_visibility", new=defer):
            with self.assertLogs("lulu_pet.settings_window", level="WARNING") as messages:
                self.window._open_settings("companion")
                self.root.update()
            self.assertIsNone(self.window.settings_window)
            self.assertIsNone(self.window.life.panel)
            messages.records.clear()
            self.window._open_settings("appearance")
            self.root.update()
            self.assertTrue(self.window.settings_window.window.winfo_viewable())
            self.assertEqual(attempts, [1])

    def setUp(self):
        desktop_tests.DesktopWindowV3Tests.setUp(self)
        self.now = self.window.life.model.last_tick + 5
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        self.window.life.presence = SessionPresence(lambda: True)
        self.window.companion = begin(self.window.companion, Action.NONE, self.now)
        self.window.next_display_check = self.now + 1000

    def invoke(self, menu, label):
        for i in range(menu.index("end")+1):
            if menu.type(i) != "separator" and menu.entrycget(i, "label") == label:
                menu.invoke(i)
                self.root.update()
                return
        self.fail(label)

    def advance(self, seconds):
        self.now += seconds
        self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.root.update()

    def test_work_transition_waits_for_close_without_locking_out_previews(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        for working, action in ((True, Action.WORK_BEGIN), (False, Action.WORK_END)):
            s.select_page("companion")
            s.mode_vars["work"].set(working)
            s.apply_button.invoke()
            s.select_page("reminders")
            self.advance(5)
            self.assertEqual(w.companion.action, action)
            for button in (s.reminders.preview_button, *s.reminders.size_buttons.values()):
                button.invoke()
                self.advance(.1)
                self.assertIsNotNone(w.life.preview)
                self.assertTrue(w.life.preview.prompt.visible)
                self.assertEqual(w.companion.action, action)
        s.close()
        self.assertIsNone(w.life.preview)
        self.advance(.1)
        self.assertEqual(w.companion.action, Action.WORK_END)
        self.advance(10)
        self.assertNotEqual(w.companion.action, Action.WORK_END)

    def test_unavailable_story_never_closes_a_draft_and_recovers_after_meal(self):
        w = self.window
        w._feed_from_menu()
        self.assertTrue(w.companion.meal_in_progress)
        w._open_settings("companion")
        s = w.settings_window
        s.speech_var.set(True)
        for key in ("cup", "gift"):
            self.assertTrue(s.story_buttons[key].instate(["disabled"]))
            s.story_buttons[key].invoke()
            self.assertIs(w.settings_window, s)
            self.assertTrue(s.dirty)
        self.assertIn("吃", s.story_hint.cget("text"))
        self.advance(9)
        self.advance(.2)
        self.assertFalse(w.companion.meal_in_progress)
        self.assertTrue(all(button.instate(["!disabled"]) for button in s.story_buttons.values()))
        self.assertTrue(s.speech_var.get())
        self.assertIn("先应用", s.story_hint.cget("text"))
        s.story_buttons["cup"].invoke()
        self.assertFalse(s.window.winfo_exists())
        self.assertEqual(w.companion.action, Action.CUP_ENTER)

    def test_stale_story_command_rechecks_availability_before_closing(self):
        w = self.window
        w._open_settings("companion")
        s = w.settings_window
        s.reduced_var.set(True)
        self.assertTrue(s.dirty)
        w._feed_from_menu()
        w._play_story_from_settings("gift")
        self.assertIs(w.settings_window, s)
        self.assertTrue(s.dirty)
        self.assertTrue(w.companion.meal_in_progress)
        self.assertTrue(s.story_buttons["gift"].instate(["disabled"]))

    def test_pure_observation_disables_instant_stories_until_enabled_again(self):
        w = self.window
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = []
        w._open_settings("companion")
        s = w.settings_window
        with patch("lulu_pet.window_styles.set_passthrough", new=Mock(return_value=None)):
            s.mode_vars["observation"].set(True)
            s.apply()
            self.assertIn("纯观赏", s.story_hint.cget("text"))
            self.assertTrue(all(button.instate(["disabled"]) for button in s.story_buttons.values()))
            s.mode_vars["observation"].set(False)
            s.apply()
            self.assertTrue(all(button.instate(["!disabled"]) for button in s.story_buttons.values()))

    def test_companion_mode_preview_explains_the_draft_without_applying_it(self):
        w = self.window
        w._open_settings("companion")
        s = w.settings_window
        active = w._current_modes()
        initial = s.mode_summary.get()
        self.assertIn("当前", initial)
        s.mode_vars["work"].set(True)
        self.assertIn("应用后", s.mode_summary.get())
        self.assertIn("不追鼠标", s.mode_summary.get())
        self.assertIn("未开启休息提醒", s.mode_summary.get())
        self.assertTrue(s.mode_vars["chase"].get())
        s.break_var.set("25")
        self.assertIn("25 分钟", s.mode_summary.get())
        s.mode_vars["quiet"].set(True)
        self.assertIn("间隔提醒暂停", s.mode_summary.get())
        self.assertIn("安静＋工作", s.mode_summary.get())
        s.mode_vars["paused"].set(True)
        s.mode_vars["observation"].set(True)
        self.advance(.2)
        self.assertIn("恢复互动", s.mode_summary.get())
        self.assertIn("间隔提醒暂停", s.mode_summary.get())
        self.assertEqual(w._current_modes(), active)
        self.assertFalse(w.life.model.paused)
        s.revert()
        self.assertEqual(s.mode_summary.get(), initial)
        self.assertFalse(s.dirty)

    def test_companion_mode_preview_tracks_frequency_and_reverts_after_apply(self):
        w = self.window
        w._open_settings("companion")
        s = w.settings_window
        s.reduced_var.set(True)
        s.frequency_box.current(s.frequency_keys.index("lively"))
        summary = s.mode_summary.get()
        for expected in ("应用后", "活泼频率", "减少动效", "不追鼠标"):
            self.assertIn(expected, summary)
        self.assertFalse(w.preferences.behavior.reduced_motion)
        self.assertNotEqual(w.interaction_frequency, "lively")
        s.apply()
        self.assertTrue(w.preferences.behavior.reduced_motion)
        self.assertEqual(w.interaction_frequency, "lively")
        self.assertIn("当前", s.mode_summary.get())
        self.assertNotIn("应用后", s.mode_summary.get())
        self.assertIn("不追鼠标", s.mode_summary.get())
        s.size_var.set(120)
        self.assertTrue(s.dirty)
        self.assertNotIn("应用后", s.mode_summary.get())

    def test_meal_menu_stops_advertising_unavailable_gestures(self):
        w = self.window
        menu = w.interaction_menu
        w._feed_from_menu()
        w._sync_interaction_menu()
        for i in range(menu.index("end")):
            self.assertEqual(menu.entrycget(i, "state"), "disabled", menu.entrycget(i, "label"))
        self.assertIn("吃", menu.entrycget(1, "label"))
        self.advance(9)
        w._sync_interaction_menu()
        self.assertEqual(menu.entrycget(1, "label"), "喂噜噜")
        for i in (0, 1, 2, 3, 9, 10, 11):
            self.assertEqual(menu.entrycget(i, "state"), "normal")

    def test_paused_menu_entry_and_work_edit_preserve_frozen_clocks(self):
        w = self.window
        self.invoke(w.modes_menu, "暂停动作")
        paused_at = w.paused_at
        remaining = w.life.model.remaining("water", self.now)
        self.advance(10)
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        self.assertTrue(s.mode_vars["paused"].get())
        self.assertEqual(w.paused_at, paused_at)
        s.mode_vars["work"].set(True)
        s.break_var.set("25")
        s.apply_button.invoke()
        self.advance(10)
        self.assertTrue(w.state.paused)
        self.assertEqual(w.paused_at, paused_at)
        self.assertTrue(w.life.model.paused)
        self.assertEqual(w.life.model.remaining("water", self.now), remaining)
        self.assertEqual(w.life.model.remaining("rest", self.now), 1500)
        s.mode_vars["paused"].set(False)
        s.apply_button.invoke()
        self.assertFalse(w.life.model.paused)
        self.assertEqual(w.life.model.next_due("rest"), self.now + 1500)
        self.assertEqual(w.life.model.remaining("water", self.now), remaining)

    def test_observation_checkbox_does_not_unpause_the_other_mode(self):
        w = self.window
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = []
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.mode_vars["paused"].set(True)
        s.apply()
        before = w.paused_at
        self.advance(3)
        s.mode_vars["observation"].set(True)
        with patch("lulu_pet.window_styles.set_passthrough", new=Mock(return_value=None)) as native:
            s.apply()
            native.assert_called_once_with(self.root, True)
        self.assertTrue(w.observation)
        self.assertTrue(w.state.paused)
        self.assertEqual(w.paused_at, before)
        self.assertTrue(w.life.model.paused)

    def test_tray_reminders_restores_hidden_owner_and_respects_preexisting_pause(self):
        w = self.window
        w.tray = Mock(ready=True)
        for initially_paused in (False, True):
            if initially_paused:
                self.invoke(w.modes_menu, "暂停动作")
            w.tray.drain.return_value = ["toggle"]
            w._poll_tray()
            self.assertTrue(w.hidden)
            w.tray.drain.return_value = ["reminders"]
            w._poll_tray()
            self.root.update()
            self.assertFalse(w.hidden)
            self.assertEqual(w.state.paused, initially_paused)
            self.assertTrue(w.life.panel_visible())
            self.assertTrue(w.life.panel.remaining["water"].get())
            w.settings_window.close()

    def test_apply_and_revert_cancel_old_preview_timers(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        for button in (s.apply_button, s.revert_button):
            s.reminders.preview_button.invoke()
            old = w.life.preview
            self.assertIsNotNone(old)
            timer = old.job
            s.reminders.private.set(not s.reminders.private.get())
            button.invoke()
            self.assertTrue(old.closed)
            self.assertIsNone(w.life.preview)
            self.assertNotIn(timer, self.root.tk.call("after", "info"))

    def test_shortcut_targets_rest_interval_and_overview_preserves_draft(self):
        w = self.window
        self.invoke(w.reminders_menu, "自定义提醒与时长…")
        s, p = w.settings_window, w.life.panel
        self.assertEqual(p.notebook.index("current"), 1)
        self.assertIs(s.window.focus_lastfor(), p.inputs[str(p.rest_interval)][1])
        p.rest_interval.set("35")
        p.work_button.invoke()
        self.assertTrue(s.mode_vars["work"].get())
        self.assertFalse(w.state.work_mode)
        self.invoke(w.menu, "生活提醒")
        self.assertEqual(p.notebook.index("current"), 0)
        self.assertEqual(p.rest_interval.get(), "35")
        self.assertIs(s, w.settings_window)
        s.apply_button.invoke()
        self.assertTrue(w.state.work_mode)
        self.assertEqual(w.work_buddy.break_minutes, 35)
        self.assertFalse(s.dirty)

    def test_preview_explains_blocks_and_escape_first_collapses_snooze(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, p = w.settings_window, w.life.panel
        s.mode_vars["paused"].set(True)
        s.apply_button.invoke()
        p.preview_button.invoke()
        self.assertIn("暂停", p.preview_status.get())
        s.mode_vars["paused"].set(False)
        s.apply_button.invoke()
        self.advance(3)
        self.assertFalse(p.preview_status.get())
        p.preview_button.invoke()
        preview = w.life.preview
        self.assertIsNotNone(preview)
        prompt = preview.prompt
        prompt.snooze_buttons["water"].invoke()
        choice = prompt.buttons["water", "later5"]
        choice.focus_force()
        self.root.update()
        choice.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(preview.closed)
        self.assertIsNone(prompt.open_snooze)
        self.assertIs(prompt.window.focus_get(), prompt.snooze_buttons["water"])
        prompt.window.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(preview.closed)
        prompt.window.event_generate("<KeyRelease-Escape>")
        prompt.window.event_generate("<Escape>")
        self.root.update()
        self.assertTrue(preview.closed)
        self.assertTrue(w.life.panel_visible())
        s.window.focus_force()
        self.root.update()
        s.window.event_generate("<Escape>")
        self.root.update()
        self.assertTrue(w.life.panel_visible())
        s.window.event_generate("<KeyRelease-Escape>")
        s.window.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(w.life.panel_visible())

    def test_preview_completion_returns_to_editor_even_if_the_old_tab_is_hidden(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, panel = w.settings_window, w.life.panel
        panel.water_minutes.set("47")
        for switch_tab in (False, True):
            with self.subTest(switch_tab=switch_tab):
                panel.preview_button.focus_force()
                self.root.update()
                panel.preview_button.invoke()
                self.root.update()
                preview = w.life.preview
                if switch_tab:
                    s.notebook.select(0)
                    self.root.update()
                for kind in preview.pending:
                    button = preview.prompt.buttons[kind, "done"]
                    button.focus_force()
                    self.root.update()
                    button.invoke()
                    self.root.update()
                self.assertIsNone(w.life.preview)
                self.assertIs(self.root.focus_get().winfo_toplevel(), s.window)
                if not switch_tab:
                    self.assertIs(self.root.focus_get(), panel.preview_button)
                self.assertEqual(panel.water_minutes.get(), "47")
                self.assertTrue(s.dirty)

    def test_observation_does_not_accept_pet_shortcuts(self):
        w = self.window
        w.observation = True
        with patch.object(w, "_post_context_menu") as menu, patch.object(w, "_open_settings") as settings, \
                patch.object(w, "_on_close") as close:
            w._menu_shortcut(None)
            w._on_escape(None)
            menu.assert_not_called()
            close.assert_not_called()
            w._settings_shortcut(None)
            settings.assert_not_called()

    def test_escape_on_pet_during_settings_focus_transfer_only_closes_editor(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        before = w.life.model.options
        s.reminders.water_minutes.set("47")
        self.root.focus_force()
        self.root.update()
        self.assertIs(self.root.focus_get(), self.root)
        with patch.object(w, "close") as close:
            self.root.event_generate("<Escape>")
            self.root.update()
            self.assertIsNone(w.settings_window)
            self.assertEqual(w.life.model.options, before)
            self.root.event_generate("<Escape>")
            close.assert_not_called()
            self.root.event_generate("<KeyRelease-Escape>")
            self.root.event_generate("<Escape>")
            close.assert_called_once_with()

    def test_escape_returned_to_parent_dismisses_preview_before_draft(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.reminders.water_minutes.set("47")
        s.reminders.preview_button.invoke()
        self.root.update()
        self.assertIsNotNone(w.life.preview)
        with patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
        self.assertIsNone(w.life.preview)
        self.assertIs(w.settings_window, s)
        self.assertEqual(s.reminders.water_minutes.get(), "47")
        self.assertTrue(s.dirty)

    def test_escape_watch_sleeps_while_unfocused_and_resumes_only_for_a_held_key(self):
        from lulu_pet import window_styles
        if window_styles.os.name != "nt":
            self.skipTest("Win32 input queue")
        from ctypes import WinDLL, wintypes
        user = WinDLL("user32")
        user.SetFocus.argtypes, user.SetFocus.restype = [wintypes.HWND], wintypes.HWND
        w = self.window
        self.root.deiconify()
        w.label.focus_force()
        self.root.update()
        with patch.object(w, "_on_close", new=Mock(return_value=None)) as close, \
                patch.object(window_styles._mouse_api(), "GetKeyState", return_value=-32768) as key:
            w.label.event_generate("<Escape>")
            close.assert_called_once()
            user.SetFocus(None)
            self.root.after(80, self.root.quit)
            self.root.mainloop()
            self.assertFalse(self.root.tk.call("focus"))
            self.assertIsNone(self.root._lulu_escape_job)
            self.assertTrue(self.root._lulu_escape_native)
            w.label.focus_force()
            self.root.update()
            self.assertIsNotNone(self.root._lulu_escape_job)
            w.label.event_generate("<Escape>")
            close.assert_called_once()
            key.return_value = 0
            self.root.after(80, self.root.quit)
            self.root.mainloop()
            self.assertIsNone(self.root._lulu_escape_job)
            self.assertFalse(self.root._lulu_escape_held)

    def test_missed_escape_release_rearms_without_another_focus_change(self):
        from lulu_pet import window_styles
        if window_styles.os.name != "nt":
            self.skipTest("Win32 input queue")
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, panel = w.settings_window, w.life.panel
        panel.preview_button.invoke()
        self.root.update()
        target = w.life.preview.prompt.buttons["water", "done"]
        target.focus_force()
        self.root.update()
        with patch.object(window_styles._mouse_api(), "GetKeyState", return_value=-32768) as key:
            target.event_generate("<Escape>")
            self.root.update()
            self.assertIs(self.root.focus_get(), panel.preview_button)
            for pressed in (True, False):
                key.return_value = -32768 if pressed else 0
                self.root.after(70, self.root.quit)
                self.root.mainloop()
                self.assertEqual(self.root._lulu_escape_held, pressed)
                self.assertIs(self.root.focus_get(), panel.preview_button)
            self.assertIsNone(self.root._lulu_escape_job)
            panel.preview_button.event_generate("<Escape>")
            self.root.update()
            self.assertTrue(s.closed)
            self.assertFalse(w.closed)

    def test_preview_escape_returns_to_its_control_and_a_missed_native_release_can_recover(self):
        from lulu_pet import window_styles
        if window_styles.os.name != "nt":
            self.skipTest("Win32 input queue")
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, panel = w.settings_window, w.life.panel
        panel.water_minutes.set("47")
        for button in (panel.preview_button, *panel.size_buttons.values()):
            with self.subTest(control=button):
                button.focus_force()
                self.root.update()
                button.invoke()
                self.root.update()
                preview = w.life.preview
                self.assertIsNotNone(preview)
                target = preview.prompt.buttons["water", "done"]
                target.focus_force()
                self.root.update()
                with patch.object(window_styles._mouse_api(), "GetKeyState", return_value=-32768) as state:
                    target.event_generate("<Escape>")
                    self.root.update()
                    self.assertTrue(preview.closed)
                    self.assertIs(self.root.focus_get(), button)
                    button.event_generate("<Escape>")
                    self.assertFalse(s.closed)
                    # The release was delivered outside Tk. Return focus
                    # to the ancestor notebook with the native key now up.
                    state.return_value = 0
                    s.notebook.focus_force()
                    self.root.update()
                    self.assertFalse(self.root._lulu_escape_held)
                self.assertEqual(panel.water_minutes.get(), "47")
                self.assertTrue(s.dirty)
        s.notebook.event_generate("<Escape>")
        self.root.update()
        self.assertTrue(s.closed)
        self.assertEqual(w.life.model.options.water_minutes, 60)

    def test_calendar_draft_predicts_the_saved_day_and_never_changes_live_reminders(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        local = datetime(2026, 12, 27, 23, 35).astimezone()  # Sunday
        w.life.model.last_local = local
        w.life.model.last_wall = local.timestamp()
        before = deepcopy(w.life.model.__dict__)
        s, p = w.settings_window, w.life.panel
        p.notebook.select(2)
        self.root.update()
        p.extra_enabled["meal"].set(True)
        p.calendar_times["meal"].set("１２：３０")
        p.day_presets["meal", "周末"].invoke()
        p.extra_enabled["work_end"].set(True)
        self.assertEqual(p.date_hints["meal"].cget("text"), "应用后 · 下周六")
        self.assertEqual(p.date_hints["work_end"].cget("text"), "应用后 · 明天")
        self.assertEqual(p.day_presets["meal", "周末"].cget("style"), "Selected.LuluSettings.TButton")
        self.assertNotIn("Selected", str(p.day_presets["meal", "每天"].cget("style")))
        p.calendar_days["meal"][2].set(True)
        self.assertEqual(p.date_hints["meal"].cget("text"), "应用后 · 下周三")
        self.assertFalse(any("Selected" in str(b.cget("style")) for (key, _), b in p.day_presets.items()
                             if key == "meal"))
        self.assertEqual(w.life.model.__dict__, before)
        self.assertEqual(p.remaining["meal"].get(), "关闭")
        # Applying and refreshing both derive the local date from wall time.
        # Keep them on the same Sunday as the draft, even across a real midnight.
        with patch("lulu_pet.life_controller.time.time", return_value=local.timestamp()):
            s.apply_button.invoke()
            self.root.update()
        self.assertFalse(s.dirty)
        self.assertEqual(p.calendar_times["meal"].get(), "12:30")
        self.assertEqual(p.date_hints["meal"].cget("text"), "下次 · 下周三")
        self.assertEqual(w.life.model.options.meal_days, (2, 5, 6))
        self.assertIn("下周三", p.remaining["meal"].get())
        self.assertIn("12:30", p.remaining["meal"].get())

    def test_interval_hours_and_invalid_calendar_fields_explain_only_the_current_draft(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, p = w.settings_window, w.life.panel
        before = deepcopy(w.life.model.__dict__)
        p.schedule.set(True)
        p.start.set("22:30")
        p.end.set("06:20")
        self.assertEqual(p.hours_hint.cget("text"), "次日结束")
        self.assertIn("开始日", p.weekday_check.cget("text"))
        p.end.set("22:30")
        self.assertEqual(p.hours_hint.cget("text"), "全天")
        p.end.set("23:45")
        self.assertEqual(p.hours_hint.cget("text"), "当天结束")
        p.extra_enabled["meal"].set(True)
        for day in p.calendar_days["meal"]:
            day.set(False)
        self.assertIn("一天", p.date_hints["meal"].cget("text"))
        p.day_presets["meal", "每天"].invoke()
        p.calendar_times["meal"].set("24:00")
        self.assertIn("检查时间", p.date_hints["meal"].cget("text"))
        self.assertFalse(s.error_var.get())
        s.revert()
        self.assertFalse(s.dirty)
        self.assertEqual(p.date_hints["meal"].cget("text"), "未开启")
        self.assertEqual(w.life.model.__dict__, before)

    def test_interval_warning_uses_only_enabled_drafts_and_excludes_the_end_minute(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, p = w.settings_window, w.life.panel
        before = deepcopy(w.life.model.__dict__)
        p.start.set("２３３０")
        p.end.set("030")
        p.water_minutes.set("６０")
        p.toilet_minutes.set("59")
        p.extra_enabled["move"].set(True)
        p.extra_minutes["move"].set("75")
        p.rest_interval.set("90")
        self.assertFalse(p.interval_hint.cget("text"))
        p.schedule.set(True)
        note = p.interval_hint.cget("text")
        self.assertIn("60 分钟", note)
        self.assertIn("喝水", note)
        self.assertIn("起来活动", note)
        self.assertNotIn("工作休息", note)
        self.assertNotIn("如厕", note)
        self.assertNotIn("远眺", note)
        self.assertNotIn("喝水", p.extra_interval_hint.cget("text"))
        self.assertIn("起来活动", p.extra_interval_hint.cget("text"))
        s.mode_vars["work"].set(True)
        self.assertIn("工作休息", p.interval_hint.cget("text"))
        p.rest_interval.set("0")
        p.extra_enabled["move"].set(False)
        p.water_minutes.set("59")
        self.assertNotIn("喝水", p.interval_hint.cget("text"))
        self.assertIn("重新计时", p.interval_hint.cget("text"))
        self.assertFalse(p.extra_interval_hint.cget("text"))
        p.toilet_minutes.set("90")
        p.private.set(True)
        self.assertIn("起身", p.interval_hint.cget("text"))
        self.assertNotIn("如厕", p.interval_hint.cget("text"))
        p.end.set("23:31")
        self.assertIn("请延长时段", p.interval_hint.cget("text"))
        for end in ("23:30", "00:", "07:30"):
            p.end.set(end)
            self.assertFalse(p.interval_hint.cget("text"))
        s.revert()
        self.assertEqual(w.life.model.__dict__, before)
        self.assertFalse(s.dirty)

    def test_undo_one_day_preset_does_not_enable_or_change_the_other_schedule(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, p = w.settings_window, w.life.panel
        p.day_presets["meal", "周末"].invoke()
        p.day_presets["work_end", "每天"].invoke()
        self.assertEqual(p.values()[0].meal_days, (5, 6))
        self.assertEqual(p.values()[0].work_end_days, tuple(range(7)))
        self.assertFalse(p.values()[0].meal_enabled)
        self.assertFalse(p.values()[0].work_end_enabled)
        self.assertEqual(w.life.model.options.meal_days, tuple(range(7)))
        s.revert_button.invoke()
        self.assertEqual(p.values()[0], w.life.model.options)

    def test_cross_page_apply_persists_one_complete_snapshot(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        with TemporaryDirectory() as folder:
            path = Path(folder)/"profile.json"
            with patch.object(w, "settings_path", path), patch(
                    "lulu_pet.pet_window.save_preferences", wraps=save_preferences) as save:
                s.size_var.set(80)
                s.reduced_var.set(True)
                s.frequency_box.current(2)
                s.mode_vars["work"].set(True)
                s.break_var.set("35")
                s.rest_var.set("10")
                s.reminders.extra_enabled["meal"].set(True)
                s.reminders.day_presets["meal", "周末"].invoke()
                s.apply()
                actual = load_preferences(path)
                self.assertEqual(actual.size_percent, 80)
                self.assertTrue(actual.behavior.reduced_motion)
                self.assertEqual(actual.interaction_frequency, "lively")
                self.assertTrue(actual.work_mode)
                self.assertEqual((actual.break_minutes, actual.rest_minutes), (35, 10))
                self.assertTrue(actual.life_reminders.meal_enabled)
                self.assertEqual(actual.life_reminders.meal_days, (5, 6))
                self.assertEqual(save.call_count, 1)
                s.apply()
                self.assertEqual(save.call_count, 1)
                s.size_var.set(120)
                s.rest_var.set("31")
                s.apply()
                self.assertEqual(save.call_count, 1)
                self.assertEqual(load_preferences(path), actual)

    def test_failed_write_can_be_retried_without_reapplying_actions(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        with TemporaryDirectory() as folder:
            path = Path(folder)/"profile.json"
            with patch.object(w, "settings_path", path), patch.object(s, "on_apply", new=Mock(wraps=s.on_apply)) as resize:
                s.size_buttons[120].invoke()
                with patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "blocked")):
                    with self.assertLogs("lulu_pet.pet_window", level="WARNING"):
                        s.apply_button.invoke()
                self.assertFalse(path.exists())
                self.assertEqual(w.size_percent, 120)
                self.assertIn("未保存", s.error_var.get())
                self.assertFalse(s.feedback_var.get())
                self.assertFalse(s.dirty)
                s.apply_button.invoke()
                resize.assert_called_once()
                self.assertFalse(s.error_var.get())
                self.assertIn("已保存", s.feedback_var.get())
                self.assertEqual(load_preferences(path).size_percent, 120)

    def test_failed_manual_record_can_retry_after_reopening_without_resetting_the_timer(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            with (patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "locked")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                w.life.panel.done_buttons["water"].invoke()
                deadline = w.life.model.next_due("water")
                self.assertTrue(w.settings_window.unsaved)
                self.assertFalse(w.settings_window.dirty)
                self.assertIn("未保存", w.settings_window.message.cget("text"))
                w.settings_window.close()
                self.invoke(w.menu, "生活提醒")
                self.assertTrue(w.settings_window.unsaved)
                self.assertIn("未保存", w.settings_window.message.cget("text"))
                self.assertFalse(w.settings_path.exists())
            self.now += 3
            w.settings_window.apply_button.invoke()
            self.assertFalse(w.settings_window.unsaved)
            self.assertFalse(w._preference_write_pending)
            self.assertIn("已保存", w.settings_window.message.cget("text"))
            self.assertEqual(w.life.model.next_due("water"), deadline)
            saved = load_preferences(w.settings_path).reminder_state
            self.assertAlmostEqual(saved.water_due-saved.saved_at, deadline-self.now, places=4)

    def test_an_unrecognized_profile_is_untouched_on_apply_checkpoint_and_close(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            original = b'{"version":4,"size_percent":140}'
            w.settings_path.write_bytes(original)
            with self.assertLogs("lulu_pet.pet_window", level="WARNING"):
                w.life.persist(self.now)
            s = w.settings_window
            self.assertEqual(w.settings_path.read_bytes(), original)
            self.assertTrue(s.unsaved)
            self.assertIn("重启", s.message.cget("text"))
            self.assertNotIn("重试", s.message.cget("text"))
            s.size_var.set(80)
            s.apply()
            self.assertEqual(w.size_percent, 80)
            self.assertIn("重启", s.message.cget("text"))
            self.assertEqual(w.settings_path.read_bytes(), original)
            s.close()
            self.invoke(w.menu, "生活提醒")
            self.assertIn("重启", w.settings_window.message.cget("text"))
            w.close()
            self.assertEqual(w.settings_path.read_bytes(), original)

    def test_a_transient_read_error_after_startup_does_not_discard_the_loaded_profile(self):
        from lulu_pet.preferences import Preferences, PreferencesError

        w = self.window
        self.invoke(w.menu, "生活提醒")
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            save_preferences(w.settings_path, Preferences(size_percent=140))
            original = w.settings_path.read_bytes()
            def blocked(*args, **kwargs):
                raise PreferencesError("temporarily blocked") from PermissionError("busy")

            with (patch("lulu_pet.pet_window.load_preferences", new=blocked),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                w.life.persist(self.now)
            self.assertIn("重试", w.settings_window.message.cget("text"))
            self.assertEqual(w.settings_path.read_bytes(), original)
            w.settings_window.apply()
            self.assertFalse(w.settings_window.unsaved)
            self.assertIn("已保存", w.settings_window.message.cget("text"))
            self.assertEqual(load_preferences(w.settings_path).size_percent, w.size_percent)

    def test_a_later_checkpoint_clears_only_the_write_warning_and_keeps_invalid_input(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            with (patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "locked")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                s.reminders.mute_buttons[30].invoke()
                self.assertTrue(s.unsaved)
                s.reminders.water_minutes.set("0")
                s.apply()
                error = s.error_var.get()
                self.assertIn("喝水", error)
            w.life.persist(self.now)
            self.assertFalse(s.unsaved)
            self.assertEqual(s.error_var.get(), error)
            self.assertEqual(s.message.cget("text"), error)
            self.assertEqual(s.reminders.water_minutes.get(), "0")
            self.assertTrue(s.dirty)
            saved = load_preferences(w.settings_path)
            self.assertEqual(saved.life_reminders.water_minutes, 60)
            self.assertEqual(saved.reminder_state.mute_until, w.life.model.muted_until)

    def test_immediate_save_recovers_a_previous_apply_warning_without_losing_a_new_draft(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            s.size_buttons[120].invoke()
            with (patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "locked")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                s.apply()
            self.assertTrue(s.unsaved)
            self.assertIn("未保存", s.error_var.get())
            s.reminders.water_minutes.set("35")
            self.assertIn("未保存", s.message.cget("text"))
            s.reminders.done_buttons["water"].invoke()
            self.assertFalse(s.unsaved)
            self.assertTrue(s.dirty)
            self.assertIn("未应用", s.message.cget("text"))
            self.assertEqual(s.reminders.water_minutes.get(), "35")
            saved = load_preferences(w.settings_path)
            self.assertEqual(saved.size_percent, 120)
            self.assertEqual(saved.life_reminders.water_minutes, 60)

    def test_validation_and_failed_write_both_remain_visible_until_recovered(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        with TemporaryDirectory() as folder, patch.object(w, "settings_path", Path(folder)/"profile.json"):
            s.reminders.water_minutes.set("0")
            s.apply()
            error = s.error_var.get()
            self.assertIn("喝水", error)
            s.reminders.notebook.select(0)
            self.root.update()
            with (patch("lulu_pet.pet_window.save_preferences", new=fail_call(PermissionError, "locked")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                s.reminders.done_buttons["water"].invoke()
                self.root.update()
            self.assertIn("未保存", s.message.cget("text"))
            self.assertIn(error, s.message.cget("text"))
            self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
            self.assertEqual(s.reminders.water_minutes.get(), "0")
            self.assertTrue(s.dirty)
            w.life.persist(self.now)
            self.assertEqual(s.message.cget("text"), error)

    def test_away_work_edits_count_from_return_without_double_freeze(self):
        w = self.window
        w.life.away = True
        w.life.tick(self.now)
        self.assertTrue(w.life.model.paused)
        self.now += 900
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.mode_vars["work"].set(True)
        s.break_var.set("25")
        s.apply_button.invoke()
        self.assertTrue(w.life.away)
        self.assertEqual(w.life.model.remaining("rest", self.now), 1500)
        self.now += 5
        w.life.panel.back_button.invoke()
        self.assertFalse(w.life.away)
        self.assertEqual(w.life.model.next_due("rest"), self.now+1500)

    def test_quiet_interval_edit_counts_from_resume(self):
        w = self.window
        self.invoke(w.modes_menu, "安静模式")
        self.assertTrue(w.life.model.paused)
        self.now += 240
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.mode_vars["work"].set(True)
        s.break_var.set("25")
        s.apply()
        self.assertEqual(w.life.model.remaining("rest", self.now), 1500)
        self.now += 2
        s.mode_vars["quiet"].set(False)
        s.apply()
        self.assertEqual(w.life.model.next_due("rest"), self.now+1500)

    def test_noop_apply_retires_preview_of_a_discarded_draft(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.reminders.private.set(True)
        s.reminders.preview_button.invoke()
        old = w.life.preview
        self.assertTrue(old.private)
        timer = old.job
        s.reminders.private.set(False)
        s.apply()
        self.assertTrue(old.closed)
        self.assertNotIn(timer, self.root.tk.call("after", "info"))
        self.assertFalse(w.life.model.options.private_toilet)

    def test_hidden_monitor_removal_rebinds_existing_editor_and_preserves_error(self):
        w = self.window
        w._apply_desktop_options(100, "left", True, False)
        self.root.update()
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.rest_var.set("31")
        s.apply()
        self.assertTrue(s.error_var.get())
        w._toggle_hidden()
        self.root.update()
        self.region = type(self.region)((self.region.primary,))
        w.next_display_check = 0
        w._refresh_displays(self.now)
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = ["reminders"]
        w._poll_tray()
        self.root.update()
        self.assertIs(s, w.settings_window)
        self.assertEqual(s.ids, ["main"])
        self.assertEqual(s.current_desktop[1], "main")
        self.assertGreaterEqual(s.window.winfo_x(), 0)
        self.assertTrue(s.error_var.get())
        self.assertEqual(s.rest_var.get(), "31")

    def test_hiding_does_not_turn_a_drafted_pause_into_a_temporary_applied_value(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.mode_vars["paused"].set(True)
        self.assertTrue(s.dirty)
        w._toggle_hidden()
        self.root.update()
        self.assertTrue(w.hidden and w.state.paused)
        w._toggle_hidden()
        self.root.update()
        w.life.tick(self.now)
        self.assertFalse(w.state.paused)
        self.assertTrue(s.mode_vars["paused"].get())
        self.assertTrue(s.dirty)
        s.apply()
        self.assertTrue(w.state.paused)
        self.assertFalse(s.dirty)

    def test_companion_preview_explains_when_a_work_break_cannot_fit(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s, p = w.settings_window, w.life.panel
        before = deepcopy(w.life.model.__dict__)
        initial = s.mode_summary.get()
        s.mode_vars["work"].set(True)
        p.rest_interval.set("90")
        p.start.set("23:30")
        p.end.set("00:30")
        p.schedule.set(True)
        for text in (s.mode_summary.get(), p.work_button.cget("text")):
            self.assertIn("短于 60 分钟", text)
            self.assertNotIn("每 90 分钟", text)
        p.rest_interval.set("60")
        self.assertIn("短于 60 分钟", s.mode_summary.get())
        p.rest_interval.set("59")
        self.assertIn("休息间隔 59 分钟", s.mode_summary.get())
        self.assertIn("每 59 分钟", p.work_button.cget("text"))
        p.end.set("23:31")
        self.assertIn("延长", s.mode_summary.get())
        self.assertIn("延长", p.work_button.cget("text"))
        p.end.set("23:")
        self.assertIn("请检查提醒时段", s.mode_summary.get())
        p.end.set("23:30")
        self.assertIn("休息间隔 59 分钟", s.mode_summary.get())
        p.rest_interval.set("0")
        self.assertIn("未开启休息提醒", s.mode_summary.get())
        s.revert()
        self.assertEqual(s.mode_summary.get(), initial)
        self.assertFalse(s.dirty)
        self.assertEqual(w.life.model.__dict__, before)

    def test_only_editing_the_work_window_marks_its_summary_as_a_draft(self):
        w = self.window
        w._open_settings("companion")
        s, p = w.settings_window, w.life.panel
        s.mode_vars["work"].set(True)
        p.rest_interval.set("60")
        s.apply()
        self.assertIn("当前", s.mode_summary.get())
        p.start.set("09:00")
        p.end.set("10:00")
        p.schedule.set(True)
        self.assertIn("应用后", s.mode_summary.get())
        self.assertIn("短于 60 分钟", s.mode_summary.get())
        self.assertFalse(w.life.model.options.schedule_enabled)
        s.apply()
        self.assertNotIn("应用后", s.mode_summary.get())
        self.assertIn("短于 60 分钟", s.mode_summary.get())
        self.assertTrue(w.life.model.options.schedule_enabled)
        self.assertEqual(w.work_buddy.break_minutes, 60)

    def test_weekday_only_and_incomplete_hours_match_the_apply_rules(self):
        w = self.window
        w._open_settings("companion")
        s, p = w.settings_window, w.life.panel
        s.mode_vars["work"].set(True)
        p.rest_interval.set("35")
        s.apply()
        p.weekdays.set(True)
        self.assertIn("应用后", s.mode_summary.get())
        self.assertFalse(w.life.model.options.weekdays_only)
        s.revert()
        self.assertNotIn("应用后", s.mode_summary.get())
        self.assertFalse(p.weekdays.get())
        p.weekdays.set(True)
        s.apply()
        self.assertNotIn("应用后", s.mode_summary.get())
        self.assertTrue(w.life.model.options.weekdays_only)
        p.schedule.set(True)
        p.end.set("23:")
        p.schedule.set(False)
        self.assertIn("请检查提醒时段", s.mode_summary.get())
        self.assertIn("请检查提醒时段", p.work_button.cget("text"))
        self.assertIn("检查时间", p.hours_hint.cget("text"))
        s.apply()
        self.assertTrue(s.dirty)
        self.assertEqual(p.end.get(), "23:")
        p.end.set("23:30")
        self.assertIn("每 35 分钟", p.work_button.cget("text"))
        s.apply()
        self.assertFalse(s.dirty)
        self.assertEqual(w.life.model.options.end_minute, 23*60+30)

    def test_dragging_across_monitors_rebases_the_untouched_screen_choice(self):
        from types import SimpleNamespace
        w = self.window
        w.confine_screen = False
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        s.size_var.set(120)
        event = desktop_tests.DesktopWindowV3Tests.event(self, 112, 145)
        moved = SimpleNamespace(x_root=-490, y_root=300)
        w._on_press(event)
        self.now += .07
        w._on_drag(moved)
        self.now += .3
        w._on_release(moved)
        self.root.update_idletasks()
        self.assertEqual(w.display_id, "left")
        self.assertEqual(s.ids[s.display_box.current()], "left")
        self.assertEqual(s.size_var.get(), 120)
        s.apply_button.invoke()
        self.root.update_idletasks()
        self.assertEqual(w.display_id, "left")
        self.assertLess(w.root.winfo_x(), 0)

    def test_size_drag_keeps_the_final_draft_live_and_paints_once_per_idle_cycle(self):
        w = self.window
        w._open_settings()
        self.root.update()
        s = w.settings_window
        with (patch.object(s, "_draw_size", new=Mock(wraps=s._draw_size)) as paint,
              patch.object(s.reminders, "refresh_schedule", new=Mock(wraps=s.reminders.refresh_schedule)) as dates):
            for percent in (121, 118, 105, 100, 92, 80, 80.2):
                s.size_var.set(percent)
                self.assertEqual(s.size_text.get(), f"{round(percent)}%")
                self.assertEqual(s.dirty, round(percent) != 100)
            dates.assert_not_called()
            self.assertEqual(w.size_percent, 100)
            self.root.update_idletasks()
            paint.assert_called_once()
            self.assertEqual(s._preview_key[2], 80)
            self.assertEqual(s.size_buttons[80].cget("style"), "Selected.LuluSettings.TButton")
            self.assertEqual(s.size_buttons[100].cget("style"), "LuluSettings.TButton")
        s.size_var.set(113)
        s.apply()
        self.assertEqual(w.size_percent, 113)
        self.root.update()
        self.assertEqual(s._preview_key[2], 113)
        self.assertFalse(s.dirty)
        self.assertTrue(s.revert_button.instate(["disabled"]))

    def test_size_preview_does_not_outlive_a_window_closed_before_idle(self):
        w = self.window
        w._open_settings()
        self.root.update()
        s = w.settings_window
        s.size_var.set(125)
        job = s._preview_job
        self.assertIn(job, self.root.tk.call("after", "info"))
        s.close()
        self.assertNotIn(job, self.root.tk.call("after", "info"))
        self.root.update()
        self.assertEqual(w.size_percent, 100)

    def test_escape_cancels_preview_and_queued_submit_before_deferred_destruction(self):
        w = self.window
        w._open_settings()
        self.root.update()
        s = w.settings_window
        s.size_var.set(125)
        s.reminders.water_minutes.set("47")
        job = s._preview_job
        self.assertIn(job, self.root.tk.call("after", "info"))
        with (patch.object(s, "_draw_size", new=Mock(wraps=s._draw_size)) as paint,
              patch.object(s, "on_apply", new=Mock(wraps=s.on_apply)) as apply,
              patch.object(s, "on_reminders", new=Mock(wraps=s.on_reminders)) as timers):
            self.root.after(0, s.apply)
            s.close(escape=True)
            self.assertTrue(s.closed)
            pending = self.root.tk.call("after", "info")
            self.root.update()
            self.assertNotIn(job, pending)
            self.assertFalse(s.window.winfo_exists())
            self.assertEqual(w.size_percent, 100)
            self.assertEqual(w.life.model.options.water_minutes, 60)
            paint.assert_not_called()
            apply.assert_not_called()
            timers.assert_not_called()

    def test_late_editor_actions_cannot_override_escape_or_restore_focus_to_the_retired_window(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        before = w.life.model.next_due("water")
        s.reminders.water_minutes.set("47")
        s.close(escape=True)
        self.assertTrue(s.window.winfo_exists())
        with patch.object(s.notebook, "focus_set") as focus:
            s._page_key("companion")
            s.reminders.done_buttons["water"].invoke()
            s.reminders.mute_buttons[30].invoke()
            s.revert_button.invoke()
            s.apply_button.invoke()
            self.assertEqual(s.reminders.water_minutes.get(), "47")
            self.assertEqual(w.life.model.next_due("water"), before)
            self.assertIsNone(w.life.model.muted_until)
            focus.assert_not_called()
        self.root.update()
        self.assertFalse(s.window.winfo_exists())

    def test_keyboard_shortcuts_are_local_and_preserve_drafts(self):
        from lulu_pet.window_styles import MACOS
        mod = "Command" if MACOS else "Control"
        w = self.window
        w.label.focus_force()
        self.root.update()
        w.label.event_generate(f"<{mod}-comma>")
        self.root.update()
        self.assertTrue(w._settings_visible())
        s = w.settings_window
        s.window.focus_force()
        self.root.update()
        s.size_buttons[120].invoke()
        for number, page in ((3, "reminders"), (2, "companion"), (1, "appearance")):
            s.window.focus_get().event_generate(f"<{mod}-Key-{number}>")
            self.root.update()
            self.assertEqual(s.notebook.select(), str(s.pages[page]))
            self.assertIs(s.window.focus_get(), s.notebook)
            self.assertEqual(s.size_var.get(), 120)
        self.assertTrue(s.dirty)
        self.assertEqual(w.size_percent, 100)
        s.notebook.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(w._settings_visible())
        w.label.focus_force()
        self.root.update()
        with patch.object(w, "close") as close:
            w.label.event_generate("<Escape>")
            self.root.update()
            close.assert_not_called()
            w.label.event_generate("<KeyRelease-Escape>")
            w.label.event_generate("<Escape>")
            close.assert_called_once_with()
        self.assertFalse(w.closed)
        self.assertEqual(w.size_percent, 100)

    def test_escape_retires_the_editor_before_a_same_turn_reopen_and_drains_queued_release(self):
        w = self.window
        self.invoke(w.menu, "生活提醒")
        old = w.settings_window
        old.notebook.focus_force()
        self.root.update()
        old.notebook.event_generate("<Escape>")
        self.assertTrue(old.closed)
        self.assertIsNone(w.settings_window)
        self.assertFalse(old.window.winfo_viewable())
        self.assertTrue(old.window.winfo_exists())
        self.root.event_generate("<KeyRelease-Escape>")
        w._open_settings()
        current = w.settings_window
        self.root.update()
        self.assertIsNot(current, old)
        self.assertFalse(old.window.winfo_exists())
        self.assertTrue(current.window.winfo_viewable())
        self.assertFalse(w.closed)

    def test_new_windows_check_for_a_lost_escape_release_without_rearming_a_held_key(self):
        from lulu_pet import window_styles
        if window_styles.os.name != "nt":
            self.skipTest("Win32 input queue")
        for down in (True, False):
            with self.subTest(down=down), patch.object(self.root, "report_callback_exception") as errors:
                self.root._lulu_escape_held = True
                with patch.object(window_styles._mouse_api(), "GetKeyState", return_value=-32768 if down else 0):
                    self.window._open_settings()
                    s = self.window.settings_window
                    s.notebook.focus_force()
                    self.root.update()
                    s.notebook.event_generate("<Escape>")
                    self.root.update()
                    self.assertEqual(s.closed, not down)
                if down:
                    s.notebook.event_generate("<KeyRelease-Escape>")
                    s.close()
                self.assertFalse(self.window.closed)
                errors.assert_not_called()

    def test_closed_editors_and_preview_traces_are_collectible_while_pet_lives(self):
        w = self.window
        interp = self.root.tk
        def variables():
            return set(map(str, interp.splitlist(interp.call("info", "globals", "PY_VAR*"))))

        before = variables()
        references = []
        for i in range(4):
            self.invoke(w.menu, "生活提醒")
            editor = w.settings_window
            references.extend((ref(editor), ref(editor.reminders)))
            editor.reminders.preview_button.invoke()
            preview = w.life.preview
            self.assertIsNotNone(preview)
            timer = preview.job
            if i % 2:
                editor.close_button.invoke()
            else:
                editor.close()
            self.root.update()
            self.assertTrue(preview.closed)
            self.assertNotIn(timer, interp.call("after", "info"))
            self.assertIsNone(w.life.panel)
            self.assertIsNone(w.settings_window)
            del editor, preview
        gc.collect()
        self.assertTrue(all(reference() is None for reference in references))
        self.assertFalse(variables() - before)

    def test_hidden_monitor_removal_is_applied_on_simple_tray_restore(self):
        w = self.window
        w._apply_desktop_options(100, "left", True, False)
        self.root.update()
        self.invoke(w.menu, "生活提醒")
        s = w.settings_window
        w._toggle_hidden()
        self.root.update()
        self.region = type(self.region)((self.region.primary,))
        w.next_display_check = 0
        w._refresh_displays(self.now)
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = ["restore"]
        w._poll_tray()
        self.root.update()
        self.assertIs(s, w.settings_window)
        self.assertEqual(s.ids, ["main"])
        self.assertEqual(s.current_desktop[1], "main")
        self.assertGreaterEqual(s.window.winfo_x(), 0)
        self.assertTrue(s.window.winfo_viewable())

    def test_changing_quiet_while_paused_does_not_clear_pose_or_shift_work_twice(self):
        w = self.window
        w.companion = begin(w.companion, Action.HAT, self.now)
        self.advance(.2)
        self.invoke(w.modes_menu, "暂停动作")
        self.invoke(w.menu, "生活提醒")
        before = w.display_frame
        age = w.paused_at-w.companion.started_at
        s = w.settings_window
        self.now += 300
        s.mode_vars["quiet"].set(True)
        s.apply()
        self.assertTrue(w.state.paused)
        self.assertTrue(w.state.quiet_mode)
        self.assertIs(w.display_frame, before)
        self.assertEqual(w.companion.action, Action.HAT)
        self.assertAlmostEqual(w.paused_at-w.companion.started_at, age)
        self.now += 30
        s.mode_vars["paused"].set(False)
        s.mode_vars["quiet"].set(False)
        s.apply()
        self.assertFalse(w.state.paused)
        self.assertFalse(w.state.quiet_mode)
        self.assertAlmostEqual(w.companion.next_habit_at, self.now+w.frequency.habit)
        self.assertAlmostEqual(w.work_buddy.next_action_at, self.now+w.frequency.work)

    def test_first_menu_open_reveals_rest_field_on_a_short_display(self):
        from test_settings_interactions import region_for
        w = self.window
        self.region = w.region = region_for("main", width=860, height=360)
        self.invoke(w.reminders_menu, "自定义提醒与时长…")
        s = w.settings_window
        page = s.pages["reminders"]
        field = s.reminders.inputs[str(s.break_var)][1]
        self.assertIs(s.window.focus_lastfor(), field)
        self.assertTrue(page.vertical.winfo_ismapped())
        self.assertGreaterEqual(field.winfo_rooty(), page.canvas.winfo_rooty())
        self.assertLessEqual(field.winfo_rooty()+field.winfo_height(),
                             page.canvas.winfo_rooty()+page.canvas.winfo_height())
