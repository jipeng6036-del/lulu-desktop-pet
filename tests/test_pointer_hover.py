from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lulu_pet.ambient_motion import AmbientMotion, AmbientPose
from lulu_pet.animation import CrownGlance, PouchHover
from lulu_pet.companion import Action, begin
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
import test_work_touch_preview as preview


class NearbyPointerTests(unittest.TestCase):
    def test_pouch_exit_opens_the_eyes_without_starting_a_delayed_look_back(self):
        pose = AmbientPose(.2, -1.7, 3.2)
        eyes = (-1.7, 3.)
        hover = PouchHover.start(2., 4.4)
        motion = AmbientMotion(2.)
        motion.eye_x, motion.eye_y = eyes
        motion.head_x, motion.head_y = pose.head_x, pose.head_y
        before = hover.sample(pose, 2.36, eyes, 0.)
        release = hover.leave(2.36, motion)
        pose = replace(pose, head_x=motion.head_x, head_y=motion.head_y)
        eyes = motion.eyes
        self.assertEqual(before, release.sample(pose, 2.36, eyes, 0.))
        samples = [release.sample(pose, 2.36+i*.02, eyes, 0.) for i in range(13)]
        self.assertEqual(samples[0][2], 1.)
        self.assertTrue(all(a[2] >= b[2] for a, b in zip(samples, samples[1:])))
        self.assertEqual(samples[8][2], 0.)
        self.assertTrue(all(gaze[1] > 2. for _, gaze, _ in samples))
        self.assertEqual(samples[-1], (pose, eyes, 0.))
        self.assertIsNone(release.leave(2.6, motion))
        near_blink = PouchHover.start(4.1, 4.4)
        self.assertFalse(near_blink.extra_blink)
        self.assertEqual(near_blink.sample(pose, 4.46, eyes, .25)[2], .25)

    def test_the_crown_glance_reuses_a_nearby_natural_blink(self):
        for start in (4.4-.75, 4.4-.2, 4.4, 4.4+.18, 4.4+.35):
            with self.subTest(start=start):
                glance = CrownGlance.start(start, 4.4)
                self.assertEqual(max(glance.closure(start+i/60) for i in range(61)), 0.)
        separate = CrownGlance.start(2., 4.4)
        self.assertEqual(separate.closure(2.35), 1.)
        self.assertEqual((separate.closure(3.), separate.look_y(3.)), (0., 108.))

    def test_each_side_acquires_outside_the_canvas_in_normal_and_work(self):
        cases = ((-28, 60, -1, 0), (220, 60, 1, 0), (96, -28, 0, -1), (96, 236, 0, 1),
                 (-24, -24, -1, -1), (216, 232, 1, 1))
        for mode in ("normal", "work"):
            for x, y, dx, dy in cases:
                with self.subTest(mode=mode, point=(x, y)):
                    motion = AmbientMotion(0)
                    motion.look(0, 600, 600, mode, allowed=True, crown=False)
                    motion.look(0.005, x, y, mode, allowed=True, crown=False)
                    self.assertTrue(motion.hovering)
                    for sign, amount in zip((dx, dy), motion.eyes):
                        if sign:
                            self.assertGreater(sign * amount, 1.5)
                    self.assertLess(abs(motion.head_x) + abs(motion.head_y), 0.5)
                    for tick in range(1, 12):
                        motion.look(tick * 0.05, x, y, mode, allowed=True, crown=False)
                    for sign, amount in zip((dx, dy), (motion.head_x, motion.head_y)):
                        if sign:
                            self.assertGreater(sign * amount, 2.0)

    def test_exit_hysteresis_and_eye_head_settle_without_snapping(self):
        motion = AmbientMotion(0)
        motion.look(0.0, 240, 60, "work", allowed=True, crown=False)
        motion.look(0.05, 253, 60, "work", allowed=True, crown=False)
        self.assertTrue(motion.hovering)
        before = motion.eyes[0]
        motion.look(0.10, 262, 60, "work", allowed=True, crown=False)
        self.assertFalse(motion.hovering)
        self.assertGreater(motion.eyes[0], before * 0.5)
        self.assertLess(motion.eyes[0], before)
        for tick in range(3, 43):
            motion.look(tick * 0.05, 262, 60, "work", allowed=True, crown=False)
        self.assertFalse(motion.tracking)


class HoverPresentationTests(unittest.TestCase):
    setUp = preview.WorkTouchPreviewTests.setUp
    event = preview.WorkTouchPreviewTests.event

    def sample(self, now, cursor):
        reads = 0
        def read(_root):
            nonlocal reads
            reads += 1
            return cursor

        with patch("lulu_pet.pet_window.desktop_pointer", new=read), patch("time.monotonic", new=lambda: now):
            self.pet._advance_motion()
            self.pet.root.after_cancel(self.pet.motion_job)
            self.pet._show_current_frame()
        return reads, self.pet.last_render_request

    def point(self, x, y):
        return Point(self.pet.label.winfo_rootx() + round(x * self.pet.render_scale),
                     self.pet.label.winfo_rooty() + round(y * self.pet.render_scale))

    def nod_at_side(self, start=101, x=174):
        for offset, y in ((0, 53), (.2, 98), (.4, 53), (.6, 98), (.8, 53), (1., 53)):
            self.sample(start+offset, self.point(x, y))

    def ordinary_idle(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False, mood=PetMood.IDLE, last_interaction_at=100.)
        w.companion = replace(begin(w.companion, Action.NONE, 100.), blink_period=4.1)
        return self.point(96, 33)

    def test_lingering_on_the_orange_gets_one_glance_then_a_soft_blink(self):
        w = self.pet
        fruit = self.ordinary_idle()
        bond = w.bond
        frames = []
        for i in range(58):
            calls, request = self.sample(100.+i/30, fruit)
            self.assertEqual(calls, 1)
            self.assertEqual(request[3], "none")
            frames.append(request[12])
        self.assertTrue(all(p.eyelid == 0 for p in frames[:17]))
        self.assertLess(min(p.head_y for p in frames[17:27]), -.5)
        closed = [n for n, p in enumerate(frames) if p.eyelid == 8]
        self.assertGreaterEqual(len(closed), 3)
        self.assertEqual(closed, list(range(closed[0], closed[-1]+1)))
        self.assertTrue(all(p.eyelid == 0 for p in frames[36:]))
        self.assertTrue(1.6 < max(p.head_y for p in frames) < 3.)
        self.assertEqual((w.companion.action, w.bond), (Action.NONE, bond))

    def test_pouch_dwell_dips_then_looks_back_once_without_feeding(self):
        self.ordinary_idle()
        w = self.pet
        bag = self.point(65, 148)
        before = w.bond, w.companion.feed_available_at, w.state.last_interaction_at
        frames, eyes = [], []
        for i in range(82):
            reads, request = self.sample(100.+i/30, bag)
            self.assertEqual(reads, 1)
            self.assertEqual(request[3], "none")
            frames.append(request[12])
            eyes.append(request[11])
        self.assertTrue(all(p.pouch_sway == 0 and p.eyelid == 0 for p in frames[:17]))
        self.assertGreater(max(p.pouch_sway for p in frames), 1.5)
        self.assertLess(min(p.pouch_sway for p in frames), -.6)
        self.assertGreater(frames[23].head_y, 5.5)
        self.assertEqual(frames[23].eyelid, 0)
        self.assertLess(frames[37].head_y, -.5)
        self.assertEqual(eyes[37], (0., 0.))
        self.assertGreater(eyes[50][1], 2.)
        # The unchanged natural blink clock reaches 25 * 4.1 at frame 75.
        closed = [n for n, p in enumerate(frames[:75]) if p.eyelid == 8]
        self.assertGreaterEqual(len(closed), 2)
        self.assertEqual(closed, list(range(closed[0], closed[-1]+1)))
        self.assertTrue(all(p.pouch_sway == 0 for p in frames[50:]))
        self.assertTrue(all(p.eyelid == 0 for p in frames[50:75]))
        self.assertEqual(frames[78].eyelid, 8)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual((w.bond, w.companion.feed_available_at, w.state.last_interaction_at), before)

    def test_pouch_exit_fades_only_the_current_pose_then_waits_for_a_new_dwell(self):
        self.ordinary_idle()
        bag = self.point(65, 148)
        for i in range(23):
            _, request = self.sample(100.+i/30, bag)
        previous = request[12]
        self.assertGreater(previous.pouch_sway, 1.5)
        tail = [self.sample(100.+i/30, None if i < 25 else bag)[1][12] for i in range(23, 40)]
        self.assertGreater(tail[0].pouch_sway, 1.3)
        self.assertTrue(all(a.pouch_sway >= b.pouch_sway for a, b in zip(tail, tail[1:])))
        self.assertEqual(tail[7].pouch_sway, 0.)
        self.assertTrue(all(p.eyelid == 0 and p.head_y > 0 for p in tail))
        for i in range(40, 48):
            self.sample(100.+i/30, bag)
        self.assertGreater(self.pet.last_render_request[12].pouch_sway, 1.5)

    def test_pouch_wait_requires_the_visible_fish_and_an_uninterrupted_free_pointer(self):
        self.ordinary_idle()
        w = self.pet
        bag = self.point(65, 148)
        for i in range(9):
            self.sample(100.+i/10, self.point(78, 167))  # shorts, inside the generous click target
        self.assertIsNone(w.pouch_hover)
        with patch.object(w, "_opaque_at", return_value=False):
            for i in range(9):
                self.sample(101.+i/10, bag)
        with patch("lulu_pet.pet_window.pointer_buttons_pressed", return_value=True):
            for i in range(9):
                self.sample(102.+i/10, bag)
        with patch.object(w.life.model, "pending", ("water",)):
            for i in range(9):
                self.sample(103.+i/10, bag)
        for t in (104., 104.2, 104.4, 104.9, 105.1):
            self.sample(t, bag)
            self.assertIsNone(w.pouch_hover)
        self.sample(105.3, bag)
        self.sample(105.5, bag)
        self.assertIsNotNone(w.pouch_hover)
        w.state = replace(w.state, work_mode=True)
        self.sample(105.55, bag)
        self.assertIsNone(w.pouch_hover)
        self.assertEqual(w.last_render_request[12].pouch_sway, 0.)

    def test_leaving_as_lulu_looks_up_never_returns_to_the_old_pouch_target(self):
        self.ordinary_idle()
        bag = self.point(65, 148)
        for i in range(35):
            self.sample(100.+i/30, bag)
        self.assertLess(self.pet.last_render_request[12].head_y, 0.)
        tail = [self.sample(100.+i/30, None)[1] for i in range(35, 52)]
        self.assertLessEqual(max(frame[12].head_y for frame in tail), .05)
        self.assertTrue(all(not frame[11] or abs(frame[11][1]) < .1 for frame in tail))
        self.assertIsNone(self.pet.pouch_hover)

    def test_an_elsewhere_click_cannot_snap_the_pouch_during_exit(self):
        self.ordinary_idle()
        bag = self.point(65, 148)
        for i in range(23):
            self.sample(100.+i/30, bag)
        self.sample(100.77, None)
        with patch("lulu_pet.pet_window.pointer_buttons_pressed", return_value=True):
            _, frame = self.sample(100.8, self.point(172, 164))
            self.assertGreater(frame[12].pouch_sway, .9)
            self.sample(101., self.point(172, 164))
        self.assertIsNone(self.pet.pouch_hover)

    def test_dwell_starts_after_landing_and_a_late_sample_still_shows_the_start(self):
        self.ordinary_idle()
        bag = self.point(65, 148)
        w = self.pet
        w.motion_feel.drop_at = 100.
        for t in (100., 100.2, 100.4, 100.58):
            self.sample(t, bag)
            self.assertIsNone(w.pouch_hover_at)
        # The sample at .62 still sees the last presented landing frame.
        # The first sample over standing artwork arrives at .82.
        for t in (100.62, 100.82, 101.02, 101.15, 101.35):
            self.sample(t, bag)
            self.assertIsNone(w.pouch_hover)
        self.assertAlmostEqual(w.pouch_hover_at, 100.82)
        _, first = self.sample(101.53, bag)
        self.assertIsNotNone(w.pouch_hover)
        self.assertEqual(first[12].pouch_sway, 0.)
        self.assertGreater(self.sample(101.71, bag)[1][12].pouch_sway, 1.5)

    def test_pausing_does_not_hold_lulu_in_a_pouch_blink(self):
        self.ordinary_idle()
        w = self.pet
        for i in range(29):
            self.sample(100.+i/30, self.point(65, 148))
        self.assertEqual(w.last_render_request[12].eyelid, 8)
        with patch("time.monotonic", return_value=100.94):
            w.paused_var.set(True)
            w._toggle_paused()
        self.assertTrue(w.state.paused)
        self.assertEqual(w.last_render_request[12].eyelid, 0)
        self.assertEqual(w.last_render_request[12].pouch_sway, 0.)
        self.assertIsNone(w.pouch_hover)

    def test_pressing_during_the_pouch_blink_hands_off_to_the_real_meal(self):
        self.ordinary_idle()
        w = self.pet
        for i in range(29):
            self.sample(100.+i/30, self.point(65, 148))
        self.assertEqual(w.last_render_request[12].eyelid, 8)
        with patch("time.monotonic", return_value=100.95):
            event = self.event(65, 148)
            w._on_press(event)
            self.assertIsNone(w.pouch_hover)
            self.assertEqual(w.companion.action, Action.NONE)
            w._on_release(event)
        self.assertEqual(w.companion.action, Action.FEED)

    def test_dragging_during_a_pouch_look_cannot_turn_into_a_meal(self):
        self.ordinary_idle()
        w = self.pet
        for i in range(24):
            self.sample(100.+i/30, self.point(65, 148))
        self.assertGreater(w.last_render_request[12].pouch_sway, 1.)
        previous = w.companion.feed_available_at
        origin = self.event(65, 148)
        move = self.event(170, 192)
        with patch("time.monotonic", return_value=100.8):
            w._on_press(origin)
        with patch("time.monotonic", return_value=100.86):
            w._on_drag(move)
            self.assertTrue(w.drag_active)
            self.assertIsNone(w.pouch_hover)
            self.assertIsNone(w.pouch_hover_at)
        with patch("time.monotonic", return_value=101.2):
            w._on_release(move)
        self.assertIsNone(w.drag_offset)
        self.assertNotIn(w.companion.action, {Action.FEED, Action.FULL})
        self.assertEqual(w.companion.feed_available_at, previous)

    def test_leaving_the_orange_mid_blink_finishes_opening_with_no_snap(self):
        fruit = self.ordinary_idle()
        lids = []
        for i in range(42):
            _, request = self.sample(100.+i/30, fruit if i < 26 else None)
            lids.append(request[12].eyelid)
        self.assertEqual(lids[25], 8)
        self.assertLessEqual(max(abs(a-b) for a, b in zip(lids[25:], lids[26:])), 3)
        self.assertEqual(lids[-1], 0)

    def test_dragging_over_the_orange_or_working_does_not_start_a_glance(self):
        w = self.pet
        fruit = self.ordinary_idle()
        for working in (False, True):
            w.state = replace(w.state, work_mode=working)
            with patch("lulu_pet.pet_window.pointer_buttons_pressed", new=lambda: not working):
                for i in range(31):
                    _, request = self.sample(100.+i/30+working*1.1, fruit)
                    self.assertEqual(request[12].eyelid, 0)

    def test_a_real_touch_owns_the_orange_during_the_blink(self):
        w = self.pet
        fruit = self.ordinary_idle()
        for i in range(27):
            self.sample(100.+i/30, fruit)
        self.assertEqual(w.last_render_request[12].eyelid, 8)
        with patch("time.monotonic", new=lambda: 100.88):
            event = self.event(96, 33)
            w._on_press(event)
            w._on_release(event)
        self.assertEqual(w.companion.action, Action.CAP_GUARD)
        self.assertIsNone(w.crown_glance)

    def test_crown_dwell_restarts_after_a_sampling_gap_and_waits_during_a_reminder(self):
        w = self.pet
        fruit = self.ordinary_idle()
        for t in (100., 100.2, 100.4, 100.9, 101.1):
            self.sample(t, fruit)
        self.assertIsNone(w.crown_glance)
        with patch.object(w.life.model, "pending", ("water",)):
            for i in range(10):
                self.sample(101.2+i*.1, fruit)
        self.assertIsNone(w.crown_glance)
        self.assertIsNone(w.crown_hover_at)
        for i in range(8):
            self.sample(102.2+i*.1, fruit)
        self.assertIsNotNone(w.crown_glance)

    def test_two_vertical_loops_then_a_pause_get_a_single_nod_without_rewards(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False, mood=PetMood.WAITING)
        w._apply_desktop_options(140, "preview", True, False)
        w.root.geometry("+-700+-400")
        w.root.update()
        before = w.bond
        self.nod_at_side(x=14)
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertEqual(w.bond, before)
        self.assertIsNone(w.fetch_game)
        self.assertIsNone(w.dance_session)
        self.assertIsNone(w.return_target)
        self.assertGreater(abs(w.last_render_request[12].head_x), 2)
        w.companion = begin(w.companion, Action.NONE, 103)
        self.nod_at_side(104)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_pointer_nod_follows_the_same_face_through_a_blink_and_back(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        self.nod_at_side()
        poses = []
        for frame in range(32):
            now = 102 + frame/30
            if frame % 3 == 0:
                with patch("time.monotonic", return_value=now):
                    w._tick_state()
            _, request = self.sample(now, self.point(174, 53))
            self.assertEqual(request[3], "none")
            poses.append(request[12])
        self.assertTrue(all(pose.head_x > 2.5 for pose in poses))
        self.assertGreater(max(pose.head_y for pose in poses), poses[0].head_y+4)
        self.assertEqual(max(pose.eyelid for pose in poses[6:15]), 8)
        self.assertLess(max(abs(a.head_y-b.head_y) for a, b in zip(poses, poses[1:])), 1.65)
        self.assertAlmostEqual(poses[-1].head_y, w.ambient_motion.head_y)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_pointer_nod_does_not_change_the_authored_story_ending(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        w.companion = begin(w.companion, Action.NOD, 101)
        self.sample(101.3, self.point(174, 75))
        self.assertEqual(w.animator.dense_token[0], "act-nod")

    def test_missing_cursor_does_not_complete_a_horizontal_shake(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        for tick, x in enumerate((160, 32, 160, None)):
            self.sample(101+tick*.2, None if x is None else self.point(x, 76))
        self.assertNotEqual(w.companion.action, Action.DANCE)

    def test_horizontal_shake_still_plays_the_dance(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        for tick, x in enumerate((160, 32, 160, 32)):
            self.sample(101+tick*.2, self.point(x, 76))
        self.assertEqual(w.companion.action, Action.DANCE)

    def test_dragging_in_a_nearby_app_is_not_play(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        with patch("lulu_pet.pet_window.pointer_buttons_pressed", return_value=True):
            self.nod_at_side()
            for tick, x in enumerate((160, 32, 160, 32)):
                self.sample(103+tick*.2, self.point(x, 76))
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertTrue(w.ambient_motion.tracking)
        self.nod_at_side(104)
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)

    def test_desk_gestures_do_not_dismiss_reminders_or_interrupt_away(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        w.life.away = True
        self.nod_at_side()
        for tick, x in enumerate((160, 32, 160, 32)):
            self.sample(103+tick*.2, self.point(x, 76))
        self.assertTrue(w.life.away)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_pointer_games_wait_for_ordinary_idle_without_overlays(self):
        w = self.pet
        for number, block in enumerate(("work", "quiet", "reduced", "observation", "reminder", "settings", "task")):
            with self.subTest(block=block):
                w.state = replace(w.state, work_mode=block == "work", quiet_mode=block == "quiet")
                w.preferences = replace(w.preferences, behavior=replace(
                    w.preferences.behavior, reduced_motion=block == "reduced"))
                w.observation = block == "observation"
                start = 101+number*20
                with patch.object(w.life.model, "pending", ("water",) if block == "reminder" else ()), \
                     patch.object(w, "_settings_visible", return_value=block == "settings"), \
                     patch.object(w, "_task_is_visible", return_value=block == "task"):
                    self.nod_at_side(start)
                    for tick, x in enumerate((160, 32, 160, 32)):
                        self.sample(start+2+tick*.2, self.point(x, 76))
                self.assertEqual(w.companion.action, Action.NONE)
                self.assertIsNone(w.pointer_play.nod)

    def test_touch_takes_over_even_halfway_through_the_reply(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        self.nod_at_side()
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)
        event = self.event()
        with patch("time.monotonic", return_value=102.3):
            w._on_press(event)
            self.assertEqual(w.companion.action, Action.PET)
            w._on_release(event)
        self.assertNotEqual(w.companion.action, Action.MIRROR_NOD)

    def start_visible_reply(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False)
        self.nod_at_side()
        self.sample(102.21, self.point(174, 53))
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)

    def test_tapping_the_body_during_a_reply_keeps_the_tap_feedback(self):
        self.start_visible_reply()
        w = self.pet
        event = self.event(112, 145)
        with patch("time.monotonic", return_value=102.23):
            w._on_press(event)
            self.assertTrue(w.body_tap_press)
            self.assertEqual(w.state.mood, PetMood.IDLE)
            w._on_release(event)
            self.assertIsNotNone(w.body_tap_at)

    def test_tapping_an_ear_during_a_reply_does_not_count_as_a_head_press(self):
        self.start_visible_reply()
        w = self.pet
        event = self.event(136, 49)
        with patch("time.monotonic", return_value=102.23):
            w._on_press(event)
            self.assertEqual(w.ear_press, 1)
            w._on_release(event)
            self.assertEqual(w.ear_tap, (102.23, 1))
        self.assertEqual(w.companion.head_clicks, ())

    def test_pouch_or_context_menu_cancels_the_reply_immediately(self):
        self.start_visible_reply()
        w = self.pet
        with patch("time.monotonic", return_value=102.23), patch.object(w.menu, "tk_popup"):
            w._post_context_menu(200, 100)
            self.assertEqual(w.companion.action, Action.NONE)
        self.nod_at_side(116)
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)
        with patch("time.monotonic", return_value=117.2):
            w._on_press(self.event(60, 145))
            self.assertEqual(w.companion.action, Action.NONE)
            w._cancel_pointer_press()

    def test_waiting_lets_the_expression_finish_before_the_nod_starts(self):
        w = self.pet
        w.state = replace(w.state, work_mode=False, mood=PetMood.WAITING)
        self.nod_at_side()
        self.assertEqual(w.companion.action, Action.MIRROR_NOD)
        pending = w.animator.gesture_exit
        self.assertIsNotNone(pending)
        self.assertGreaterEqual(w.companion.started_at, pending.end)
        seen = []
        for tick in range(1, 61):
            now = 102 + tick/30
            with patch("time.monotonic", return_value=now):
                w._tick_state()
            _, request = self.sample(now, self.point(174, 53))
            if w.animator.gesture_exit is None and w.companion.action == Action.MIRROR_NOD:
                seen.append(request[12])
        self.assertGreaterEqual(len(seen), 25)
        self.assertGreater(max(p.head_y for p in seen), 4)
        self.assertEqual(max(p.eyelid for p in seen), 8)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_waiting_keeps_its_expression_and_layers_hover_at_negative_scaled_position(self):
        self.pet.state = replace(self.pet.state, work_mode=False, mood=PetMood.WAITING)
        self.pet._apply_desktop_options(140, "preview", True, False)
        self.pet.root.geometry("+-700+-400")
        self.pet.root.update()
        cursor = self.point(223, 64)
        self.assertLess(cursor.x, 0)
        self.assertGreater(cursor.x, self.pet.label.winfo_rootx() + self.pet.label.winfo_width())
        calls, request = self.sample(101.0, cursor)
        self.assertEqual(calls, 1)
        self.assertEqual(request[3], "expression-waiting")
        self.assertGreater(request[11][0], 1.5)
        self.assertIsNotNone(request[12])
        self.assertFalse(self.pet.animator.raw_dense)
        for tick in range(1, 40):
            calls, request = self.sample(101.0 + tick * 0.05, None)
        self.assertEqual(request[3], "expression-waiting")
        self.assertIsNone(request[11])
        self.assertIsNone(request[12])
        self.assertTrue(self.pet.animator.raw_dense)

    def test_press_drag_game_and_calm_options_take_priority_over_hover(self):
        cursor = self.point(-28, 60)
        _, request = self.sample(101.0, cursor)
        self.assertLess(request[11][0], -1.5)
        self.pet.drag_offset = (96, 75)
        calls, request = self.sample(101.05, cursor)
        self.assertEqual(calls, 0)
        self.assertIsNone(request[11])
        self.pet.drag_active = True
        _, request = self.sample(101.10, cursor)
        self.assertEqual(request[3], "lift")
        self.assertIsNone(request[11])
        self.pet.drag_offset = None
        self.pet.drag_active = False
        self.pet.companion = begin(self.pet.companion, Action.FEED, 101.15)
        _, request = self.sample(101.15, cursor)
        self.assertEqual(request[3], "feed")
        self.assertIsNone(request[11])
        self.pet.companion = begin(self.pet.companion, Action.NONE, 101.2)
        self.pet.rhythm_game = SimpleNamespace(pose=lambda now: ("rhythm-ready", 0, 0))
        _, request = self.sample(101.2, cursor)
        self.assertEqual(request[3], "rhythm-ready")
        self.assertIsNone(request[11])
        self.pet.rhythm_game = None
        for quiet, reduced in ((True, False), (False, True)):
            self.pet.state = replace(self.pet.state, quiet_mode=quiet)
            self.pet.preferences = replace(self.pet.preferences, behavior=replace(
                self.pet.preferences.behavior, reduced_motion=reduced))
            _, request = self.sample(101.25 + reduced * 0.05, cursor)
            self.assertIsNone(request[11])
            self.assertEqual((request[12].head_x, request[12].head_y), (0, 0))
