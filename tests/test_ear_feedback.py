"""An ear tap should stay on the ear as Lulu leans into a touch."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageTk

import test_work_touch_preview as preview
from lulu_pet.companion import Action, begin
from lulu_pet.interaction import HitZone, ear_side, hit_zone, is_hat, is_nose, touch_ear_centers, touch_targets
from lulu_pet.pet_window import _flick_ear


class EarPatchTests(unittest.TestCase):
    def test_both_clipped_tips_fold_down_without_moving_the_rest_of_the_face(self):
        for scale in (1, 2):
            base = Image.new("RGBA", (192*scale, 208*scale))
            base.paste((238, 159, 42, 255), (0, 88*scale, 192*scale, 101*scale))
            for side, x in ((-1, 6), (1, 186)):
                with self.subTest(side=side, scale=scale):
                    moved = _flick_ear(base, side, .74, (x, 88), fold=True)
                    tip = 0 if side < 0 else moved.width-1
                    self.assertLess(moved.getpixel((tip, 88*scale))[3], 128)
                    self.assertGreater(moved.getpixel((tip, 90*scale))[3], 192)
                    diff = ImageChops.difference(base, moved)
                    diff.paste(0, (max(0, x-10)*scale, 79*scale, min(x+10, 192)*scale, 97*scale))
                    self.assertIsNone(diff.getbbox(alpha_only=False))


class EarFeedbackTests(unittest.TestCase):
    setUp = preview.WorkTouchPreviewTests.setUp
    act = preview.WorkTouchPreviewTests.act
    paint = preview.WorkTouchPreviewTests.paint
    slow_touch = preview.WorkTouchPreviewTests.slow_touch

    def event(self, x=96, y=75):
        scale = self.pet.render_scale
        return preview.WorkTouchPreviewTests.event(self, round(x*scale), round(y*scale))

    def nuzzle(self, *, work=False, frame=12):
        w = self.pet
        w.state = replace(w.state, work_mode=work)
        w.work_var.set(work)
        end, event = self.slow_touch()
        self.act(end, w._on_release, event)
        for index in range(frame+1):
            self.paint(end + index/30)
        self.assertEqual(w.companion.action, Action.WORK_CUDDLE if work else Action.CUDDLE)
        return end + frame/30

    def photo(self, at):
        with patch("time.monotonic", new=lambda: at):
            self.pet._show_current_frame()
        return ImageTk.getimage(self.pet.display_frame).convert("RGBa")

    def check_tap(self, at, side, x, y, box):
        w = self.pet
        scale = w.render_scale
        original = w.companion.action, w.companion.started_at, w.bond, w.companion.head_clicks
        self.assertTrue(w._opaque_at(round(x*scale), round(y*scale)))
        event = self.event(x, y)
        self.act(at+.001, w._on_press, event)
        self.assertEqual(w.ear_press, side)
        self.act(at+.04, w._on_release, event)
        tap, w.ear_tap = w.ear_tap, None
        self.assertEqual(tap, (at+.04, side))
        self.assertEqual((w.companion.action, w.companion.started_at, w.bond, w.companion.head_clicks), original)
        still = self.photo(at+.08)
        w.ear_tap = tap
        flick = self.photo(at+.08)
        delta = ImageChops.difference(still, flick)
        self.assertIsNotNone(delta.getbbox(alpha_only=False))
        delta.paste(0, tuple(round(edge*scale) for edge in box))
        self.assertIsNone(delta.getbbox(alpha_only=False))
        self.photo(at+.27)
        self.assertIsNone(w.last_render_request[14])

    def test_the_far_ear_moves_with_the_cheek_even_at_the_right_edge(self):
        self.check_tap(self.nuzzle(), 1, 186, 87, (172, 70, 192, 102))

    def test_the_near_ear_does_not_restart_the_nuzzle_as_a_head_press(self):
        self.check_tap(self.nuzzle(), -1, 118, 50, (102, 31, 134, 66))

    def test_work_touch_preserves_the_ongoing_lean(self):
        self.check_tap(self.nuzzle(work=True), -1, 48, 50, (30, 31, 65, 67))

    def test_a_fractional_high_dpi_ear_tap_stays_on_the_visible_ear(self):
        w = self.pet
        display = replace(w.region.primary, scale=1.965)
        region = preview.DesktopRegion((display,))
        w.display_provider = lambda: region
        w.region = region
        with patch("time.monotonic", new=lambda: 100.05):
            w._apply_desktop_options(100, display.id, False, True)
            w.root.update_idletasks()
        self.assertAlmostEqual(w.render_scale, 1.965)
        self.assertEqual(w.root.winfo_width(), round(192*1.965))
        self.check_tap(self.nuzzle(), -1, 118, 50, (101, 30, 135, 66))

    def test_a_single_edge_pixel_cannot_pull_the_ear_down_to_the_cheek(self):
        w = self.pet
        w.gemini_var.set(True)
        at = self.nuzzle(work=True)
        centers = []
        for j in range(13, 22):
            self.paint(at+(j-12)/30)
            if j >= 18:
                centers.append(touch_ear_centers(w.last_actor_pose)[1])
        self.assertTrue(all(118 <= x <= 124 for x, _ in centers), centers)
        self.assertLessEqual(max(y for _, y in centers)-min(y for _, y in centers), 2, centers)

    def check_leaning_face(self, point, reaction):
        w = self.pet
        at = self.nuzzle()
        self.assertTrue(w._opaque_at(*point))
        previous = w.last_actor_pose.tobytes()
        event = self.event(*point)
        self.act(at+.005, w._on_press, event)
        self.assertEqual(w.press_zone, HitZone.HEAD)
        self.assertEqual(w.ear_press, 0)
        self.assertEqual(w.companion.action, reaction)
        if reaction != Action.PET:
            self.assertTrue(w.last_actor_pose.tobytes() == previous)
        self.act(at+.055, w._on_release, event)

    def test_the_little_orange_can_be_tapped_while_leaning_to_the_edge(self):
        self.check_leaning_face((163, 55), Action.CAP_GUARD)

    def test_the_visible_nose_can_be_booped_during_a_nuzzle(self):
        self.check_leaning_face((141, 109), Action.BOOP)

    def test_a_cheek_at_the_idle_nose_location_is_a_regular_head_touch(self):
        self.check_leaning_face((96, 91), Action.PET)

    def right_nuzzle(self, frame):
        w = self.pet
        w.gemini_var.set(True)
        self.act(101., w._on_press, self.event())
        self.act(101.24, w._on_drag, self.event(87))
        self.act(101.52, w._on_drag, self.event(106))
        for step in range(16, 29):
            self.paint(101.+step/30)
        released = 101.+29/30
        self.act(released, w._on_release, self.event(106))
        for step in range(frame+1):
            self.paint(released+step/30)
        self.assertEqual(w.companion.action, Action.WORK_CUDDLE)
        self.assertEqual(w.animator.live_film_token[0], "gemini-nuzzle")
        return released+frame/30

    def check_right_nuzzle_handoff(self, frame, point, reaction, clip):
        w = self.pet
        at = self.right_nuzzle(frame)
        shown = w.last_actor_pose.tobytes()
        self.act(at+.005, w._on_press, self.event(*point))
        self.assertEqual(w.companion.action, reaction)
        self.assertTrue(w.last_actor_pose.tobytes() == shown)
        self.act(at+.052, w._on_release, self.event(*point))
        for step in range(1, 32):
            self.paint(at+.052+step/30)
            token = w.animator.dense_token
            if token and token[0] == clip:
                self.assertLessEqual(token[1], 1)
                break
        else:
            self.fail(f"Never played {clip} after the nuzzle")

    def test_booping_a_work_nuzzle_starts_at_the_actual_lean(self):
        self.check_right_nuzzle_handoff(19, (108, 98), Action.BOOP, "touch-boop")

    def test_guarding_the_hat_on_the_way_back_starts_at_the_actual_lean(self):
        self.check_right_nuzzle_handoff(30, (114, 40), Action.CAP_GUARD, "act-cap_guard")

    def check_features(self, expected):
        actor = self.pet.last_actor_pose
        ears = touch_ear_centers(actor)
        target = touch_targets(actor, ears)
        for point, part in expected.items():
            with self.subTest(point=point, part=part):
                self.assertGreaterEqual(actor.getpixel(point)[3], 96)
                for scale in (1., 1.25, 1.965):
                    args = (*[round(n*scale) for n in (*point, 192, 208)], target)
                    side = ear_side(*args, centers=ears)
                    if side:
                        result = "left" if side < 0 else "right"
                    elif is_hat(*args):
                        result = "hat"
                    elif is_nose(*args):
                        result = "nose"
                    else:
                        result = hit_zone(*args).value
                    self.assertEqual(result, part, (point, scale, ears))

    def test_leaning_cheeks_hat_leaf_and_low_ear_share_the_visible_head(self):
        self.nuzzle()
        self.check_features({(92, 85): "head", (94, 98): "head", (163, 95): "head",
                             (141, 73): "head", (174, 44): "hat", (190, 94): "right",
                             (178, 59): "hat", (172, 69): "head",
                             (80, 158): "pouch", (133, 150): "body", (141, 109): "nose"})

    def test_chin_and_ear_remain_touchable_halfway_through_the_lean(self):
        self.nuzzle(frame=6)
        self.check_features({(173, 67): "right", (172, 68): "right",
                             (130, 125): "head", (105, 120): "head", (115, 120): "head"})

    def test_turning_head_keeps_hat_edge_distinct_from_visible_yellow_forehead(self):
        self.right_nuzzle(14)
        self.check_features({(52, 92): "head", (55, 99): "head",
                             (120, 42): "hat", (121, 45): "hat", (92, 47): "head",
                             (110, 52): "head", (110, 96): "nose"})

    def test_the_raised_ear_tip_still_accepts_a_tap_during_the_return(self):
        self.right_nuzzle(34)
        self.check_features({(71, 38): "left", (69, 39): "left"})

    def test_the_far_cheek_has_room_to_turn_without_extending_below_the_jaw(self):
        self.right_nuzzle(10)
        self.check_features({(44, 94): "head", (47, 100): "head", (49, 104): "head", (95, 144): "body"})

    def test_clipping_at_the_far_edge_only_adds_tolerance_outside_the_ear(self):
        self.nuzzle(frame=13)
        ears = touch_ear_centers(self.pet.last_actor_pose)
        self.assertEqual(ears[1], (186, 88))
        self.assertEqual(ear_side(376, 188, 377, 409, centers=ears), 1)
        self.assertEqual(ear_side(347, 172, 377, 409, centers=ears), 0)
        self.assertEqual(ear_side(0, 188, 377, 409, centers=((6, 88), None)), -1)

    def check_crossing_the_edge(self, frame, *, starts_clipped):
        w = self.pet
        at = self.nuzzle(frame=frame)
        center = touch_ear_centers(w.last_actor_pose)[1]
        self.assertEqual(center[0] > 182, starts_clipped)
        event = self.event(*center)
        self.act(at+.001, w._on_press, event)
        self.act(at+.024, w._on_release, event)
        tap = w.ear_tap
        self.assertEqual(tap, (at+.024, 1))
        for step in range(1, 5):
            stamp = at+.024+step/30
            w.ear_tap = None
            self.paint(stamp)
            pose = w.last_actor_pose
            center = touch_ear_centers(pose)[1]
            w.ear_tap = tap
            self.photo(stamp)
            _, amount = w.last_render_request[14]
            expected = _flick_ear(pose, 1, amount, center, fold=starts_clipped)
            self.assertTrue(w.last_actor_pose.tobytes() == expected.tobytes())
        self.assertNotEqual(center[0] > 182, starts_clipped)

    def test_ear_flick_keeps_its_direction_when_turning_towards_the_edge(self):
        self.check_crossing_the_edge(8, starts_clipped=False)

    def test_ear_flick_keeps_its_direction_when_turning_back_from_the_edge(self):
        self.check_crossing_the_edge(24, starts_clipped=True)

    def test_a_second_face_tap_tracks_the_lean_while_the_first_reply_is_pending(self):
        w = self.pet
        at = self.nuzzle()
        self.act(at+.005, w._on_press, self.event(141, 109))
        self.act(at+.04, w._on_release, self.event(141, 109))
        self.paint(at+.065)
        self.assertEqual(w.companion.action, Action.BOOP)
        self.assertEqual(w.animator.dense_token[0], "touch-nuzzle")
        self.assertTrue(w._opaque_at(163, 55))
        self.act(at+.07, w._on_press, self.event(163, 55))
        self.assertEqual(w.press_zone, HitZone.HEAD)
        self.assertEqual(w.companion.action, Action.CAP_GUARD)
        self.act(at+.10, w._on_release, self.event(163, 55))
        for i in range(1, 32):
            self.paint(at+.1+i/30)
            token = w.animator.dense_token
            if token and token[0] == "act-cap_guard":
                break
        else:
            self.fail("The second tap never reached the hat reaction")

    def check_head_press_during_non_flick_pose(self, action):
        w = self.pet
        w.companion = begin(w.companion, action, 101.)
        self.paint(101.12)
        self.assertEqual(w.companion.action, action)
        self.assertTrue(w._opaque_at(59, 48))
        self.act(101.13, w._on_press, self.event(59, 48))
        self.assertEqual(w.ear_press, 0)
        self.act(101.17, w._on_release, self.event(59, 48))
        self.assertIsNone(w.ear_tap)

    def test_the_protect_pose_does_not_swallow_a_tap_on_an_idle_ear_location(self):
        self.check_head_press_during_non_flick_pose(Action.PROTECT)

    def test_finishing_a_brush_does_not_queue_an_invisible_flick(self):
        self.check_head_press_during_non_flick_pose(Action.BRUSH_EXIT)

    def test_idle_flick_requests_precise_timing_only_during_visible_motion(self):
        w = self.pet
        w.ear_tap = 101., -1
        ticks = []
        with patch.object(w.interaction_timer, "set_active", new=ticks.append), \
                patch.object(w, "_schedule_frame", new=lambda: None), \
                patch.object(w.root, "winfo_viewable", new=lambda: True):
            for age in (-.01, .01, .19, .21):
                with patch("time.monotonic", new=lambda: 101.+age):
                    w._advance_frame()
            for mode in ("quiet", "reduced", "observation"):
                w.state = replace(w.state, quiet_mode=mode=="quiet")
                w.observation = mode=="observation"
                w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=mode=="reduced"))
                with patch("time.monotonic", new=lambda: 101.1):
                    w._advance_frame()
        self.assertEqual(ticks, [False, True, True, False, False, False, False])

    def test_a_real_lift_overrides_the_ear_tap_during_a_lean(self):
        w = self.pet
        at = self.nuzzle()
        event = self.event(118, 50)
        self.act(at+.01, w._on_double_click, event)
        self.assertEqual(w.ear_press, -1)
        self.assertEqual(w.companion.action, Action.CUDDLE)
        self.act(at+.05, w._on_drag, self.event(125, 52))
        self.assertFalse(w.drag_active)
        moved = self.event(150, 67)
        self.act(at+.10, w._on_drag, moved)
        self.assertTrue(w.drag_active)
        self.act(at+.21, w._on_release, moved)
        self.assertIsNone(w.ear_tap)
        self.assertIsNone(w.drag_start)

    def test_quiet_and_reduced_motion_do_not_inject_a_flick(self):
        w = self.pet
        at = self.nuzzle()
        for index, reduced in enumerate((False, True)):
            with self.subTest(reduced=reduced):
                w.state = replace(w.state, quiet_mode=not reduced)
                w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=reduced))
                stamp = at+.05*index
                w.ear_tap = None
                still = self.photo(stamp)
                w.ear_tap = stamp-.04, -1
                tapped = self.photo(stamp)
                self.assertTrue(still.tobytes() == tapped.tobytes())
                self.assertIsNone(w.last_render_request[14])

    def test_a_tap_on_the_leaning_face_cannot_use_the_idle_ear_location(self):
        w = self.pet
        at = self.nuzzle()
        self.assertTrue(w._opaque_at(134, 55))
        event = self.event(134, 55)
        self.act(at+.01, w._on_press, event)
        self.assertEqual(w.ear_press, 0)
        self.act(at+.06, w._on_release, event)
        self.assertIsNone(w.ear_tap)

    def test_an_ear_tap_brings_forward_one_frame_without_rendering_in_the_button_handler(self):
        w = self.pet
        event = self.event(59, 48)
        self.act(101., w._on_press, event)
        old = w.frame_job = w.root.after(1000, w._queue_frame)
        previous = w.display_frame
        self.act(101.04, w._on_release, event)
        self.assertIs(w.display_frame, previous)
        self.assertNotIn(old, w.root.tk.call("after", "info"))
        first = w.frame_job
        with patch("time.monotonic", new=lambda: 101.04):
            w.root.update_idletasks()
        self.assertNotIn(first, w.root.tk.call("after", "info"))
        self.assertIn(w.frame_job, w.root.tk.call("after", "info"))
        side, strength = w.last_render_request[14]
        self.assertEqual(side, -1)
        self.assertGreater(strength, .25)

    def test_silent_ear_feedback_does_not_reschedule_the_animation_timer(self):
        w = self.pet
        event = self.event(134, 48)
        old = w.frame_job = w.root.after(1000, w._queue_frame)
        for i, quiet in enumerate((True, False)):
            w.state = replace(w.state, quiet_mode=quiet)
            w.preferences = replace(w.preferences, behavior=replace(w.preferences.behavior, reduced_motion=not quiet))
            self.act(101.+i, w._on_press, event)
            self.act(101.04+i, w._on_release, event)
            self.assertEqual(w.frame_job, old)
            self.assertIn(old, w.root.tk.call("after", "info"))

    def test_an_ear_tap_during_a_short_release_still_has_feedback(self):
        w = self.pet
        self.act(101., w._on_press, self.event(96, 75))
        self.act(101.13, w._on_release, self.event(96, 75))
        self.paint(101.23)
        self.assertEqual(w.companion.action, Action.RELEASE)
        self.check_tap(101.23, 1, 134, 47, (114, 30, 151, 66))
