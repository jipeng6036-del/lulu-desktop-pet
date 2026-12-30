from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, CUP_STORY_ACTIONS, begin
from lulu_pet.ground_game import GroundGame
from lulu_pet.session_presence import SessionPresence


class StoryWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def tick(self, now):
        with patch("time.monotonic", return_value=now):
            self.window._advance_state()
            self.root.after_cancel(self.window.state_job)
            self.window._show_current_frame()

    def test_cup_tool_selection_paints_only_the_cup_and_escape_returns_without_happy_wave(self):
        with patch("time.monotonic", return_value=10), patch.object(
            self.window, "_show_current_frame", new=Mock(wraps=self.window._show_current_frame)
        ) as paint:
            self.window._start_cup_story()
        self.assertEqual(paint.call_count, 1)
        self.assertEqual(self.window.animator.dense_token, ("rest-cup-enter", 0))
        self.tick(13.75)
        self.assertEqual(self.window.companion.action, Action.CUP_WAIT)
        with patch("time.monotonic", return_value=13.8):
            self.window._on_close(None)
        self.assertEqual(self.window.state.mood.value, "idle")
        self.assertLessEqual(self.window.happy_until, 13.8)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_cup_stage_can_start_on_the_render_tick_before_the_state_poll(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
        with patch("time.monotonic", return_value=11.205):
            self.window._advance_frame()
        self.assertEqual(self.window.companion.action, Action.CUP_STEADY)
        self.assertEqual(self.window.animator.dense_token, ("story-cup-steady", 0))

    def test_head_tap_completed_while_putting_away_cup_is_visible_afterwards(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
        self.tick(12.1)
        with patch("time.monotonic", return_value=12.1):
            self.window._on_press(self.event(96, 70))
        endpoint = self.window.animator.exit_finishes_at
        self.assertGreater(endpoint, 12.18)
        with patch("time.monotonic", return_value=12.18):
            self.window._on_release(self.event(96, 70))
        self.assertEqual(self.window.companion.action, Action.RELEASE)
        self.assertEqual(self.window.companion.started_at, endpoint)
        # Simulate a stalled paint. Retain the cup's neutral endpoint even
        # though its original wall time passed while this test was paused.
        self.tick(endpoint + .16)
        self.assertEqual(self.window.animator.dense_token,
                         ("rest-cup-close", self.window.animator.clips.count("rest-cup-close") - 1))
        self.tick(endpoint + .20)
        self.assertEqual(self.window.animator.dense_token, ("touch-relax-enter", 0))
        self.tick(endpoint + .36)
        name, index = self.window.animator.dense_token
        self.assertEqual(name, "touch-relax-enter")
        self.assertGreaterEqual(index, 4)

    def test_cup_reply_finishes_without_restarting_the_story(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
        self.tick(13.7)
        self.assertEqual(self.window.companion.action, Action.CUP_WAIT)
        with patch("time.monotonic", return_value=13.8):
            self.window._on_press(self.event(108, 139))
            self.window._on_release(self.event(108, 139))
        self.assertEqual(self.window.companion.action, Action.WATER_THANKS)
        self.tick(16.3)
        self.assertNotIn(self.window.companion.action, CUP_STORY_ACTIONS)

    def _check_escape_during_cup_ending(self, answer, at, action):
        w = self.window
        with patch("time.monotonic", return_value=10):
            w._start_cup_story()
        self.tick(13.7)
        if answer:
            with patch("time.monotonic", return_value=13.8):
                w._on_press(self.event(108, 139))
                w._on_release(self.event(108, 139))
        self.tick(at)
        self.assertEqual(w.companion.action, action)
        with patch.object(w, "close") as close, patch("time.monotonic", return_value=at):
            w._on_escape(None)
            close.assert_not_called()
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertFalse(w.story_manual)
        self.assertFalse(w.companion.after)
        self.tick(at+3)
        self.assertNotIn(w.companion.action, CUP_STORY_ACTIONS | {Action.WATER_THANKS, Action.REST_CLOSE})

    def test_escape_during_cup_thanks_does_not_exit(self):
        self._check_escape_during_cup_ending(True, 14.3, Action.WATER_THANKS)

    def test_escape_during_paused_cup_thanks_stows_it_without_a_second_pause(self):
        w = self.window
        with patch("time.monotonic", return_value=10):
            w._start_cup_story()
        self.tick(13.7)
        with patch("time.monotonic", return_value=13.8):
            w._on_press(self.event(108, 139))
            w._on_release(self.event(108, 139))
        self.tick(14.3)
        with patch("time.monotonic", return_value=14.3):
            w.paused_var.set(True)
            w._toggle_paused()
        self.assertEqual(w.companion.action, Action.WATER_THANKS)
        with patch("time.monotonic", return_value=44.3):
            w._on_escape(None)
        self.assertFalse(w.state.paused)
        self.assertFalse(w.closed)
        self.assertTrue(w.animator.exit_segments)
        self.assertAlmostEqual(w.animator.exit_started_at, 44.3)
        self.assertLess(w.animator.exit_finishes_at, 46)
        self.tick(46)
        self.assertFalse(w.animator.exit_segments)

    def test_escape_while_putting_away_an_answered_cup_does_not_exit(self):
        self._check_escape_during_cup_ending(True, 15.5, Action.REST_CLOSE)

    def test_escape_after_a_cup_timeout_does_not_exit(self):
        self._check_escape_during_cup_ending(False, 17.8, Action.REST_CLOSE)

    def test_reminder_reply_sharing_the_same_clips_is_not_a_cup_game(self):
        w = self.window
        for action in (Action.WATER_THANKS, Action.REST_CLOSE):
            with self.subTest(action=action), patch.object(w, "close") as close:
                w.companion = begin(w.companion, action, 15)
                w._on_escape(None)
                close.assert_called_once_with()

    def test_drag_takes_over_cup_wait_instead_of_confirming(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
        self.tick(13.7)
        with patch("time.monotonic", return_value=13.8):
            self.window._on_press(self.event(108, 139))
            self.window._on_drag(self.event(160, 170))
            self.assertTrue(self.window.drag_active)
            self.assertNotIn(self.window.companion.action, CUP_STORY_ACTIONS)
            self.window._on_release(self.event(160, 170))
        self.assertNotEqual(self.window.companion.action, Action.WATER_THANKS)

    def test_gift_invitation_starts_the_existing_ground_engine(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_gift_story()
        self.tick(11.3)
        self.assertIsInstance(self.window.fetch_game, GroundGame)
        self.assertEqual(self.window.fetch_game.mode, "gift")
        self.window._cancel_fetch()
        self.assertIsNone(self.window.fetch_game)

    def test_cup_timeout_emits_only_when_manually_started_and_opted_in(self):
        self.window.life.presence = SessionPresence(lambda: True)
        self.assertFalse(self.window.preferences.behavior.speech_enabled)
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
        self.tick(18)
        self.assertIsNone(self.window.speech.text)
        self.assertFalse(self.window.story_manual)
        self.tick(19.1)

        self.window._apply_behavior(replace(self.window.preferences.behavior, speech_enabled=True))
        with patch("time.monotonic", return_value=20):
            self.window._start_cup_story()
        self.tick(28)
        self.assertIsNotNone(self.window.speech.text)
        self.assertFalse(self.window.story_manual)
        self.window._hide_speech()
        self.window.companion = begin(self.window.companion, Action.CUP_ENTER, 50)
        self.tick(58)
        self.assertIsNone(self.window.speech.text)

    def test_escape_cancels_story_without_closing_the_pet(self):
        with patch("time.monotonic", return_value=10):
            self.window._start_cup_story()
            self.window._on_close(None)
        self.assertFalse(self.window.closed)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_settings_story_button_closes_panel_without_saving_drafts(self):
        self.window._open_settings("companion")
        settings = self.window.settings_window
        settings.speech_var.set(True)
        settings.story_buttons["cup"].invoke()
        self.assertFalse(settings.window.winfo_exists())
        self.assertFalse(self.window.preferences.behavior.speech_enabled)
        self.assertEqual(self.window.companion.action, Action.CUP_ENTER)

    def test_reminder_and_settings_preempt_speech_and_disabling_clears_it(self):
        options = replace(self.window.preferences.behavior, speech_enabled=True)
        self.window._apply_behavior(options)
        self.assertTrue(self.window._speech_event("cup_ready", 10))
        self.window._tick_speech(10)
        self.assertTrue(self.window.speech_window.visible)
        self.window.life.model.pending = ("water",)
        self.window._tick_speech(11)
        self.assertFalse(self.window.speech_window.visible)
        self.window.life.model.pending = ()
        self.window._tick_speech(12)
        self.assertFalse(self.window.speech_window.visible)
        self.window._apply_behavior(replace(options, speech_enabled=False))
        self.assertFalse(self.window._speech_event("cup_ready", 40))

    def test_unavailable_session_suppresses_speech(self):
        self.window._apply_behavior(replace(self.window.preferences.behavior, speech_enabled=True))
        self.window.life.presence.value = False
        self.assertFalse(self.window._speech_event("cup_ready", 10))
