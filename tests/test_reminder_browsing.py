"""Reading Lulu's controls may cover a reminder, but never answers it."""

from dataclasses import replace
from datetime import datetime
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_life_controller as controller
from lulu_pet.companion import Action, Companion
from lulu_pet.rest_session import RestPhase
from lulu_pet.tray_bridge import TrayBridge


class ReminderBrowsingTests(unittest.TestCase):
    setUp = controller.LifeControllerTests.setUp
    tearDown = controller.LifeControllerTests.tearDown
    prepare = controller.LifeControllerTests.prepare
    late_offer = controller.LifeControllerTests.late_offer
    noon_offer = controller.LifeControllerTests.noon_offer
    local_tick = controller.LifeControllerTests.local_tick

    def shown(self, minute=32, *, late=0):
        life = self.late_offer(minute, water=True, late=late)
        self.now = 62 + late
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        self.assertEqual(life.model.pending, ("water", "meal"))
        return life

    def tick(self, now):
        self.now = now
        wall = self.wall + now
        self.window.life.tick(now, wall, datetime.fromtimestamp(wall))
        self.root.update()

    def test_shortcut_and_tray_keep_the_original_deadline_and_unanswered_rows(self):
        life = self.shown()
        model = life.model
        token = model.offer_token
        for i, route in enumerate(("shortcut", "settings", "reminders")):
            if route == "shortcut":
                self.window._settings_shortcut(None)
            else:
                commands = [route]
                self.window.tray = SimpleNamespace(ready=True, drain=lambda: commands, stop=lambda: None)
                self.window._poll_tray()
            self.assertFalse(life.prompt.visible)
            self.assertIsNotNone(self.window.settings_window)
            self.tick(63 + i*2)
            self.assertFalse(life.prompt.visible)
            self.window.settings_window.close()
            self.tick(64 + i*2)
            self.assertTrue(life.prompt.visible)
            self.assertEqual(model.pending, ("water", "meal"))
            self.assertEqual((model.offer_token, model.presented_at, model.expires_at), (token, 62, 77))
            self.assertEqual(model.next_due("water"), 120)
        self.assertTrue(life.respond("meal", "later", token))
        self.assertEqual(model.snapshot(68, self.wall+68).meal_calendar.state, "snoozed")
        self.assertEqual(model.pending, ("water",))

    @unittest.skipUnless(sys.platform == "win32", "Windows pet menu")
    def test_opening_a_menu_and_dismissing_it_is_not_a_skip(self):
        life = self.shown()
        w = self.window
        token = life.model.offer_token
        w._post_context_menu(550, 300)
        self.assertTrue(w.menu.panels)
        self.assertFalse(life.prompt.visible)
        self.tick(64)
        self.assertFalse(life.prompt.visible)
        w.menu.dismiss()
        self.tick(65)
        self.assertTrue(life.prompt.visible)
        self.assertTrue(life.respond("meal", "done", token))
        self.assertEqual(life.model.pending, ("water",))
        self.assertEqual(life.model.expires_at, 77)

    def test_expiry_while_reading_does_not_buy_another_window(self):
        life = self.shown()
        token = life.model.offer_token
        life.open_panel()
        self.tick(76.99)
        self.assertEqual(life.model.pending, ("water", "meal"))
        self.tick(77)
        self.assertFalse(life.model.pending)
        self.assertFalse(life.offering)
        self.window.settings_window.close()
        self.tick(78)
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.respond("meal", "later", token))
        self.assertEqual(life.model.next_due("water"), 120)

    def test_overview_explains_the_remaining_response_time_without_replacing_the_timer(self):
        life = self.shown()
        life.open_panel()
        self.tick(63.2)
        panel = life.panel
        for kind in ("meal", "water"):
            self.assertEqual(panel.remaining[kind].get().replace("\n", " · "), "待处理 · 剩 14 秒")
        self.assertIn("关闭设置", panel.status.get())
        self.assertFalse(life.open_preview())
        self.assertIn("关闭设置", panel.preview_status.get())
        self.tick(76.8)
        self.assertIn("剩 1 秒", panel.remaining["meal"].get())
        self.tick(77)
        self.assertNotIn("待处理", panel.remaining["meal"].get())
        self.assertIn("00:43", panel.remaining["water"].get())
        self.assertNotIn("关闭设置", panel.status.get())
        self.assertEqual(self.window.companion.action, Action.REST_CLOSE)
        self.assertIn("结束这次互动", panel.preview_status.get())
        self.now = 78
        self.window._tick_state()
        self.tick(78.1)
        self.assertEqual(panel.preview_status.get(), "")
        self.assertEqual(life.model.next_due("water"), 120)

    def test_an_answered_row_does_not_return_on_an_escape_close(self):
        life = self.shown()
        token = life.model.offer_token
        self.now = 63
        self.assertTrue(life.respond("meal", "done", token))
        life.open_panel()
        self.tick(64)
        self.assertNotIn("待处理", life.panel.remaining["meal"].get())
        self.assertIn("待处理", life.panel.remaining["water"].get())
        editor = self.window.settings_window
        editor.window.focus_force()
        self.root.update()
        editor.window.event_generate("<KeyPress-Escape>")
        self.root.update()
        self.assertIsNone(self.window.settings_window)
        self.tick(65)
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.prompt.key[0], ("water",))
        # Key auto-repeat may now target the restored standard window.
        life.prompt.window.focus_force()
        self.root.update()
        life.prompt.window.event_generate("<KeyPress-Escape>")
        self.root.update()
        self.assertTrue(life.prompt.visible)
        life.prompt.window.event_generate("<KeyRelease-Escape>")
        life.prompt.window.event_generate("<KeyPress-Escape>")
        life.prompt.window.event_generate("<KeyRelease-Escape>")
        self.root.update()
        self.assertFalse(life.prompt.visible)
        self.assertEqual(life.model.snapshot(65, self.wall+65).meal_calendar.state, "done")

    def test_manual_record_in_overview_preserves_the_other_reminder(self):
        life = self.shown()
        life.open_panel()
        self.tick(63)
        life.manual_done("water")
        self.assertEqual(life.model.next_due("water"), 123)
        self.assertEqual(life.model.pending, ("meal",))
        self.window.settings_window.close()
        self.tick(64)
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.prompt.key[0], ("meal",))

    def test_editing_one_reminder_suppresses_only_the_changed_occurrence(self):
        life = self.shown()
        life.open_panel()
        self.tick(63)
        life.apply_options(replace(life.model.options, meal_enabled=False), 50, 2)
        self.window.settings_window.close()
        self.tick(65)
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("water",))
        self.assertEqual(life.model.next_due("water"), 120)

    def test_hidden_batch_remains_hidden_when_tray_defers_only_eligible_rows(self):
        life = self.shown(58)
        life.open_panel()
        self.tick(63)
        self.assertTrue(life.respond_all("later"))
        self.assertEqual(life.model.next_due("water"), 663)
        self.assertEqual(life.model.pending, ("meal",))
        self.assertFalse(life.prompt.visible)
        self.window.settings_window.close()
        self.tick(64)
        self.assertTrue(life.prompt.visible)
        self.assertNotIn("meal", life.prompt.snooze_buttons)

    def test_tray_cannot_answer_a_batch_that_was_preparing_when_the_user_clicked(self):
        w = self.window
        w.tray = TrayBridge(w.asset_root/"idle/frame_001.png")
        life = self.prepare()
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        self.tick(30)
        self.tick(60)
        self.assertTrue(life.model.pending)
        self.assertIsNone(life.model.presented_at)
        w.tray.commands.put("reminder_skip")
        self.tick(62)
        w._poll_tray()
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("water", "toilet"))
        w.tray.commands.put("reminder_skip")
        w._poll_tray()
        self.assertFalse(life.prompt.visible)

    def test_queued_tray_reply_never_moves_the_next_batch(self):
        w = self.window
        w.tray = TrayBridge(w.asset_root/"idle/frame_001.png")
        life = self.prepare()
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        for t in (30, 60, 62):
            self.tick(t)
        first = life.model.offer_token
        w.tray.commands.put("reminder_later")
        life.prompt.dismiss()
        w.companion = Companion.new(63)
        for t in (90, 120, 150, 180, 182):
            self.tick(t)
        self.assertNotEqual(life.model.offer_token, first)
        self.assertTrue(life.prompt.visible)
        w._poll_tray()
        self.assertEqual(life.model.pending, ("water", "toilet"))
        life.open_panel()
        w.tray.commands.put("reminder_later")
        w._poll_tray()
        self.assertFalse(life.model.pending)
        self.assertEqual(life.model.next_due("water"), 782)
        self.assertEqual(life.model.next_due("toilet"), 782)

    def test_midnight_keeps_only_the_interval_row_and_its_original_expiry(self):
        life = self.shown(59, late=57)
        life.open_panel()
        self.tick(120)
        self.assertEqual(life.model.pending, ("water",))
        self.window.settings_window.close()
        self.tick(121)
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.prompt.key[0], ("water",))
        self.assertEqual(life.model.expires_at, 134)

    def test_external_quiet_mode_still_cancels_a_covered_reminder(self):
        life = self.shown()
        life.open_panel()
        self.tick(63)
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.tick(64)
        self.window.settings_window.close()
        self.window.state = replace(self.window.state, quiet_mode=False)
        self.tick(65)
        self.assertFalse(life.prompt.visible)
        self.assertFalse(life.model.pending)
        self.assertNotEqual(self.window.companion.action, Action.WATER_OFFER)

    def check_tray_from_observation(self, route):
        w = self.window
        commands = []
        w.tray = SimpleNamespace(ready=True, drain=lambda: commands, stop=lambda: None)
        w._set_observation(True)
        self.assertTrue(w.observation)
        life = self.shown()
        token = life.model.offer_token
        commands.append(route)
        w._poll_tray()
        commands.clear()
        self.tick(63)
        self.assertFalse(life.prompt.visible)
        self.assertIsNotNone(w.settings_window)
        self.assertTrue(w.observation)
        w.settings_window.close()
        self.tick(64)
        self.assertTrue(life.prompt.visible)
        self.assertTrue(w.observation)
        self.assertEqual((life.model.offer_token, life.model.expires_at), (token, 77))
        self.assertEqual(life.model.pending, ("water", "meal"))

    def test_observation_tray_reminders_preserve_a_shown_batch(self):
        self.check_tray_from_observation("reminders")

    def test_observation_tray_settings_preserve_a_shown_batch(self):
        self.check_tray_from_observation("settings")

    def test_disabling_the_last_row_retains_the_drink_that_was_already_confirmed(self):
        w = self.window
        life = self.shown()
        self.now = 63
        self.assertTrue(life.respond("water", "done", life.model.offer_token))
        life.open_panel()
        self.now = 64
        life.apply_options(replace(life.model.options, meal_enabled=False),
                           w.work_buddy.break_minutes, w.rest_minutes)
        self.tick(64.1)
        self.assertFalse(life.offering)
        self.assertEqual(w.companion.action, Action.WATER_THANKS)
        self.assertEqual(life.model.next_due("water"), 123)

    def test_interval_window_ending_during_a_record_callback_honors_requested_away(self):
        life = self.noon_offer()
        with patch("time.monotonic", return_value=63):
            self.assertTrue(life.respond("toilet", "done", life.model.offer_token))
            life.open_panel()
        with patch("time.monotonic", return_value=70.1):
            life.manual_done("water")
        self.local_tick(70.2)
        self.assertTrue(life.away)
        self.assertFalse(life.offering)

    def test_preview_at_expiry_retires_the_calendar_row_without_waiting_for_a_tick(self):
        life = self.late_offer(32)
        self.assertEqual(life.model.pending, ("meal",))
        with patch("time.monotonic", return_value=63):
            life.open_panel()
        with patch("time.monotonic", return_value=77.01):
            self.assertTrue(life.open_preview())
        self.assertFalse(life.offering)
        self.assertFalse(life.model.pending)
        self.assertIsNotNone(life.preview)

    def test_a_confirmed_movement_break_survives_browsing_and_natural_expiry(self):
        life = self.noon_offer(expiry=True, movement=True)
        with patch("time.monotonic", return_value=63):
            life.prompt.buttons["move", "done"].invoke()
            life.open_panel()
        self.local_tick(77)
        self.assertFalse(life.prompt.visible)
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)
        self.assertFalse(self.window.rest_session.work_break)
