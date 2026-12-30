"""The high-DPI stretch keeps the filmed release and is interruptible."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import ImageTk

import test_home_position as home
from lulu_pet.companion import Action, action_duration, begin
from lulu_pet.desktop_image import prepare_actor_frame, resize_sprite
from lulu_pet.gesture_exit import gesture_exit, IDLE_PAW_DRAG_EXIT_LIMIT
from lulu_pet.motion_feel import MotionStyle
from lulu_pet.pet_state import PetMood
from lulu_pet.window_styles import MACOS
from window_test_support import fail_call


class IdleStretchTests(unittest.TestCase):
    tearDown = home.HomePositionTests.tearDown

    def setUp(self):
        home.HomePositionTests.setUp(self)
        self.root.update()
        self.w = self.window

    def start(self, size):
        w = self.w
        if size != w.size_percent:
            w._apply_desktop_options(size, "main", True, False)
            self.root.update_idletasks()
        w.state = replace(w.state, last_interaction_at=self.now, mood=PetMood.IDLE)
        w.ambient_motion.far_since = self.now-6
        w.companion = replace(w.companion, next_habit_at=self.now)
        with patch.object(w.director, "choose", return_value=Action.IDLE_STRETCH) as choose:
            w._tick_state()
        self.assertEqual(choose.call_args.args[0], "solitary")
        self.assertEqual(w.director.recent[-1], Action.IDLE_STRETCH)
        return w.companion.started_at

    def test_original_size_keeps_the_short_shoulder_action(self):
        start = self.start(100)
        self.assertEqual(action_duration(self.w.companion), 2.15)
        self.now = start+1.
        self.w._show_current_frame()
        self.assertEqual(self.w.animator.dense_token, ("idle-shoulder", 27))
        self.assertIsNone(self.w.meal_detail)

    def test_sub_native_scale_needs_no_detail_worker(self):
        self.now = self.start(80)+1.
        self.w._show_current_frame()
        self.assertEqual(self.w.animator.dense_token, ("idle-shoulder", 27))
        self.assertIsNone(self.w.meal_detail)

    def test_large_scale_plays_all_three_seconds_including_the_eye_reopening(self):
        w = self.w
        bond = w.bond
        start = self.start(125)
        self.assertEqual(action_duration(w.companion), 3.)
        for frame in (0, 4, 15, 33, 42, 59, 68, 79, 82, 85, 87, 89):
            self.now = start+frame/30+.0001
            w._tick_state()
            w._show_current_frame()
            self.assertEqual(w.animator.dense_token, ("rest-stretch", frame))
            self.assertTrue(w.animator.raw_dense)
            if frame == 42:
                image = ImageTk.getimage(w.display_frame)
                alpha = image.getchannel("A")
                left, _, right, _ = alpha.crop((0, 0, image.width, 200)).getbbox()
                self.assertGreater(right-left, image.width*.68)
        self.now = start+3.01
        w._tick_state()
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertFalse(w.state.work_mode)
        self.assertEqual(w.bond, bond)

    def test_small_and_missing_detail_profiles_do_not_start_a_background_decode(self):
        clips = self.w.animator.clips
        with patch.dict(clips.specs["rest-stretch"], detail_file=None):
            start = self.start(125)
            self.assertEqual(self.w.companion.action, Action.IDLE_STRETCH)
            self.now = start+.87
            self.w._show_current_frame()
            self.assertIsNone(self.w.meal_detail)

    def test_failed_stretch_detail_is_not_selected_until_the_clip_is_repaired(self):
        w = self.w
        clips = w.animator.clips
        with patch.dict(clips.specs["rest-stretch"], detail_file="test-missing.webp",
                        detail_pages="test-missing.zip"):
            self.start(125)
            self.assertEqual(w.companion.action, Action.IDLE_STRETCH)
            self.assertIn("rest-stretch", clips.detail_failed)
        # A newly repaired archive should become eligible after the normal
        # missing-asset cooldown, not require a restart of the pet.
        self.now += 10
        w._tick_state()
        with patch("time.monotonic", return_value=self.now):
            self.start(125)
        self.assertEqual(w.companion.action, Action.IDLE_FULL_STRETCH)

    def test_smaller_screen_keeps_the_current_film_instead_of_changing_the_arm_pose(self):
        w = self.w
        start = self.start(125)
        self.now = start+1.401
        w._show_current_frame()
        self.assertTrue(w.meal_detail._pending)
        w._apply_desktop_options(100, "main", True, False)
        self.root.update_idletasks()
        self.assertEqual(w.companion.started_at, start)
        self.assertEqual(w.animator.dense_token, ("rest-stretch", 42))
        self.assertFalse(w.meal_detail._pending)
        raw = w.animator.clips.detail_frame(("rest-stretch", 42))
        frame = ImageTk.getimage(w.display_frame)
        self.assertEqual(frame.size, (192, 208))
        mask, expected = prepare_actor_frame(resize_sprite(raw, frame.size), color_key=not MACOS)
        self.assertTrue(expected.convert("RGBa").tobytes() == frame.convert("RGBa").tobytes())
        self.assertTrue(mask.tobytes() == w.animator.alpha.tobytes())

    def short_tap(self, x, y):
        w = self.w
        self.now = self.start(125)+1.401
        w._show_current_frame()
        tap = SimpleNamespace(x_root=w.label.winfo_rootx()+round(x*w.render_scale),
                              y_root=w.label.winfo_rooty()+round(y*w.render_scale))
        w._on_press(tap)
        self.assertTrue(w.idle_paw_press)
        self.assertEqual(w.animator.gesture_exit.first_token, ("rest-stretch", 42))
        self.assertEqual(w.animator.gesture_exit.segments[-1][-1], 0)
        self.now += .025
        w._on_release(tap)
        self.assertFalse(w.idle_paw_press)
        self.assertFalse(w.drag_active)
        self.assertIsNone(w.drag_offset)

    def test_short_head_press_is_not_lost_while_the_arms_come_down(self):
        self.short_tap(83, 63)
        self.assertEqual(self.w.companion.action, Action.RELEASE)
        self.assertAlmostEqual(action_duration(self.w.companion), .4)

    def test_a_queued_head_tap_does_not_treat_the_stretch_as_a_nuzzle(self):
        self.short_tap(83, 63)
        w = self.w
        self.now += .048
        w._show_current_frame()
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.assertEqual(w.animator.dense_token[0], "rest-stretch")
        point = SimpleNamespace(x_root=w.label.winfo_rootx()+105, y_root=w.label.winfo_rooty()+79)
        with patch("lulu_pet.pet_window.touch_targets", new=fail_call(AssertionError, "stretch is still visible")):
            w._on_press(point)
        self.assertEqual(w.ear_press, 0)
        self.now += .03
        w._on_release(point)
        self.finish_interrupted_stretch()

    def test_body_tap_survives_the_stretch_exit(self):
        self.short_tap(114, 138)
        self.assertIsNotNone(self.w.body_tap_at)

    def test_the_pouch_can_request_a_meal_during_the_stretch(self):
        self.short_tap(67, 146)
        self.assertTrue(self.w.companion.meal_in_progress)

    def finish_interrupted_stretch(self):
        w = self.w
        overlapping = False
        seen = set()
        for _ in range(48):
            self.now += 1/30
            w._tick_state()
            w._show_current_frame()
            seen.add(w.animator.dense_token)
            overlapping |= bool(w.animator.gesture_exit and w.animator.exit_segments)
        self.assertIsNone(w.animator.gesture_exit)
        self.assertFalse(w.animator.exit_segments)
        self.assertFalse(overlapping)
        self.assertLess(w.companion.started_at, self.now)
        self.assertTrue(any(not token or token[0] != "rest-stretch" for token in seen))

    def test_a_second_tap_during_the_release_cannot_strand_two_exit_tracks(self):
        self.short_tap(83, 63)
        w = self.w
        self.now += .048
        point = SimpleNamespace(x_root=w.label.winfo_rootx()+105, y_root=w.label.winfo_rooty()+79)
        w._on_press(point)
        self.now += .03
        w._on_release(point)
        self.finish_interrupted_stretch()
        w._feed_from_menu()
        self.now += .2
        w._show_current_frame()
        self.assertTrue(w.companion.meal_in_progress)
        self.assertEqual(w.last_render_request[3], "feed")

    def test_work_change_after_menu_cancellation_does_not_start_a_second_exit(self):
        w = self.w
        self.now = self.start(125)+1.4
        w._show_current_frame()
        with patch.object(w.menu, "tk_popup"):
            w._post_context_menu(715, 440)
        self.assertIsNotNone(w.animator.gesture_exit)
        self.now += .05
        w.work_var.set(True)
        w._toggle_work()
        self.finish_interrupted_stretch()
        self.assertTrue(w.state.work_mode)

    def test_direct_work_change_uses_the_same_short_rising_exit_as_a_tap(self):
        w = self.w
        self.now = self.start(125)+1.4
        w._show_current_frame()
        w.work_var.set(True)
        w._toggle_work()
        self.assertFalse(w.animator.exit_segments)
        self.assertIsNotNone(w.animator.gesture_exit)
        self.assertLessEqual(w.animator.gesture_exit.duration, .34)
        self.assertEqual(w.animator.gesture_exit.segments, (("rest-stretch", 42, 0),))

    def test_a_break_stretch_has_an_exit_even_without_a_reminder_offer(self):
        w = self.w
        w.companion = begin(w.companion, Action.BREAK_STRETCH, self.now-1.8)
        w._show_current_frame()
        self.assertEqual(w.animator.dense_token, ("rest-stretch", 54))
        w._pat_from_menu()
        self.assertIsNotNone(w.animator.gesture_exit)
        self.assertEqual(w.animator.gesture_exit.segments, (("rest-stretch", 54, 89),))
        self.finish_interrupted_stretch()

    def assert_film(self, high, cell):
        w = self.w
        self.assertEqual(w.animator.dense_token, ("rest-stretch", cell))
        clips = w.animator.clips
        source = (clips.detail_frame(("rest-stretch", cell)) if high
                  else clips.frame("rest-stretch", cell/clips.fps))
        displayed = ImageTk.getimage(w.display_frame)
        mask, expected = prepare_actor_frame(resize_sprite(source, displayed.size), color_key=not MACOS)
        self.assertTrue(displayed.convert("RGBa").tobytes() == expected.convert("RGBa").tobytes())
        self.assertTrue(w.animator.alpha.tobytes() == mask.tobytes())

    def test_other_stretches_keep_their_first_take_across_a_scale_change(self):
        w = self.w
        for action in (Action.WORK_END, Action.WORK_STRETCH, Action.BREAK_STRETCH,
                       Action.REST_OFFER, Action.REST_STRETCH, Action.REST_START):
            for large in (True, False):
                with self.subTest(action=action, large=large):
                    self.now += 5
                    w.companion = begin(w.companion, Action.NONE, self.now)
                    w.animator.discard_cancelled_pose(self.now)
                    w._apply_desktop_options(125 if large else 100, "main", True, False)
                    self.now += 1
                    lead = .9 if action == Action.REST_START else 0.
                    w.companion = begin(w.companion, action, self.now-lead-1.401)
                    w._show_current_frame()
                    self.assert_film(large, 42)
                    w._apply_desktop_options(100 if large else 125, "main", True, False)
                    self.assert_film(large, 42)
                    self.assertIsNone(w.meal_detail)
                    self.now += .1
                    w._show_current_frame()
                    self.assert_film(large, 45)

    def test_a_landing_squash_keeps_the_film_during_and_after_the_transform(self):
        actor = self.w.animator
        actor.use_detail = True
        for action in (Action.IDLE_FULL_STRETCH, Action.WORK_END, Action.REST_STRETCH):
            with self.subTest(action=action):
                actor.discard_cancelled_pose(self.now)
                self.now += 4.
                frame = actor.render(("idle", 0), self.now, action.value, 1.401, motion=MotionStyle(squash=.002))
                self.assertFalse(actor.raw_dense)
                self.assertIn("daily_detail", frame.info)
                full = frame.info["daily_detail"]
                self.assertEqual(full.size, (384, 416))
                left, _, right, _ = full.getchannel("A").point(lambda a: 255 if a > 100 else 0).getbbox()
                self.assertGreater(right-left, 260)
                actor.render(("idle", 0), self.now+.04, action.value, 1.441)
                self.assertTrue(actor.raw_dense)
                self.assertEqual(actor.dense_token, ("rest-stretch", 43))

    def test_toilet_offer_preserves_its_original_pose_family_on_exit_at_large_scale(self):
        w = self.w
        w._apply_desktop_options(125, "main", True, False)
        w.companion = begin(w.companion, Action.TOILET_OFFER, self.now-1.401)
        w._show_current_frame()
        self.assertFalse(w.animator.raw_dense)
        self.assertEqual(w.animator.dense_token, ("rest-stretch", 42))
        self.assertIsNone(w.meal_detail)
        w.animator.finish_ground(self.now)
        w.companion = begin(w.companion, Action.NONE, self.now)
        w._show_current_frame()
        self.assert_film(False, 42)

    def test_worker_matches_the_direct_hit_mask_and_clears_on_a_grab(self):
        w = self.w
        self.now = self.start(125)+.401
        w._show_current_frame()
        worker = w.meal_detail
        self.assertIsNotNone(worker)
        token = ("rest-stretch", 13)
        size = (w.display_frame.width(), w.display_frame.height())
        prepared = worker._pending[token, size].result(timeout=5)
        self.assertLessEqual(len(worker._pending), worker.LIMIT)
        self.assertTrue(all(k[0][0] == "rest-stretch" for k in worker._pending))
        self.now += 1/30
        w._show_current_frame()
        self.assertEqual(w.animator.dense_token, token)
        self.assertIs(w.animator.alpha, prepared[0])
        displayed = ImageTk.getimage(w.display_frame).convert("RGBa")
        self.assertTrue(displayed.tobytes() == prepared[1].convert("RGBa").tobytes())
        point = SimpleNamespace(x_root=self.root.winfo_x()+130, y_root=self.root.winfo_y()+173)
        w._on_press(point)
        self.assertFalse(worker._pending)
        w._on_release(point)

    def test_startup_failure_still_delivers_this_frame_in_full_detail(self):
        w = self.w
        start = self.start(125)
        with (patch("lulu_pet.desktop_image.ThreadPoolExecutor", side_effect=fail_call(RuntimeError, "no worker")) as create,
              self.assertLogs("lulu_pet.desktop_image", level="WARNING") as logs,
              patch.object(w.animator, "display_detail", new=Mock(wraps=w.animator.display_detail)) as direct):
            for index in (10, 11, 12):
                self.now = start+index/30+.001
                w._show_current_frame()
                self.assertEqual(direct.call_args.args[1], ("rest-stretch", index))
                self.assertEqual(w.animator.alpha.size, (240, 260))
                self.assertEqual(str(w.label.cget("image")), str(w.display_frame))
            self.assertEqual(create.call_count, 1)
            self.assertEqual(len(logs.records), 1)
            self.assertFalse(w.meal_detail._pending)
        # The captured traceback includes this test frame and its Tk root.
        logs.records.clear()

    def test_grabbing_at_full_extension_follows_the_hand_before_the_paws_finish(self):
        w = self.w
        start = self.start(125)
        self.now = start+1.8
        w._show_current_frame()
        self.assertEqual(w.animator.dense_token, ("rest-stretch", 54))
        origin = self.root.winfo_x(), self.root.winfo_y()
        point = SimpleNamespace(x_root=origin[0]+130, y_root=origin[1]+173)
        w._on_press(point)
        self.now += .02
        dest = SimpleNamespace(x_root=point.x_root-48, y_root=point.y_root-24)
        w._on_drag(dest)
        self.root.update_idletasks()
        self.assertTrue(w.drag_active)
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), (origin[0]-48, origin[1]-24))
        exit_track = w.animator.gesture_exit
        self.assertLessEqual(exit_track.duration, IDLE_PAW_DRAG_EXIT_LIMIT)
        self.assertTrue(exit_track.first_raw)
        self.assertEqual(exit_track.first_token, ("rest-stretch", 54))
        self.assertEqual(exit_track.segments[-1][-1], 89)
        self.now += .2
        w._show_current_frame()
        self.assertEqual(w.animator.dense_token, ("rest-stretch", 89))
        self.now += .05
        w._show_current_frame()
        self.assertEqual(w.last_render_request[3], "lift")
        w._on_release(dest)

    def test_interrupting_a_rise_retraces_it_and_a_release_continues_forward(self):
        self.start(125)
        actor = self.w.animator
        name = self.w.companion.action.value
        for index, expected in ((10, 0), (22, 0), (59, 89), (82, 89)):
            track = gesture_exit(actor.clips, name, ("rest-stretch", index), "pet", self.now, None)
            self.assertIsNotNone(track)
            self.assertLessEqual(track.duration, .34)
            self.assertEqual(track.segments[-1][-1], expected)
        for index in (0, 89):
            self.assertIsNone(gesture_exit(actor.clips, name, ("rest-stretch", index), "pet", self.now, None))

    def test_dragging_during_the_rise_shows_one_neutral_frame_even_if_the_next_tick_is_early(self):
        w = self.w
        self.now = self.start(125)+1.401
        w._show_current_frame()
        point = SimpleNamespace(x_root=self.root.winfo_x()+140, y_root=self.root.winfo_y()+175)
        w._on_press(point)
        self.now += .012
        dest = SimpleNamespace(x_root=point.x_root-48, y_root=point.y_root-24)
        w._on_drag(dest)
        trigger = self.now
        frames = []
        for elapsed in (0., .033, .066, .1, .132, .165, .196):
            self.now = trigger+elapsed
            w._show_current_frame()
            self.root.update_idletasks()
            frames.append(w.animator.dense_token)
        self.assertEqual(frames[0], ("rest-stretch", 42))
        self.assertEqual(frames[-2:], [("rest-stretch", 0), ("lift-enter", 0)])
        self.assertEqual(len(set(frames)), len(frames))
        self.assertIsNone(w.animator.gesture_exit)
        w._on_release(dest)
