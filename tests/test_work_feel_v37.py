from dataclasses import replace
import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action, Companion, begin, release_head, touch_head
from lulu_pet.motion_feel import MotionFeel


class WorkFeelModelTests(unittest.TestCase):
    def test_long_gentle_hold_has_a_warm_release_without_repeated_strokes(self):
        state = touch_head(Companion.new(0), 10)
        self.assertEqual(release_head(state, 10.2).action, Action.RELEASE)
        self.assertEqual(release_head(state, 12).action, Action.CUDDLE)

    def test_press_feedback_is_small_and_returns_without_moving_the_window(self):
        feel = MotionFeel(0)
        values = [feel.sample(i/60, False, (100, 100), pressed=True).squash for i in range(1, 13)]
        self.assertGreater(values[5], 0.003)
        self.assertLess(max(values), 0.02)
        for i in range(13, 100):
            last = feel.sample(i/60, False, (100, 100))
        self.assertLess(abs(last.squash), 0.00001)
        self.assertEqual(feel.position, (100, 100))


class WorkFeelWindowTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    event = desktop_tests.DesktopWindowV3Tests.event

    def tick(self, now):
        with patch('time.monotonic', return_value=now):
            self.window._advance_state()
            self.root.after_cancel(self.window.state_job)
            self.window._show_current_frame()

    def test_explicit_work_entry_and_exit_have_distinct_finite_rituals(self):
        with patch('time.monotonic', return_value=10):
            self.window.work_var.set(True)
            self.window._toggle_work()
        self.assertEqual(self.window.companion.action.value, 'work_begin')
        self.tick(14)
        self.assertEqual(self.window.companion.action, Action.NONE)
        with patch('time.monotonic', return_value=15):
            self.window.work_var.set(False)
            self.window._toggle_work()
        self.assertEqual(self.window.companion.action.value, 'work_end')
        self.tick(20)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_quiet_mode_does_not_play_a_work_ritual(self):
        self.window.state = replace(self.window.state, quiet_mode=True)
        self.window.work_var.set(True)
        self.window._toggle_work()
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_settings_apply_keeps_the_opening_ritual_until_the_panel_closes(self):
        self.window._open_settings('companion')
        with patch('time.monotonic', return_value=10):
            self.window.work_var.set(True)
            self.window._toggle_work()
        self.tick(70)
        self.assertEqual(self.window.companion.action.value, 'work_begin')
        self.window.settings_window.close()
        self.tick(71)
        self.assertEqual(self.window.companion.action.value, 'work_begin')
        self.tick(74)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_short_manual_touch_returns_to_quiet_work_without_extra_action(self):
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.companion = release_head(touch_head(self.window.companion, 10), 10.2)
        self.tick(11.1)
        self.assertEqual(self.window.companion.action, Action.NONE)
        self.assertIsNone(self.window.fetch_game)
        self.assertIsNone(self.window.speech.text)
        self.tick(15.5)
        self.assertEqual(self.window.companion.action, Action.NONE)

    def test_touching_a_work_nap_wakes_before_returning_the_touch(self):
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.companion = begin(self.window.companion, Action.WORK_NAP, 10)
        with patch('time.monotonic', return_value=12):
            self.window._show_current_frame()
            self.window._on_press(self.event(96, 75))
        self.assertEqual(self.window.companion.action, Action.WAKE)
        self.assertEqual(self.window.companion.wake_into, Action.PET)

    def start_nap_touch(self):
        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, 10)
        with patch("time.monotonic", return_value=12):
            w._show_current_frame()
            w._on_press(self.event(96, 75))
        self.assertEqual(w.companion.wake_into, Action.PET)
        return w.companion.started_at + w.companion.wake_duration

    def test_still_holding_after_wakeup_hands_over_to_a_live_head_stroke(self):
        w = self.window
        end = self.start_nap_touch()
        self.tick(end-.02)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.tick(end+.02)
        self.assertEqual(w.companion.action, Action.PET)
        self.assertIsNotNone(w.live_touch.contact)
        self.assertTrue(w.companion.touching_head)
        for delay, x in ((.25, 88), (.61, 105)):
            with patch("time.monotonic", return_value=end+delay):
                w._on_drag(self.event(x, 75))
                w._show_current_frame()
        with patch("time.monotonic", return_value=end+.8):
            w._on_release(self.event(105, 75))
        self.assertEqual(w.companion.action, Action.WORK_CUDDLE)
        self.assertEqual(w.bond.pets, 1)
        self.assertIsNone(w.live_touch.contact)

    def test_release_can_beat_the_wakeup_poll_without_losing_a_long_hold(self):
        w = self.window
        w.gemini_var.set(True)
        end = self.start_nap_touch()
        with patch("time.monotonic", return_value=end+.45):
            w._on_release(self.event(96, 75))
        self.assertEqual(w.companion.action, Action.WORK_CUDDLE)
        self.assertFalse(w.companion.touching_head)
        films = []
        after = []
        for i in range(90):
            self.tick(end+.45+i/30)
            if w.animator.live_film_token:
                films.append(w.live_touch.pose)
            elif films and w.animator.dense_token:
                after.append(w.animator.dense_token)
        self.assertGreater(len(films), 35)
        self.assertGreater(max(pose.relax for pose in films), .85)
        self.assertGreater(max(pose.film_weight for pose in films), .8)
        self.assertLessEqual(films[0].film_frame, 2)
        self.assertGreaterEqual(films[-1].film_frame, 41)
        self.assertFalse({"touch-nuzzle", "gemini-nuzzle-release"} & {name for name, _ in after})
        self.assertEqual(w.companion.action, Action.NONE)

    def test_early_release_after_waking_eases_into_the_classic_nuzzle(self):
        w = self.window
        w.gemini_var.set(False)
        end = self.start_nap_touch()
        self.tick(end+.01)
        self.tick(end+.06)
        current = w.live_touch.pose
        with patch("time.monotonic", return_value=end+.07):
            w._on_release(self.event(96, 75))
        self.assertEqual(w.companion.action, Action.WORK_CUDDLE)
        poses = []
        # Allow the final wake frames to land before the contact starts.
        for i in range(45):
            self.tick(end+.07+i/30)
            poses.append(w.live_touch.pose)
        self.assertEqual(poses[0], current)
        self.assertGreater(max(p.relax for p in poses), .85)
        self.assertLess(max(abs(a.relax-b.relax) for a, b in zip(poses, poses[1:])), .24)
        self.assertTrue(all(p.film_weight == 0 for p in poses))

    def test_normal_wake_release_cannot_reuse_the_preceding_stroke(self):
        w = self.window
        w.state = replace(w.state, work_mode=False)
        w.animator.last_pet_age = 1.5
        w.companion = begin(w.companion, Action.SLEEP, 10)
        with patch("time.monotonic", return_value=10.4):
            w._show_current_frame()
            w._on_press(self.event(96, 75))
        end = w.companion.started_at + w.companion.wake_duration
        self.assertEqual(w.companion.wake_into, Action.PET)
        with patch("time.monotonic", return_value=end+.01):
            w._on_release(self.event(96, 75))
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.assertEqual(w.animator.pet_release_from, 0)
        self.assertNotEqual(w.animator.dense_token[0], "touch-relax-exit")

    def test_short_tap_during_wakeup_waits_to_release(self):
        w = self.window
        end = self.start_nap_touch()
        with patch("time.monotonic", return_value=12.12):
            w._on_release(self.event(96, 75))
        self.assertEqual(w.companion.wake_into, Action.RELEASE)
        self.tick(end+.04)
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.assertIsNone(w.live_touch.contact)
        self.assertEqual(w.bond.pets, 0)

    def test_a_cancelled_hold_never_starts_a_nuzzle_after_wakeup(self):
        w = self.window
        end = self.start_nap_touch()
        self.tick(end+.05)
        with patch("time.monotonic", return_value=end+1.7):
            w._cancel_pointer_press()
        self.assertNotIn(w.companion.action, {Action.CUDDLE, Action.WORK_CUDDLE})
        self.assertIsNone(w.live_touch.contact)
        self.assertEqual(w.bond.pets, 0)

    def test_dragging_after_waking_cancels_the_held_pet(self):
        w = self.window
        end = self.start_nap_touch()
        self.tick(end+.02)
        event = self.event(155, 85)
        with patch("time.monotonic", return_value=end+.3):
            w._on_drag(event)
            self.assertTrue(w.drag_active)
            self.assertIsNone(w.live_touch.contact)
            w._on_release(event)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertIsNone(w.companion.wake_touch_at)
        self.assertEqual(w.bond.pets, 0)

    def test_paused_nap_uses_frozen_pose_for_the_next_menu_touch(self):
        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, 10)
        with patch("time.monotonic", return_value=12):
            w._show_current_frame()
            w.paused_var.set(True)
            w._toggle_paused()
        with patch("time.monotonic", return_value=20):
            w._pat_from_menu()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.companion.wake_into, Action.PET)
        self.assertFalse(w.state.paused)

    def test_menu_during_work_nap_wake_finishes_the_displayed_stretch(self):
        self.window.state = replace(self.window.state, work_mode=True)
        self.window.companion = begin(self.window.companion, Action.WORK_NAP, 10)
        with patch('time.monotonic', return_value=17.2):
            self.window._show_current_frame()
            clip, index = self.window.animator.dense_token
            self.assertEqual(clip, "work-nap-wake")
            self.window._hat_from_menu()
        self.assertEqual(self.window.companion.action, Action.HAT)
        self.assertEqual(self.window.animator.gesture_exit.segments, ((clip, index, 47),))

    def test_menu_pat_after_pausing_a_stretch_joins_without_waiting_again(self):
        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_STRETCH, 10)
        with patch("time.monotonic", return_value=10.7):
            w._show_current_frame()
            w.paused_var.set(True)
            w._toggle_paused()
        with patch("time.monotonic", return_value=70.7):
            w._pat_from_menu()
        self.assertEqual(w.companion.action, Action.PET)
        self.assertFalse(w.state.paused)
        self.assertLess(w.animator.exit_finishes_at, 74)
        self.assertLess(w.companion.started_at, 74)
        self.tick(74)
        self.assertFalse(w.animator.exit_segments)

    def test_manual_twenty_second_rest_during_work_nap_has_a_deadline(self):
        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, 10)
        with patch("time.monotonic", return_value=12):
            w._show_current_frame()
            w.paused_var.set(True)
            w._toggle_paused()
        with patch("time.monotonic", return_value=42):
            w._rest_from_menu()
        self.assertEqual(w.companion.action, Action.SLEEP)
        self.assertEqual(w.companion.sleep_until, 62)
        self.tick(61.9)
        self.assertEqual(w.companion.action, Action.SLEEP)
        self.tick(62.1)
        self.assertEqual(w.companion.action, Action.WAKE)

    def test_opening_settings_during_a_work_nap_does_not_turn_it_into_permanent_sleep(self):
        w = self.window
        w.state = replace(w.state, work_mode=True)
        w.companion = begin(w.companion, Action.WORK_NAP, 10)
        with patch("time.monotonic", return_value=12):
            w._show_current_frame()
            shown = w.animator.dense_token
            w._open_settings("companion")
            self.assertEqual(w.animator.sleep_family, "work-nap")
            self.assertEqual(w.animator.dense_token, shown)
            w.settings_window.close()
        self.tick(16.4)
        self.assertEqual(w.animator.dense_token[0], "work-nap-wake")
        self.tick(18.5)
        self.assertEqual(w.companion.action, Action.NONE)
        self.tick(20)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_tapping_the_head_after_pausing_a_cuddle_has_only_one_pause(self):
        w = self.window
        w.companion = begin(w.companion, Action.CUDDLE, 12)
        with patch("time.monotonic", return_value=12.4):
            w._show_current_frame()
            self.assertEqual(w.animator.dense_token[0], "touch-nuzzle")
            w.paused_var.set(True)
            w._toggle_paused()
        with patch("time.monotonic", return_value=42.4):
            w._on_press(self.event(96, 75))
        self.assertFalse(w.state.paused)
        self.assertEqual(w.companion.action, Action.PET)
        self.assertTrue(w.animator.exit_segments)
        self.assertAlmostEqual(w.animator.exit_started_at, 42.4)
        self.assertLess(w.companion.started_at, 44)
        with patch("time.monotonic", return_value=42.45):
            w._on_release(self.event(96, 75))
        self.tick(44)
        self.assertFalse(w.animator.exit_segments)

    def test_cup_wait_clicks_reply_instead_of_petting_or_feeding(self):
        for index, point in enumerate(((96, 75), (108, 139), (60, 145))):
            start = 10+index*20
            with patch('time.monotonic', return_value=start):
                self.window._start_cup_story()
            self.tick(start+3.7)
            self.assertEqual(self.window.companion.action, Action.CUP_WAIT)
            event = self.event(*point)
            with patch('time.monotonic', return_value=start+3.8):
                self.window._on_press(event)
                self.assertEqual(self.window.companion.action, Action.CUP_WAIT)
                self.window._on_release(event)
            self.assertEqual(self.window.companion.action, Action.WATER_THANKS)
            self.assertEqual(self.window.companion.feed_available_at, 0)
            self.tick(start+8)

    def test_work_rendering_uses_continuous_clips_not_static_sleep_poses(self):
        for action in ('work_begin', 'work_end', 'work_breathe', 'work_nap', 'work_stretch'):
            with self.subTest(action=action):
                frame = self.window.animator._dense_frame(action, .3)
                self.assertIsNotNone(frame)
                self.assertIsNotNone(frame.getbbox())
