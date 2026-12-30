"""Transient window failures must not leave a frozen or unrepeatable reminder."""

from copy import deepcopy
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop_tests
import test_life_controller as life_tests
from lulu_pet.companion import Companion
from lulu_pet.reminder_window import ReminderWindow
from lulu_pet.rest_window import RestWindow
from window_test_support import fail_call


class OverlayRecoveryTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    prepare = life_tests.LifeControllerTests.prepare
    tick = life_tests.LifeControllerTests.tick

    @unittest.skipUnless(sys.platform == "win32", "Win32 window regions")
    def test_reminder_retries_a_failed_region_at_the_latest_size_and_cancels_on_hide(self):
        from lulu_pet.reminder_surface import round_window

        area = self.window.region.display(self.window.display_id).work
        prompt = ReminderWindow(self.root, lambda *args: None)
        try:
            prompt.show(("water",), 7, area)
            self.root.update()
            original = prompt.region
            errors = []
            with (patch.object(self.root, "report_callback_exception", side_effect=lambda *e: errors.append(e)),
                  patch("lulu_pet.reminder_window.round_window",
                        new=Mock(side_effect=fail_call(OSError, "shape rejected"))) as shape):
                # Hold the timer until both native Configure events arrive.
                prompt.region_retry_ms = 30000
                prompt.show(("water", "toilet"), 7, area)
                self.root.update()
                self.assertEqual(errors, [])
                self.assertIsNone(prompt.region)
                self.assertEqual(shape.call_count, 1)
                pending = prompt.region_job
                prompt.show(("water", "toilet", "rest"), 7, area)
                self.root.update()
                self.assertEqual(prompt.region_job, pending)
                self.assertEqual(shape.call_count, 1)
                shape.side_effect = round_window
                prompt.window.after_cancel(pending)
                prompt._retry_region()
                self.root.update()
                self.assertGreaterEqual(shape.call_count, 2)
                self.assertNotEqual(prompt.region, original)
                self.assertEqual(prompt.region[:2], (prompt.window.winfo_width(), prompt.window.winfo_height()))
                self.assertEqual(errors, [])
                shape.side_effect = fail_call(tk.TclError, "region temporarily unavailable")
                prompt.show(("water",), 7, area)
                self.root.update()
                job = prompt.region_job
                self.assertIn(job, self.root.tk.call("after", "info"))
                prompt.hide()
                self.assertNotIn(job, self.root.tk.call("after", "info"))
                self.assertFalse(errors)
        finally:
            prompt.close()

    @unittest.skipUnless(sys.platform == "win32", "Win32 window regions")
    def test_rejected_rounding_keeps_controls_live_after_a_resize(self):
        w = self.window
        now = w._now()
        w.rest_session.invite(now-6)
        w._sync_rest_window(now)
        self.root.update()
        card = w.rest_window
        self.assertTrue(card.visible)
        with patch("lulu_pet.reminder_surface._region_api", new=fail_call(OSError, "no round region")):
            with patch("time.monotonic", return_value=now):
                card.buttons[0].invoke()
            self.root.update()
            w._sync_rest_window(now+2)
            self.assertEqual(card.countdown.get(), "01:58")
            with patch("time.monotonic", return_value=now+3):
                card.buttons[0].invoke()
            self.assertEqual(card.buttons[0].cget("text"), "继续")
            self.assertTrue(card.visible)
            self.assertIs(w.rest_window, card)
            self.assertEqual(card.buttons[1].cget("text"), "结束休息")

    def test_rest_window_failure_recovers_without_resetting_the_clock(self):
        w = self.window
        now = w._now()
        w._start_rest_now()
        broken, deadline = w.rest_window, w.rest_session.rest_until
        with patch.object(RestWindow, "show", side_effect=fail_call(OSError, "cannot place")) as show:
            w._sync_rest_window(now+5)
            self.assertFalse(broken.window.winfo_exists())
            self.assertIsNone(w.rest_window)
            w._sync_rest_window(now+5.05)
            self.assertEqual(show.call_count, 1)
        w._sync_rest_window(now+8)
        self.assertTrue(w.rest_window.visible)
        self.assertEqual(w.rest_session.rest_until, deadline)

    def test_failed_construction_does_not_leave_an_invisible_toplevel(self):
        children = self.root.winfo_children()
        with patch("lulu_pet.rest_window.set_tool_window", new=fail_call(OSError, "unavailable")):
            self.window._start_rest_now()
        self.assertEqual(self.root.winfo_children(), children)
        with patch("lulu_pet.reminder_window.set_tool_window", new=fail_call(OSError, "unavailable")):
            with self.assertRaises(OSError):
                ReminderWindow(self.root, lambda *args: None, asset_root=self.window.asset_root)
        self.assertEqual(self.root.winfo_children(), children)

    def test_live_offer_retries_without_reissuing_its_token(self):
        life = self.prepare()
        self.tick(30)
        self.tick(60)
        children = self.root.winfo_children()
        token = life.model.offer_token
        with patch.object(ReminderWindow, "show", side_effect=fail_call(OSError, "unavailable")) as show:
            self.tick(62)
            self.tick(62.1)
            self.assertEqual(show.call_count, 1)
            self.assertIsNone(life.model.presented_at)
            self.assertIsNone(life.prompt)
            self.assertEqual(self.root.winfo_children(), children)
        self.tick(65)
        self.assertTrue(life.prompt.visible)
        self.assertEqual(life.model.pending, ("water", "toilet"))
        self.assertEqual(life.model.offer_token, token)
        self.assertEqual(life.model.presented_at, 65)

    def test_preview_failure_after_mapping_closes_the_window_and_keeps_the_draft(self):
        life = self.prepare()
        original = ReminderWindow.show

        def fail_after_mapping(prompt, *args, **kwargs):
            original(prompt, *args, **kwargs)
            self.assertTrue(prompt.visible)
            raise OSError("lost display")

        with patch("time.monotonic", return_value=10):
            life.open_panel()
            self.window.companion = Companion.new(0)
            life.panel.water_minutes.set("35")
            before = deepcopy(life.model.__dict__)
            children = self.root.winfo_children()
            with patch.object(ReminderWindow, "show", new=fail_after_mapping):
                for _ in range(3):
                    self.assertFalse(life.open_preview())
                    self.assertIsNone(life.preview)
                    self.assertEqual(self.root.winfo_children(), children)
                    life.refresh_panel(10)
                    self.assertIn("重试", life.panel.preview_status.get())
            self.assertTrue(life.open_preview())
            self.assertTrue(life.preview.prompt.visible)
            self.assertEqual(life.panel.preview_status.get(), "")
            self.assertEqual(life.panel.water_minutes.get(), "35")
            self.assertEqual(life.model.__dict__, before)

    def test_refresh_failure_cancels_the_preview_timeout_and_allows_retry(self):
        life = self.prepare()
        with patch("time.monotonic", return_value=10):
            life.open_panel()
            self.window.companion = Companion.new(0)
            self.assertTrue(life.open_preview())
            preview = life.preview
            job = preview.job
            with patch.object(preview.prompt, "show", new=fail_call(OSError, "lost display")):
                preview.prompt.buttons["water", "done"].invoke()
            self.assertTrue(preview.closed)
            self.assertNotIn(job, self.root.tk.call("after", "info"))
            self.assertIsNone(life.preview)
            self.assertIn("重试", life.panel.preview_status.get())
            self.assertTrue(life.open_preview())
            self.assertIn("water", life.preview.pending)
