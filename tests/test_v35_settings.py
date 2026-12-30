from dataclasses import replace
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.behavior_options import BehaviorOptions
from lulu_pet.companion import Companion, Action
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.session_presence import SessionPresence
from lulu_pet.settings_window import SettingsWindow


class UnifiedSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        from lulu_pet.displays import Display, DesktopRegion, Rect
        area = Rect(0, 0, 1600, 1000)
        region = DesktopRegion((Display("main", area, area, 1, True),))
        self.desktop, self.reminders, self.behavior = Mock(), Mock(), Mock()
        self.settings = SettingsWindow(self.root, region, 100, "main", True, False, self.desktop,
                                       reminder_options=ReminderOptions(), on_reminders=self.reminders,
                                       on_behavior=self.behavior)

    def tearDown(self):
        self.root.destroy()

    def test_three_pages_share_one_reminder_editor(self):
        self.assertEqual(len(self.settings.notebook.tabs()), 3)
        self.assertIs(self.settings.break_var, self.settings.reminders.rest_interval)
        self.settings.select_page("reminders")
        self.assertEqual(self.settings.notebook.select(), str(self.settings.pages["reminders"]))

    def test_readable_controls_and_live_mode_summary(self):
        font = self.settings.reminders.body_font
        self.assertEqual(font.actual("size"), 11)
        self.assertEqual(str(self.settings.frequency_box.cget("font")), str(font))
        self.assertIn("日常陪伴", self.settings.mode_summary.get())
        self.settings.sync_live(ReminderOptions(), 25, 2, "occasional",
                                {"work": True, "quiet": False, "chase": False},
                                BehaviorOptions(reduced_motion=True))
        summary = self.settings.mode_summary.get()
        for expected in ("工作", "偶尔频率", "减少动效", "不追鼠标"):
            self.assertIn(expected, summary)
        self.settings.sync_live(ReminderOptions(), 25, 2, "quiet",
                                {"work": True, "quiet": True, "observation": True},
                                BehaviorOptions())
        summary = self.settings.mode_summary.get()
        for expected in ("安静＋工作＋纯观赏", "安静频率"):
            self.assertIn(expected, summary)

    def test_invalid_reminder_or_behavior_never_partially_applies_desktop(self):
        self.settings.size_var.set(80)
        self.settings.reminders.water_minutes.set("0")
        self.settings.apply()
        self.desktop.assert_not_called()
        self.settings.reminders.water_minutes.set("60")
        self.settings.preferred_var.set("橘子游戏")
        self.settings.less_var.set("橘子游戏")
        self.settings.apply()
        self.desktop.assert_not_called()
        self.behavior.assert_not_called()
        self.assertTrue(self.settings.error_var.get())

    def test_unchanged_apply_is_idempotent_and_close_discards_drafts(self):
        self.settings.apply()
        self.desktop.assert_not_called()
        self.reminders.assert_not_called()
        self.settings.reduced_var.set(True)
        self.settings.close()
        self.behavior.assert_not_called()

    def test_apply_feedback_is_visible_and_clears_on_edit_or_error(self):
        self.settings.apply()
        self.assertEqual(self.settings.feedback_var.get(), "没有待应用的修改")
        self.settings.reduced_var.set(True)
        self.settings.apply()
        self.assertEqual(self.settings.feedback_var.get(), "设置已应用")
        self.settings.reminders.water_minutes.set("45")
        self.assertEqual(self.settings.feedback_var.get(), "")
        self.settings.reminders.start.set("25:00")
        self.settings.apply()
        self.assertEqual(self.settings.feedback_var.get(), "")
        self.assertTrue(self.settings.error_var.get())

    def test_behavior_and_reminders_apply_once(self):
        self.settings.reduced_var.set(True)
        self.settings.preferred_var.set("整理小物")
        self.settings.reminders.water_minutes.set("45")
        self.settings.apply()
        self.settings.apply()
        self.behavior.assert_called_once_with(BehaviorOptions("tidy", "none", True))
        self.reminders.assert_called_once()
        self.assertEqual(self.reminders.call_args.args[0].water_minutes, 45)

    def test_live_updates_preserve_dirty_drafts_but_refresh_untouched_controls(self):
        self.settings.reminders.water_minutes.set("45")
        self.settings.sync_live(ReminderOptions(water_minutes=75), 25, 5, "lively",
                                {"quiet": True, "work": False}, BehaviorOptions("play"))
        self.assertEqual(self.settings.reminders.water_minutes.get(), "45")
        self.assertEqual(self.settings.break_var.get(), "25")
        self.assertEqual(self.settings.rest_var.get(), "5")
        self.assertEqual(self.settings.preferred_var.get(), "橘子游戏")
        self.assertTrue(self.settings.mode_vars["quiet"].get())
        self.settings.apply()
        self.assertEqual(self.reminders.call_args.args[0].water_minutes, 45)
        self.assertEqual(self.reminders.call_args.args[1:], (25, 5))

    def test_external_preference_refresh_does_not_cause_an_apply(self):
        self.settings.sync_live(ReminderOptions(), 25, 5, "lively",
                                {"quiet": True, "work": False}, BehaviorOptions("tidy"))
        self.settings.apply()
        self.reminders.assert_not_called()
        self.behavior.assert_not_called()


class UnifiedWindowIntegrationTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown

    def test_both_entries_reuse_the_same_window_and_preserve_away(self):
        self.window.life.away = True
        self.window.life.open_panel()
        panel = self.window.settings_window
        self.assertIs(self.window.life.panel, panel.reminders)
        self.assertTrue(self.window.life.away)
        self.window._open_settings("appearance")
        self.assertIs(self.window.settings_window, panel)
        self.assertTrue(self.window.life.away)

    def test_reduced_motion_keeps_explicit_manual_actions(self):
        self.window._apply_behavior(BehaviorOptions(reduced_motion=True))
        self.assertFalse(self.window.frequency.invitations)
        self.window._feed_from_menu()
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.assertTrue(self.window.preferences.behavior.reduced_motion)

    def test_preview_buttons_do_not_call_production_callbacks_or_mutate_state(self):
        life = self.window.life
        life.presence = SessionPresence(lambda: True)
        self.window.companion = Companion.new(0)
        life.manual_until = 0
        before = (life.model.snapshot(10, 1800000000), self.window.bond,
                  self.window.companion, self.window.rest_session.phase, life.away)
        with patch("lulu_pet.life_controller.time.monotonic", return_value=10), \
             patch.object(life, "respond") as respond, patch.object(life, "persist") as persist, \
             patch.object(self.window, "_start_rest_now") as rest:
            self.assertTrue(life.open_preview())
            preview = life.preview
            preview.prompt.buttons["toilet", "done"].invoke()
            preview.prompt.buttons["rest", "done"].invoke()
            preview.prompt.snooze_buttons["water"].invoke()
            preview.prompt.buttons["water", "later"].invoke()
            respond.assert_not_called()
            persist.assert_not_called()
            rest.assert_not_called()
        after = (life.model.snapshot(10, 1800000000), self.window.bond,
                 self.window.companion, self.window.rest_session.phase, life.away)
        self.assertEqual(before, after)
        self.assertTrue(preview.closed)

    def test_preview_refuses_busy_and_old_tokens_cannot_respond(self):
        life = self.window.life
        life.presence = SessionPresence(lambda: True)
        life.away = True
        self.assertFalse(life.open_preview())
        self.assertIsNone(life.preview)
        life.away = False
        self.window.companion = Companion.new(0)
        life.manual_until = 0
        self.window.drag_offset = (0, 0)
        self.assertFalse(life.open_preview())
        self.window.drag_offset = None
        self.assertTrue(life.open_preview())
        preview = life.preview
        old_token = preview.token
        preview.close()
        self.assertFalse(preview.respond("water", "done", old_token))

    def test_tray_resume_only_ends_mute_not_other_modes(self):
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.window.life.away = True
        self.window.tray = Mock()
        self.window.tray.drain.return_value = ["reminders_resume"]
        self.window._poll_tray()
        self.assertTrue(self.window.state.quiet_mode)
        self.assertTrue(self.window.life.away)

    def test_every_old_menu_action_remains_accessible_in_seven_groups(self):
        def labels(menu):
            result = set()
            for index in range(menu.index("end")+1):
                if menu.type(index) == "separator":
                    continue
                result.add(menu.entrycget(index, "label"))
                if menu.type(index) == "cascade":
                    result.update(labels(menu.nametowidget(menu.entrycget(index, "menu"))))
            return result

        self.assertEqual(self.window.menu.index("end")+1, 7)
        expected = {"摸摸噜噜", "喂噜噜", "让噜噜休息 20 秒", "允许追鼠标", "安静模式", "暂停动作",
                    "陪我工作", "关闭提醒", "每 25 分钟", "每 50 分钟", "自定义提醒与时长…",
                    "现在一起休息", "暂停工作休息计时", "生活提醒与免打扰", "和噜噜击掌", "扶正小橘子",
                    "顶小橘子", "挠挠小肚子", "一起跳个舞", "玩丢橘子", "玩滚橘子", "把橘子推给你",
                    "结束橘子游戏", "回到桌面右下角", "大小与屏幕设置", "把这里设为小窝",
                    "休息时回小窝", "清除小窝", "坐垫配色", "自主互动频率", "关闭噜噜"}
        menu_labels = labels(self.window.menu)
        if sys.platform == "darwin":
            expected.add("纯观赏（菜单栏可恢复互动）")
            self.assertNotIn("创建桌面快捷方式", menu_labels)
        else:
            expected.update(("纯观赏（托盘可恢复互动）", "创建桌面快捷方式"))
        self.assertLessEqual(expected, menu_labels)
