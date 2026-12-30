from dataclasses import replace
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, begin
from lulu_pet.rest_session import RestPhase
from lulu_pet.work_buddy import WorkBuddy


class RestWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def test_break_menu_matches_active_rest_and_mute_state_each_time_it_opens(self):
        from lulu_pet.context_menu import _rows

        w = self.window

        def enabled(label):
            return next(row.enabled for row in _rows(w.reminders_menu) if row.label == label)

        w.state = replace(w.state, work_mode=False)
        self.assertTrue(enabled("现在一起休息"))
        self.assertFalse(enabled("暂停工作休息计时"))
        self.assertFalse(enabled("结束免打扰"))
        with patch("time.time", return_value=200):
            w.life.model.muted_until = 201
            self.assertTrue(enabled("结束免打扰"))
            w.life.model.muted_until = 200
            self.assertFalse(enabled("结束免打扰"))
        w._start_rest_now()
        self.assertFalse(enabled("现在一起休息"))
        self.assertTrue(enabled("暂停当前休息"))
        w.reminders_menu.invoke("暂停当前休息")
        self.assertTrue(enabled("当前休息已暂停（继续）"))
        w.reminders_menu.invoke("当前休息已暂停（继续）")
        self.assertTrue(enabled("暂停当前休息"))
        w._on_rest_choice("end")
        w._start_rest_now(work_break=False)
        self.assertFalse(enabled("暂停工作休息计时"))

    def test_break_menu_keeps_pause_available_for_a_scheduled_work_interval(self):
        from lulu_pet.context_menu import _rows

        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.work_buddy = WorkBuddy.new(w._now(), 25)
        row = next(r for r in _rows(w.reminders_menu) if r.label == "暂停工作休息计时")
        self.assertTrue(row.enabled)
        w.reminders_menu.invoke(row.index)
        self.assertTrue(w.rest_pause_var.get())
        row = list(_rows(w.reminders_menu))[row.index]
        self.assertTrue(row.enabled and row.checked)
        self.assertEqual(row.label, "工作休息计时已暂停（继续）")
        w.reminders_menu.invoke(row.index)
        self.assertFalse(w.rest_pause_var.get())

    def invite(self):
        self.window.work_buddy = WorkBuddy.new(100, 50)
        self.window.rest_session.invite(100)
        self.window.companion = begin(self.window.companion, Action.REST_OFFER, 100)
        self.window._sync_rest_window(106)

    def test_offer_buttons_snooze_once_and_close_cup(self):
        self.invite()
        controls = self.window.rest_window
        self.assertTrue(controls.visible)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=106):
            controls.buttons[1].invoke()
        self.assertEqual(self.window.work_buddy.next_break_at, 706)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
        self.assertEqual(self.window.companion.action, Action.REST_CLOSE)
        self.assertFalse(controls.visible)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=107):
            controls.buttons[1].invoke()
        self.assertEqual(self.window.work_buddy.next_break_at, 706)

    def test_escape_dismisses_an_unanswered_invitation_but_native_close_still_quits(self):
        self.invite()
        w = self.window
        with patch("time.monotonic", return_value=106), patch.object(w, "close") as close:
            w._on_escape(None)
            close.assert_not_called()
            self.assertFalse(w.rest_window.visible)
            self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
            self.assertEqual(w.companion.action, Action.REST_CLOSE)
            w._start_rest_now()
            self.assertTrue(w.rest_window.visible)
            w._on_close(None)
            close.assert_called_once_with()

    def test_start_stretch_settle_pause_resume_and_finish(self):
        self.invite()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=106):
            self.window.rest_window.buttons[0].invoke()
        self.assertEqual(self.window.companion.action, Action.REST_START)
        self.window._tick_rest(110)
        self.assertEqual(self.window.companion.action, Action.SLEEP)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=120):
            self.window._on_rest_choice("pause")
        self.assertEqual(self.window.rest_session.remaining(1000), 106)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=220):
            self.window._on_rest_choice("resume")
        self.assertEqual(self.window.rest_session.rest_until, 326)
        self.window._tick_rest(327)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
        self.assertNotEqual(self.window.companion.action, Action.SLEEP)

    def click_primary(self, stamp, point=None):
        self.root.update()
        button = self.window.rest_window.buttons[0]
        if point is None:
            point = (button.winfo_rootx()+button.winfo_width()//2,
                     button.winfo_rooty()+button.winfo_height()//2)
        x, y = point[0]-button.winfo_rootx(), point[1]-button.winfo_rooty()
        self.assertTrue(0 <= x < button.winfo_width() and 0 <= y < button.winfo_height())
        for event, when in (("<ButtonPress-1>", stamp), ("<ButtonRelease-1>", stamp+40)):
            button.event_generate(event, time=when, x=x, y=y, rootx=point[0], rooty=point[1])
        return point

    def test_double_click_does_not_select_the_replacement_action(self):
        w = self.window
        self.root.geometry("+700+600")
        self.root.update()
        self.invite()
        with patch("time.monotonic", return_value=106):
            point = self.click_primary(1000)
            self.assertEqual(w.rest_session.phase, RestPhase.RESTING)
            self.click_primary(1100, point)
            self.assertIsNone(w.rest_session.suspended_at)
        with patch("time.monotonic", return_value=108):
            point = self.click_primary(3000)
            self.assertEqual(w.rest_session.suspended_at, 108)
            self.click_primary(3100, point)
            self.assertEqual(w.rest_session.suspended_at, 108)
        with patch("time.monotonic", return_value=109):
            self.click_primary(4100)
            self.assertIsNone(w.rest_session.suspended_at)
            self.assertEqual(w.rest_session.rest_until, 227)

    def test_card_rejects_a_late_release_after_a_menu_change_or_hide(self):
        w = self.window
        w._start_rest_now()
        self.root.update()
        card = w.rest_window
        button = card.buttons[0]
        button.event_generate("<ButtonPress-1>", x=10, y=10, time=1000)
        self.assertTrue(button.instate(["pressed"]))
        w.rest_pause_var.set(True)
        w._toggle_rest_pause()
        self.root.update()
        button.event_generate("<ButtonRelease-1>", x=10, y=10, time=1060)
        self.assertTrue(w.rest_pause_var.get())
        self.assertFalse(button.instate(["pressed"]))

        button.event_generate("<ButtonPress-1>", x=10, y=10, time=2000)
        card.hide()
        w._sync_rest_window(w._now())
        self.root.update()
        button.event_generate("<ButtonRelease-1>", x=10, y=10, time=2070)
        self.assertTrue(w.rest_pause_var.get())
        self.assertFalse(button.instate(["pressed"]))
        self.click_primary(2130)
        self.assertFalse(w.rest_pause_var.get())

    def test_head_touch_dismisses_offer_without_changing_reminder_setting(self):
        self.invite()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=106):
            self.window._on_press(self.event(96, 75))
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
        self.assertEqual(self.window.companion.action, Action.PET)
        self.assertEqual(self.window.work_buddy.break_minutes, 50)
        self.assertFalse(self.window.rest_window.visible)

    def test_quiet_dismisses_offer_but_allows_manual_rest(self):
        self.invite()
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.window._tick_rest(106)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=107):
            self.window._start_rest_now()
        self.assertEqual(self.window.rest_session.phase, RestPhase.RESTING)

    def test_settings_opens_with_current_rest_values(self):
        self.window.rest_minutes = 5
        self.window.work_buddy = WorkBuddy.new(100, 75)
        self.window._open_settings()
        self.assertEqual(self.window.settings_window.rest_var.get(), "5")
        self.assertEqual(self.window.settings_window.break_var.get(), "75")

    def test_offer_timeout_is_finite_and_keeps_single_controls_window(self):
        self.invite()
        controls = self.window.rest_window
        self.window._sync_rest_window(107)
        self.assertIs(self.window.rest_window, controls)
        self.window._tick_rest(118)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)
        self.assertFalse(controls.visible)
        self.assertEqual(self.window.companion.action, Action.REST_CLOSE)

    def test_cancel_during_stretch_does_not_jump_to_holding_cup(self):
        self.window.rest_session.invite(100)
        self.window.companion = begin(self.window.companion, Action.REST_OFFER, 100)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101):
            self.window._show_current_frame()
        self.window._dismiss_rest_offer(101)
        self.assertNotEqual(self.window.companion.action, Action.REST_CLOSE)
        self.assertEqual(self.window.rest_session.phase, RestPhase.IDLE)

    def test_changing_interval_while_suspended_starts_full_interval_at_resume(self):
        self.window.work_buddy = WorkBuddy.new(100, 25)
        self.window.rest_pause_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110):
            self.window._toggle_rest_pause()
        with patch("lulu_pet.pet_window.time.monotonic", return_value=210):
            self.window._apply_rest_settings(75, 5)
        self.window.rest_pause_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=310):
            self.window._toggle_rest_pause()
        self.assertEqual(self.window.work_buddy.next_break_at, 310+75*60)

    def test_end_while_suspended_resets_only_the_current_session(self):
        from lulu_pet.session_presence import SessionPresence
        w = self.window
        w.life.presence = SessionPresence(lambda: True)
        now = w.life.model.last_tick + 5
        with patch("time.monotonic", side_effect=lambda: now):
            w.state = replace(w.state, work_mode=True)
            w.break_var.set(25)
            w._change_break_interval()
            w._start_rest_now()
            self.root.update()
            controls = w.rest_window
            now += 30
            w._sync_rest_window(now)
            self.assertEqual(controls.countdown.get(), "01:30")
            self.assertAlmostEqual(controls.fraction, .75)
            controls.buttons[0].invoke()
            w.life.tick(now)
            self.assertIsNone(w.life.model.next_due("rest"))
            now += 30
            w._sync_rest_window(now)
            self.assertEqual(controls.countdown.get(), "01:30")
            self.assertAlmostEqual(controls.fraction, .75)
            controls.buttons[1].invoke()
            self.assertFalse(w.rest_pause_var.get())
            self.assertIsNone(w.rest_session.suspended_at)
            self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
            self.assertFalse(controls.visible)
            self.assertEqual(w.life.model.next_due("rest"), now + 25*60)
            self.assertEqual(w.work_buddy.next_break_at, now + 25*60)
            now += 10
            controls.buttons[0].invoke()
            w._on_rest_choice("end")
            self.assertFalse(w.rest_pause_var.get())
            self.assertEqual(w.life.model.remaining("rest", now), 1490)
            w._start_rest_now()
            self.assertEqual(w.rest_session.phase, RestPhase.RESTING)

    def test_pausing_reuses_commands_and_preserves_the_window_and_buttons(self):
        w = self.window
        now = w.life.model.last_tick + 5
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_rest_now()
            self.root.update()
            card = w.rest_window
            initial = card.window.geometry()
            commands = tuple(str(b.cget("command")) for b in card.buttons)
            for index in range(30):
                now += .5
                card.buttons[0].invoke()
                self.root.update_idletasks()
                self.assertEqual(card.window.geometry(), initial)
                self.assertEqual(w.rest_pause_var.get(), index % 2 == 0)
                self.assertEqual(tuple(str(b.cget("command")) for b in card.buttons), commands)
            self.assertEqual(card.countdown.get(), "01:53")
            self.assertFalse(card.buttons[2].winfo_ismapped())

    def test_resting_never_replaces_a_meal_queued_during_wake(self):
        from lulu_pet.companion import sleep
        w = self.window
        w.companion = sleep(w.companion, 100)
        with patch("time.monotonic", return_value=102):
            w._feed_from_menu()
            w._start_rest_now()
        self.assertEqual(w.companion.wake_into, Action.FEED)
        self.assertEqual(w.rest_session.phase, RestPhase.IDLE)

    def test_starting_local_pause_during_global_pause_preserves_countdown(self):
        from lulu_pet.session_presence import SessionPresence
        w = self.window
        w.life.presence = SessionPresence(lambda: True)
        now = w.life.model.last_tick + 2
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_rest_now()
            now += 10
            w.paused_var.set(True)
            w._toggle_paused()
            remaining = w.rest_session.remaining(now)
            now += 25
            w.rest_pause_var.set(True)
            w._toggle_rest_pause()
            now += 8
            w.paused_var.set(False)
            w._toggle_paused()
            self.assertEqual(w.rest_session.remaining(now), remaining)
            now += 6
            w.rest_pause_var.set(False)
            w._toggle_rest_pause()
            self.assertEqual(w.rest_session.remaining(now), remaining)

    def test_rest_deadline_waits_for_rhythm_and_removes_overlapping_controls(self):
        w = self.window
        now = w.life.model.last_tick + 5
        with patch("time.monotonic", side_effect=lambda: now):
            w._start_rest_now()
            w._sync_rest_window(now)
            self.assertTrue(w.rest_window.visible)
            now += 119
            w.companion = begin(w.companion, Action.NONE, now)
            w._start_fetch("rhythm")
            self.assertTrue(w.game_busy)
            w._tick_rest(now)
            self.assertFalse(w.rest_window.visible)
            now += 1
            w._tick_rest(now)
            self.assertEqual(w.rest_session.phase, RestPhase.FINISH)
            self.assertNotEqual(w.companion.action, Action.WAVE)
            self.assertTrue(w.game_card.window.winfo_exists())
            w._cancel_fetch(restore=False)
            w._tick_rest(now + .2)
            self.assertEqual(w.rest_session.phase, RestPhase.IDLE)
            self.assertEqual(w.companion.action, Action.WAVE)
