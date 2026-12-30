"""The companion page reads live interactions without editing the profile."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop
from test_settings_interactions import region_for
from lulu_pet.bond import Bond
from lulu_pet.preferences import Preferences, load_preferences, save_preferences


class BondRecordTests(unittest.TestCase):
    setUp = desktop.DesktopWindowV3Tests.setUp
    tearDown = desktop.DesktopWindowV3Tests.tearDown

    def open(self, bond=Bond()):
        self.window.bond = bond
        self.window._open_settings("companion")
        self.root.update()
        self.settings = self.window.settings_window
        return self.settings.record

    def test_visits_alone_are_not_interactions_and_toggling_is_read_only(self):
        record = self.open(Bond(visits=1000000))
        s = self.settings
        self.assertFalse(record.details.winfo_ismapped())
        self.assertEqual(record.title.cget("text"), "噜噜：慢慢熟悉中")
        with patch.object(self.window, "_persist_preferences") as write:
            record.button.invoke()
            self.root.update()
            self.assertTrue(record.details.winfo_ismapped())
            self.assertTrue(record.empty.winfo_ismapped())
            self.assertIn("还没有", record.empty.cget("text"))
            self.assertFalse(any(value.winfo_ismapped() for value in record.values))
            self.assertFalse(s.dirty)
            s.speech_var.set(not s.speech_var.get())
            draft = s.speech_var.get()
            record.button.invoke()
            self.root.update()
            self.assertTrue(s.dirty)
            self.assertEqual(s.speech_var.get(), draft)
            self.assertFalse(record.details.winfo_ismapped())
            write.assert_not_called()
        self.assertEqual(self.window.bond, Bond(visits=1000000))

    def test_live_ledger_updates_after_earned_actions_and_the_same_kind_cooldown(self):
        record = self.open()
        record.button.invoke()
        self.settings.size_var.set(120)
        self.root.update()
        for kind in ("pet", "pet", "fetch", "fetch", "dance", "highfive", "work"):
            self.window._record_bond(kind, 45)
        self.root.update()
        self.assertFalse(record.empty.winfo_ismapped())
        self.assertEqual([v.cget("text") for v in record.values], ["1 次", "1 次", "2 次", "1 次", "1 次"])
        self.assertTrue(all(v.winfo_ismapped() for v in record.values))
        self.assertIn("6 次", record.title.cget("text"))
        self.assertEqual(self.window.modes_menu.entrycget(self.window.bond_menu_index, "state"), "disabled")
        self.assertIn("6 次", self.window.modes_menu.entrycget(self.window.bond_menu_index, "label"))
        self.assertEqual(self.settings.size_var.get(), 120)
        self.assertTrue(self.settings.dirty)

    def test_records_merged_from_disk_reach_the_open_page_and_menu(self):
        record = self.open(Bond(pets=2))
        record.button.invoke()
        self.settings.select_page("reminders")
        self.settings.break_var.set("35")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_preferences(path, Preferences(bond=Bond(visits=50, pets=1, games=7, work_sessions=3)))
            with patch.object(self.window, "settings_path", path):
                self.window._persist_preferences()
            self.assertEqual(load_preferences(path).bond, Bond(visits=50, pets=2, games=7, work_sessions=3))
        self.root.update()
        self.assertEqual(self.settings.notebook.select(), str(self.settings.pages["reminders"]))
        self.assertEqual(self.settings.break_var.get(), "35")
        self.settings.select_page("companion")
        self.root.update()
        self.assertTrue(record.details.winfo_ismapped())
        self.assertEqual([v.cget("text") for v in record.values], ["2 次", "0 次", "7 次", "0 次", "3 次"])
        self.assertIn("12 次", record.title.cget("text"))
        self.assertIn("12 次", self.window.modes_menu.entrycget(self.window.bond_menu_index, "label"))

    def test_profile_read_failure_is_not_presented_as_a_fresh_start(self):
        self.window._profile_protected = True
        self.window._set_save_pending(True)
        record = self.open()
        record.button.invoke()
        self.root.update()
        self.assertIn("暂不可用", record.title.cget("text"))
        self.assertNotIn("还没有", record.empty.cget("text"))
        self.assertIn("重启", self.settings.message.cget("text"))
        self.window._record_bond("pet", 100)
        self.assertNotIn("1 次", record.title.cget("text"))
        self.assertIn("暂不可用", self.window.modes_menu.entrycget(self.window.bond_menu_index, "label"))

    def test_keyboard_on_small_screen_keeps_first_row_visible_and_avoids_double_toggle(self):
        self.region = self.window.region = region_for("main", width=450, height=535)
        record = self.open(Bond(*(1000000,)*6))
        s = self.settings
        s.apply = Mock()
        page = s.pages["companion"]
        record.button.focus_force()
        self.root.update()
        for key, expanded in (("space", True), ("Return", False)):
            for _ in range(3):
                record.button.event_generate("<KeyPress-"+key+">")
                self.root.update()
            record.button.event_generate("<KeyRelease-"+key+">")
            self.root.update()
            self.assertEqual(record.details.winfo_ismapped(), expanded)
            self.assertIs(s.window.focus_get(), record.button)
            self.assertFalse(page.horizontal.winfo_ismapped())
            for widget in [record.button] + ([record.values[0]] if expanded else []):
                y = widget.winfo_rooty() - page.canvas.winfo_rooty()
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(y + widget.winfo_height(), page.canvas.winfo_height())
        s.apply.assert_not_called()
        self.assertFalse(s.dirty)

    def test_the_first_two_column_width_still_leaves_room_for_the_vertical_bar(self):
        old_scale = self.root.tk.call("tk", "scaling")
        self.root.tk.call("tk", "scaling", 96/72)
        try:
            self.region = self.window.region = region_for("main", width=379, height=350)
            record = self.open(Bond(*(1_000_000,)*6))
            s = self.settings
            page = s.pages["companion"]
            for expanded in (False, True):
                if expanded:
                    record.button.invoke()
                    self.root.update()
                self.assertTrue(page.vertical.winfo_ismapped())
                self.assertFalse(page.horizontal.winfo_ismapped())
                self.assertLessEqual(page.body.winfo_reqwidth(), page.canvas.winfo_width())
                for box in (s.frequency_box, s.preferred_box, s.less_box):
                    widest = max(s.body_font.measure(t) for t in box.cget("values"))
                    self.assertGreaterEqual(box.winfo_width(), widest+16)
        finally:
            self.root.tk.call("tk", "scaling", old_scale)

    def test_page_down_can_read_the_rules_and_page_up_or_folding_returns_to_the_button(self):
        self.region = self.window.region = region_for("main", width=390, height=350)
        record = self.open(Bond(pets=1, games=4))
        s = self.settings
        s.size_var.set(120)
        view = s.pages["companion"].canvas
        record.button.focus_force()
        record.button.invoke()
        self.root.update()

        def visible(widget):
            y = widget.winfo_rooty() - view.winfo_rooty()
            return 0 <= y and y+widget.winfo_height() <= view.winfo_height()

        self.assertTrue(visible(record.button))
        self.assertFalse(visible(record.hint))
        for key in ("Prior", "space"):
            record.button.event_generate("<Next>")
            self.root.update()
            self.assertTrue(visible(record.hint))
            record.button.event_generate("<KeyPress-"+key+">")
            record.button.event_generate("<KeyRelease-"+key+">")
            self.root.update()
            self.assertIs(s.window.focus_get(), record.button)
            self.assertTrue(visible(record.button))
            self.assertEqual(record.details.winfo_ismapped(), key == "Prior")
        self.assertTrue(s.dirty)
        self.assertEqual(s.size_var.get(), 120)
