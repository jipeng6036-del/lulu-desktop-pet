from dataclasses import replace
import unittest

from lulu_pet.companion import (
    Action, Companion, Gaze, advance, autonomous, balance_hat, begin, boop, feed, follow_gaze,
    guard_hat, highfive, idle_frame, meet_palm, play, pose_for, release_head, sleep, stroke_head, touch_head,
)


class CompanionTests(unittest.TestCase):
    def test_head_touch_grows_into_a_nuzzle_and_releases_gently(self):
        state = touch_head(Companion.new(0.0), now=1.0)
        state = stroke_head(stroke_head(state, 1.2), 1.4)
        self.assertEqual(state.strokes, 2)
        self.assertEqual(pose_for(state, 1.8).clip, "petting")
        self.assertEqual(advance(state, 10.0).action, Action.PET)
        released = release_head(state, now=10.0)
        self.assertEqual(pose_for(released, 10.4).frame, 3)
        self.assertEqual(advance(released, 11.0).action, Action.CUDDLE)
        self.assertEqual(advance(released, 12.1).action, Action.NONE)

    def test_three_rapid_taps_protect_the_hat(self):
        state = Companion.new(0.0)
        for timestamp in (1.0, 1.3, 1.6):
            state = touch_head(state, timestamp)
            state = release_head(state, timestamp + 0.05)
        self.assertEqual(state.action, Action.PROTECT)
        self.assertEqual(pose_for(state, 2.0).clip, "protect_hat")

    def test_feeding_has_all_stages_and_a_full_belly_cooldown(self):
        state = feed(Companion.new(0.0), 1.0)
        frames = [pose_for(state, 1.0 + t * 0.54).frame for t in range(10)]
        self.assertEqual(set(frames), set(range(8)))
        self.assertEqual(feed(state, 2.0), state)
        finished = advance(state, 6.5)
        self.assertEqual(feed(finished, 10.0).action, Action.FULL)
        self.assertEqual(feed(finished, state.feed_available_at).action, Action.FEED)

    def test_feeding_is_not_interrupted_by_a_head_click_or_a_habit(self):
        state = feed(Companion.new(0.0), 1.0)
        self.assertEqual(touch_head(state, 2.0), state)
        self.assertEqual(autonomous(state, 4.0, True), state)

    def test_sleep_has_yawn_breathing_wake_and_greeting(self):
        state = sleep(Companion.new(0.0), 1.0, seconds=20.0)
        self.assertEqual(pose_for(state, 1.7).frame, 1)
        self.assertIn(pose_for(state, 5.0).frame, (3, 4, 5))
        awake = advance(state, 21.0)
        self.assertEqual(awake.action, Action.WAKE)
        self.assertEqual(advance(awake, 22.7).action, Action.WAVE)

    def test_touching_sleepy_pet_wakes_it_before_petting(self):
        state = touch_head(sleep(Companion.new(0.0), 0.0), 10.0)
        self.assertEqual(state.action, Action.WAKE)
        state = release_head(state, 10.1)
        state = advance(state, 11.7)
        self.assertEqual(state.action, Action.RELEASE)

    def test_highfive_requires_the_palm_and_times_out(self):
        state = highfive(Companion.new(0.0), 1.0)
        self.assertEqual(meet_palm(state, 1.2, 0.28, 0.4), state)
        self.assertEqual(meet_palm(state, 2.0, 0.2, 0.9), state)
        self.assertEqual(meet_palm(state, 2.0, 0.28, 0.4).action, Action.CONTACT)
        self.assertEqual(advance(state, 6.1).action, Action.NONE)

    def test_habits_are_spaced_and_can_be_suppressed(self):
        state = Companion.new(1000.0)
        self.assertEqual(autonomous(state, 1034.0, True), state)
        self.assertEqual(autonomous(state, 1035.0, False), state)
        acted = autonomous(state, 1035.0, True)
        self.assertEqual(acted.action, Action.BAG)
        self.assertEqual(acted.next_habit_at, 1070.0)
        self.assertEqual(autonomous(acted, 1071.0, True), acted)

    def test_gaze_eases_toward_cursor_and_returns_to_neutral(self):
        gaze = follow_gaze(Gaze(), 200, 0, 0.033, 1.0)
        self.assertGreater(gaze.x, 0.0)
        self.assertLess(gaze.x, 1.0)
        for i in range(50):
            gaze = follow_gaze(gaze, 200, 0, 0.033, 1.0 + i * 0.033)
        self.assertEqual(gaze.direction, 2)
        for i in range(100):
            gaze = follow_gaze(gaze, 1000, 1000, 0.033, 3.0 + i * 0.033)
        self.assertIsNone(gaze.direction)

    def test_repeated_requests_do_not_skip_the_waking_transition(self):
        state = feed(sleep(Companion.new(0.0), 0.0), 1.0)
        self.assertEqual(feed(state, 1.1).action, Action.WAKE)
        self.assertEqual(feed(state, 1.1).started_at, 1.0)
        self.assertEqual(advance(feed(state, 1.1), 2.7).action, Action.FEED)

    def test_every_autonomous_habit_is_reachable(self):
        state = Companion.new(0.0)
        actions = []
        for timestamp in (35.0, 70.0, 105.0, 140.0):
            state = advance(state, timestamp)
            state = autonomous(state, timestamp, True)
            actions.append(state.action)
        self.assertEqual(actions, [Action.BAG, Action.HAT, Action.WAVE, Action.HIGHFIVE])

    def test_releasing_the_head_does_not_drop_a_queued_meal(self):
        state = touch_head(sleep(Companion.new(0.0), 0.0), 1.0)
        state = feed(state, 1.2)
        state = release_head(state, 1.3)
        self.assertEqual(state.wake_into, Action.FEED)
        self.assertEqual(advance(state, 2.7).action, Action.FEED)

    def test_meal_is_reserved_from_waking_through_the_last_bite(self):
        waking = feed(sleep(Companion.new(0), 0), 1)
        eating = advance(waking, 3)
        self.assertEqual(eating.action, Action.FEED)
        for phase in (waking, eating):
            for gesture in (touch_head, boop, highfive, balance_hat, guard_hat):
                with self.subTest(phase=phase.action, gesture=gesture.__name__):
                    self.assertIs(gesture(phase, phase.started_at+.1), phase)
            for action in (Action.DANCE, Action.TICKLE):
                self.assertIs(play(phase, action, phase.started_at+.1), phase)
        self.assertFalse(advance(eating, 10).meal_in_progress)

    def test_work_release_chooses_one_cuddle_without_changing_default_cuddle(self):
        state = touch_head(Companion.new(0.0), 0.0)
        state = stroke_head(state, 0.15)
        state = stroke_head(state, 0.30)
        self.assertEqual(release_head(state, 0.45).action, Action.CUDDLE)
        self.assertEqual(release_head(state, 0.45, work_mode=True).action, Action.WORK_CUDDLE)
        state = replace(state, strokes=4)
        self.assertEqual(release_head(state, 0.45, work_mode=True).action, Action.WORK_CUDDLE)

    def test_idle_blink_is_brief_and_not_a_rapid_loop(self):
        closed = sum(idle_frame(t / 100) == 3 for t in range(440))
        self.assertEqual(closed, 13)
        self.assertEqual(idle_frame(2.0), 0)

    def test_blink_period_can_vary_without_changing_default_timing(self):
        self.assertEqual(Companion.new(0).blink_period, 4.4)
        closed = sum(idle_frame(t / 100, 5.0) == 3 for t in range(500))
        self.assertEqual(closed, 13)
        self.assertEqual(idle_frame(2.8, 5.0), 1)

    def test_variable_blink_changes_each_period_without_skipping_frames(self):
        samples = [index / 100 for index in range(3600)]
        frames = [idle_frame(now, variable=True) for now in samples]
        onsets = [now for now, current, previous in zip(samples, frames, [2] + frames)
                  if current == 3 and previous != 3]
        intervals = [round(after - before, 2) for before, after in zip(onsets, onsets[1:])]
        self.assertGreaterEqual(len(set(intervals)), 6)
        self.assertTrue(all(3.89 <= interval <= 4.91 for interval in intervals), intervals)
        self.assertEqual(set(frames), {0, 1, 2, 3, 4, 5})
        self.assertEqual(idle_frame(2.0), 0)


if __name__ == "__main__":
    unittest.main()
