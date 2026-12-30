"""Read the companion hints without playing a gesture or applying a draft."""

from unittest import TestCase
from unittest.mock import patch

import test_desktop_window_v3 as desktop
from test_settings_interactions import region_for


class InteractionGuideTests(TestCase):
    setUp = desktop.DesktopWindowV3Tests.setUp
    tearDown = desktop.DesktopWindowV3Tests.tearDown

    def open(self):
        self.window._open_settings("companion")
        self.root.update()
        self.settings = self.window.settings_window
        self.page = self.settings.pages["companion"]
        return self.settings.guide

    def visible(self, widget):
        view = self.page.canvas
        x = widget.winfo_rootx() - view.winfo_rootx()
        y = widget.winfo_rooty() - view.winfo_rooty()
        return (widget.winfo_ismapped() and 0 <= x and x+widget.winfo_width() <= view.winfo_width()
                and 0 <= y and y+widget.winfo_height() <= view.winfo_height())

    def test_disclosure_never_runs_a_story_or_applies_a_draft(self):
        w = self.window
        guide = self.open()
        s = self.settings
        live = w.companion, w.bond, w.preferences
        self.assertFalse(guide.expanded)
        self.assertIsNone(guide.photo)
        self.assertFalse(s.dirty)
        s.size_var.set(120)
        with patch.object(w, "_persist_preferences") as save:
            guide.button.invoke()
            self.root.update()
            self.assertIs(w.settings_window, s)
            self.assertIs(s.window.focus_get(), guide.button)
            self.assertTrue(guide.expanded)
            self.assertTrue(self.visible(guide.instructions[0]))
            self.assertFalse(s.record.expanded)
            self.assertEqual(len(guide.instructions), 6)
            self.assertEqual(guide.instructions[1].cget("text").replace("\n", ""), "在河豚包上停半秒。")
            self.assertIn("日常陪伴", guide.hint.cget("text").replace("\n", ""))
            s.record.button.invoke()
            self.root.update()
            self.assertTrue(s.record.expanded)
            self.assertTrue(guide.expanded)
            guide.button.invoke()
            self.root.update()
            self.assertFalse(guide.expanded)
            self.assertTrue(s.record.expanded)
            self.assertEqual(s.size_var.get(), 120)
            self.assertTrue(s.dirty)
            self.assertEqual((w.companion, w.bond, w.preferences), live)
            self.assertFalse(w.game_busy)
            save.assert_not_called()

    def test_keyboard_can_read_every_instruction_on_a_small_high_dpi_screen(self):
        prior = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 2*96/72)
        try:
            self.region = self.window.region = region_for("main", width=450, height=535, scale=2.)
            guide = self.open()
            s = self.settings
            s.size_var.set(120)
            guide.button.focus_force()
            self.root.update()
            for key, expanded in (("space", True), ("Return", False)):
                for _ in range(3):
                    guide.button.event_generate("<KeyPress-"+key+">")
                    self.root.update()
                guide.button.event_generate("<KeyRelease-"+key+">")
                self.root.update()
                self.assertEqual(guide.expanded, expanded)
                self.assertIs(s.window.focus_get(), guide.button)
                self.assertTrue(self.visible(guide.button))
                self.assertFalse(self.page.horizontal.winfo_ismapped())
                if not expanded:
                    continue
                self.assertFalse(guide.picture.winfo_ismapped())
                self.assertTrue(self.visible(guide.instructions[0]))
                seen = set()
                for _ in range(6):
                    seen.update(i for i, label in enumerate(guide.instructions) if self.visible(label))
                    if self.visible(guide.hint):
                        break
                    guide.button.event_generate("<Next>")
                    self.root.update()
                self.assertTrue(self.visible(guide.hint))
                self.assertEqual(seen, set(range(len(guide.instructions))))
                guide.button.event_generate("<Prior>")
                self.root.update()
                self.assertTrue(self.visible(guide.button))
                self.assertTrue(self.visible(guide.instructions[0]))
                guide.button.event_generate("<Next>")
                self.root.update()
            self.assertTrue(s.dirty)
            self.assertEqual(s.size_var.get(), 120)
        finally:
            self.root.tk.call("tk", "scaling", prior)

    def test_switching_tabs_keeps_the_guide_and_record_independent(self):
        guide = self.open()
        s = self.settings
        guide.button.invoke()
        self.root.update()
        instructions = [v.cget("text").replace("\n", "") for v in guide.instructions]
        s.select_page("appearance")
        self.root.update()
        s.select_page("companion")
        s.reduced_var.set(True)
        self.root.update()
        self.assertTrue(guide.details.winfo_ismapped())
        self.assertFalse(s.record.details.winfo_ismapped())
        self.assertEqual([v.cget("text").replace("\n", "") for v in guide.instructions], instructions)
        self.assertIn("应用后", s.mode_summary.get())
        self.assertTrue(s.dirty)

    def test_held_space_across_tab_does_not_turn_reading_into_an_immediate_story(self):
        guide = self.open()
        s = self.settings
        s.size_var.set(120)
        guide.button.focus_force()
        self.root.update()
        guide.button.event_generate("<KeyPress-space>")
        self.root.update()
        guide.button.event_generate("<Tab>")
        self.root.update()
        cup = s.story_buttons["cup"]
        self.assertIs(s.window.focus_get(), cup)
        self.assertTrue(cup.instate(["!disabled"]))
        cup.event_generate("<KeyPress-space>")
        self.root.update()
        self.assertIs(self.window.settings_window, s)
        self.assertTrue(guide.expanded)
        self.assertEqual(s.size_var.get(), 120)
        self.assertTrue(s.dirty)
        cup.event_generate("<KeyRelease-space>")
        self.root.update()
        cup.event_generate("<KeyPress-space>")
        self.root.update()
        self.assertIsNone(self.window.settings_window)
        self.assertEqual(self.window.size_percent, 100)

    def test_reverse_tab_shows_the_warning_with_the_story_buttons(self):
        prior = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 2*96/72)
        try:
            self.region = self.window.region = region_for("main", width=450, height=535, scale=2.)
            self.open()
            s = self.settings
            s.size_var.set(120)
            s.record.button.focus_force()
            s.record.button.invoke()
            self.root.update()
            s.record.button.event_generate("<Next>")
            self.root.update()
            s.record.button.invoke()
            self.root.update()
            s.record.button.event_generate("<Shift-Tab>")
            self.root.update()
            self.assertIs(s.window.focus_get(), s.story_buttons["gift"])
            self.assertTrue(self.visible(s.story_hint))
            self.assertTrue(all(self.visible(button) for button in s.story_buttons.values()))
            self.assertTrue(s.dirty)
        finally:
            self.root.tk.call("tk", "scaling", prior)

    def test_a_held_record_key_cannot_discard_apply_or_close_the_draft(self):
        self.open()
        s = self.settings
        s.size_var.set(120)
        s.record.button.focus_force()
        self.root.update()
        s.record.button.event_generate("<KeyPress-space>")
        self.root.update()
        current = s.record.button
        for button in (s.revert_button, s.apply_button, s.close_button):
            current.event_generate("<Tab>")
            self.root.update()
            self.assertIs(s.window.focus_get(), button)
            button.event_generate("<KeyPress-space>")
            self.root.update()
            self.assertIs(self.window.settings_window, s)
            self.assertTrue(s.dirty)
            self.assertEqual((s.size_var.get(), self.window.size_percent), (120, 100))
            current = button
        s.close_button.event_generate("<KeyRelease-space>")
        self.root.update()
        s.close_button.event_generate("<KeyPress-space>")
        self.root.update()
        self.assertIsNone(self.window.settings_window)

    def test_warning_tracks_the_draft_and_a_live_story_blocker_without_changing_focus(self):
        guide = self.open()
        s = self.settings
        guide.button.focus_force()
        self.root.update()
        plain = str(s.story_hint.cget("foreground"))
        s.size_var.set(120)
        caution = str(s.story_hint.cget("foreground"))
        self.assertNotEqual(plain, caution)
        s.story_blocker = lambda _: "先结束当前互动"
        s.refresh_stories()
        self.assertEqual(s.story_hint.cget("text"), "先结束当前互动")
        self.assertEqual(str(s.story_hint.cget("foreground")), plain)
        s.story_blocker = lambda name: "暂不可用" if name == "gift" else ""
        s.refresh_stories()
        self.assertEqual(str(s.story_hint.cget("foreground")), caution)
        self.assertIn("先应用", s.story_hint.cget("text"))
        self.assertIs(s.window.focus_get(), guide.button)
        s.revert()
        self.assertEqual(str(s.story_hint.cget("foreground")), plain)

    def test_a_wider_short_view_preserves_the_warning_when_the_footer_takes_an_extra_line(self):
        base = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 2*96/72)
        try:
            self._check_warning_after_resize()
        finally:
            self.root.tk.call("tk", "scaling", base)

    def _check_warning_after_resize(self):
        self.region = self.window.region = region_for("main", width=450, height=375, scale=2.)
        self.open()
        s = self.settings
        s.size_var.set(120)
        for width, height, pending in ((450, 375, False), (500, 418, True), (610, 800, False)):
            with self.subTest(width=width, pending=pending):
                self.region = self.window.region = region_for("main", width=width, height=height, scale=2.)
                s.update_displays(self.region, "main")
                s.set_save_pending(pending)
                self.root.update()
                s.record.button.focus_force()
                self.root.update()
                s.record.button.event_generate("<Shift-Tab>")
                self.root.update()
                self.assertIs(s.window.focus_get(), s.story_buttons["gift"])
                self.assertTrue(self.visible(s.story_hint))
                self.assertTrue(all(self.visible(button) for button in s.story_buttons.values()))
                self.assertTrue(s.dirty)
        self.assertIn("要保留的修改", s.story_hint.cget("text"))

    def test_a_very_short_companion_view_keeps_both_actions_and_the_warning_together(self):
        previous_scale = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 2*96/72)
        try:
            self.region = self.window.region = region_for("main", width=390, height=375, scale=2.)
            guide = self.open()
            s = self.settings
            s.size_var.set(120)
            for origin, direction in ((guide, "<Tab>"), (s.record, "<Shift-Tab>")):
                with self.subTest(direction=direction):
                    origin.button.focus_force()
                    self.root.update()
                    origin.button.invoke()
                    self.root.update()
                    origin.button.event_generate("<Next>")
                    self.root.update()
                    origin.button.invoke()
                    self.root.update()
                    origin.button.event_generate(direction)
                    self.root.update()
                    self.assertTrue(self.visible(s.story_hint))
                    self.assertIn("先应用", s.story_hint.cget("text"))
                    self.assertIn("关", s.story_hint.cget("text"))
                    self.assertTrue(all(self.visible(button) for button in s.story_buttons.values()))
                    self.assertFalse(self.page.horizontal.winfo_ismapped())
                    self.assertTrue(s.dirty)
        finally:
            self.root.tk.call("tk", "scaling", previous_scale)
