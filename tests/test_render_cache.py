from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from math import cos, pi
from pathlib import Path
from threading import current_thread
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageTk

from lulu_pet.ambient_motion import AmbientPose
from lulu_pet.animation import _submit_gaze, transform_pose, warp_head
from lulu_pet.companion import Action, begin
from lulu_pet.desktop_image import transform_sprite
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.motion_feel import MotionStyle
from lulu_pet.pet_state import PetMood
from lulu_pet.pet_window import PetWindow
from lulu_pet.window_styles import MACOS
from window_test_support import fail_call


ASSETS = Path(__file__).resolve().parents[1] / "assets/lulu"


class GazeBandTests(unittest.TestCase):
    def test_split_keeps_exact_pixels_at_the_seam_and_at_transparent_edges(self):
        image = Image.new("RGBA", (384, 416), (170, 63, 203, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((82, 39, 289, 345), fill=(180, 67, 33, 115))
        for y in (0, 109, 110, 209, 210, 249, 250):
            draw.line((0, y, 293, y), fill=(231, y, 82, 255))
        original = image.tobytes()
        matrix = (.9962, 0., .7296, 0., 1.0048, -1.7952)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for x, y in ((-18., -15.), (-.7, 1.5), (8.74, 2.19), (18., 15.)):
                head = (96+x, 75+y, 100, 90)
                expected = warp_head(image, (96, 75, 100, 90), head, floor=125)
                expected = transform_pose(expected, image.size, matrix)
                actual = _submit_gaze(pool, image, head, matrix).result(timeout=5)
                self.assertTrue(actual.tobytes() == expected.tobytes(), (x, y))
        self.assertTrue(image.tobytes() == original)


class RenderCacheTests(unittest.TestCase):
    @unittest.skipIf(MACOS, "Windows colour-key hit testing")
    def test_press_rebound_and_first_exit_frame_do_not_restore_floating_hits(self):
        w = self.window
        w.companion = begin(w.companion, Action.NONE, 100)
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=100)
        with patch.object(w, "_task_pose", return_value=("crying", 0)) as task:
            self.show(100)
            self.show(100.54)
            w.motion_feel.release_body_press(100.55)
            for when in (100.57, 100.573):
                with self.subTest(time=when):
                    if when > 100.57:
                        task.return_value = None
                    frame = self.show(when)
                    self.assertEqual(w.animator.dense_token, ("expression-crying", 9))
                    self.assertFalse(w.animator.raw_dense)
                    self.assertFalse(w._opaque_at(74, 224))
                    self.assertEqual(ImageTk.getimage(frame).getpixel((74, 224))[3], 0)

    def test_repeated_task_marker_does_not_prefetch_forward_while_rewinding(self):
        w = self.window
        w.companion = begin(w.companion, Action.NONE, 100)
        w.state = replace(w.state, mood=PetMood.IDLE, last_interaction_at=100)
        with patch.object(w, "_task_pose", return_value=("failed", 0)) as task:
            self.show(100)
            self.show(100.937)
            self.assertEqual(w.animator.dense_token, ("expression-failed", 20))
            self.assertTrue(w.meal_detail._pending)
            task.return_value = None
            self.show(100.94)
            task.return_value = ("failed", 0)
            self.show(100.972)
            self.assertIsNotNone(w.animator.gesture_exit)
            self.assertLess(w.animator.dense_token[1], 20)
            self.assertFalse(w.meal_detail._pending)
            self.assertIsNone(w.meal_detail._loop)

    def test_waiting_intro_and_reduced_pose_use_their_own_folded_paws(self):
        actor = self.window.animator

        def check(base, before, after):
            self.assertTrue(before.getchannel("A").tobytes() == after.getchannel("A").tobytes())
            for box in ((0, 0, 384, 195), (0, 280, 184, 416), (0, 340, 384, 416)):
                self.assertTrue(after.crop(box).tobytes() == before.crop(box).tobytes())
            reference = base.resize(after.size, Image.Resampling.LANCZOS)
            for box in ((124, 234, 166, 260), (218, 235, 258, 267), (247, 285, 272, 313)):
                expected = reference.crop(box).convert("RGB").tobytes()
                def error(image):
                    actual = image.crop(box).convert("RGB").tobytes()
                    return sum(abs(a-b) for a, b in zip(expected, actual))
                self.assertGreater(error(before), 0)
                self.assertLess(error(after), error(before)*.15)

        for index in (1, 2):
            with self.subTest(daily=index):
                key = "waiting", index
                with Image.open(ASSETS/f"daily-detail/waiting-frame_{index+1:03}.png") as original:
                    check(actor.images[key], original.convert("RGBA"), actor.daily_detail[key])
        for index in range(8):
            with self.subTest(notice=index):
                frame_key = "notice-waiting", index
                base = actor.clips.frame(frame_key[0], index/actor.clips.fps)
                detail = actor.clips.detail_frame(frame_key)
                fixed = actor.display_detail(base, frame_key)
                if index < 4:
                    self.assertIs(fixed, detail)
                else:
                    check(base, detail, fixed)

    def test_legacy_waiting_uses_the_matching_arm_anchor_and_keeps_the_authored_face_and_feet(self):
        actor = self.window.animator
        with Image.open(ASSETS/"daily-detail/waiting-frame_001.png") as old:
            standing = old.convert("RGBA").crop((0, 224, 384, 416))
        for index in (0, 15, 27, 46, 71):
            frame_key = "expression-waiting", index
            standard = actor.clips.frame(frame_key[0], index/actor.clips.fps)
            # The original motion.22 atlas used the standing portrait from
            # row 224 down. Exercise its compatibility path explicitly.
            high = actor.clips.detail_frame(frame_key).copy()
            high.paste(standing, (0, 224))
            before = high.tobytes()
            with patch.object(actor.clips, "detail_frame", return_value=high):
                repaired = actor.display_detail(standard, frame_key)
            self.assertTrue(high.tobytes() == before)
            self.assertTrue(high.getchannel("A").tobytes() == repaired.getchannel("A").tobytes())
            for box in ((0, 0, 384, 224), (0, 224, 180, 416), (0, 334, 384, 416)):
                self.assertTrue(high.crop(box).tobytes() == repaired.crop(box).tobytes())
            crop = (237, 282, 273, 319)
            self.assertFalse(high.crop(crop).tobytes() == repaired.crop(crop).tobytes())
            self.assertTrue(actor.daily_detail["waiting", 0].crop(crop).tobytes() == repaired.crop(crop).tobytes())

    def test_a_revised_waiting_pose_must_not_receive_an_unrelated_arm(self):
        actor = self.window.animator
        frame_key = "expression-waiting", 2
        standard = actor.clips.frame(frame_key[0], 2/actor.clips.fps)
        other = actor.clips.detail_frame(frame_key).copy()
        with patch.object(actor.clips, "detail_frame", return_value=other):
            self.assertIs(actor.display_detail(standard, frame_key), other)
        other.putpixel((227, 260), (0, 0, 0, 0))
        with patch.object(actor.clips, "detail_frame", return_value=other):
            self.assertIs(actor.display_detail(standard, frame_key), other)
        wider = actor.clips.detail_frame(frame_key).crop((0, 0, 400, 416))
        with patch.object(actor.clips, "detail_frame", return_value=wider):
            self.assertIs(actor.display_detail(standard, frame_key), wider)

    def test_pose_blend_out_of_an_expression_reuses_its_cleaned_detail(self):
        from lulu_pet.expression_art import expression_detail
        actor = self.window.animator
        actor.use_detail = True
        for name, start in (("failed", 110.), ("thinking", 119.)):
            with self.subTest(clip=name):
                actor.render(("idle", 0), start-.6, "none")
                actor.render((name, 0), start, "expression-"+name)
                when = start+17/30+.001
                expression = actor.render((name, 0), when, "expression-"+name)
                self.assertEqual(actor.dense_token, ("expression-"+name, 9))
                high = actor.clips.detail_frame(actor.dense_token)
                expected = expression_detail(expression, high)
                actor.render(("idle", 0), when, "none")
                actual = actor.mixed.info["daily_detail"]
                anchor = actor.previous_landmark
                self.assertTrue(actual.tobytes() == actor._warp_head(expected, anchor, anchor).tobytes())

    def test_smoothed_edges_keep_the_full_head_path_and_a_worker(self):
        actor = self.window.animator
        actor.use_detail = actor._smooth_edges = True
        actor._warp_head = partial(warp_head, smooth_edges=True)
        pose = AmbientPose(.15, -4.3, 6.4, eyelid=3)
        actor.render(("idle", 0), 100, "none", ambient=pose)
        pool = self.window.pose_worker
        with patch("lulu_pet.animation._gaze_band") as split, patch.object(pool, "submit", wraps=pool.submit) as submit:
            paired = actor.render(("idle", 0), 101, "none", ambient=pose, pose_worker=pool)
            split.assert_not_called()
            self.assertEqual(submit.call_count, 1)
        serial = actor.render(("idle", 0), 101, "none", ambient=pose)
        self.assertEqual(paired.info["daily_detail"].tobytes(), serial.info["daily_detail"].tobytes())

    def check_gaze_failure(self, failure, *, submissions=1):
        actor = self.window.animator
        pool = self.window.pose_worker
        actor.use_detail = True
        pose = AmbientPose(.25, -4.3, 6.4, eyelid=3)
        params = dict(ambient=pose, eyes=(-2.3, 3.0))
        actor.render(("idle", 0), 100, "none", **params)
        serial = actor.render(("idle", 0), 101, "none", **params)
        with failure as failed, self.assertLogs("lulu_pet.animation", level="WARNING") as messages:
            for _ in range(2):
                image = actor.render(("idle", 0), 101, "none", pose_worker=pool, **params)
                self.assertEqual(image.tobytes(), serial.tobytes())
                self.assertEqual(image.info["daily_detail"].tobytes(), serial.info["daily_detail"].tobytes())
                self.assertEqual(actor.alpha.tobytes(), image.getchannel("A").tobytes())
        self.assertEqual(failed.call_count, submissions)
        self.assertEqual(len(messages.records), 1)
        # Release the worker failure's traceback before destroying Tk.
        messages.records.clear()
        self.show(102.)
        self.assertIsNone(self.window.pose_worker)
        self.window.close()

    def test_submit_failure_renders_same_frame_without_retrying_the_thread(self):
        self.check_gaze_failure(patch.object(self.window.pose_worker, "submit",
                                             side_effect=fail_call(RuntimeError, "no thread")))

    def test_detail_job_failure_rebuilds_the_frame_and_joins_the_worker(self):
        worker = self.window.pose_worker.submit(current_thread).result()
        self.check_gaze_failure(patch("lulu_pet.animation._detail_gaze",
                                     side_effect=fail_call(RuntimeError, "worker failed")))
        self.assertFalse(worker.is_alive())

    def test_second_submission_failure_retires_the_worker_after_the_first_band(self):
        pool = self.window.pose_worker
        self.window.animator._smooth_edges = False
        self.window.animator._warp_head = partial(warp_head, smooth_edges=False)
        first = []
        send = pool.submit

        def submit(task, *args):
            if first:
                raise RuntimeError("cannot schedule the other band")
            first.append(send(task, *args))
            return first[0]

        self.check_gaze_failure(patch.object(pool, "submit", side_effect=submit), submissions=2)
        self.assertTrue(first[0].done())

    def test_parallel_high_resolution_gaze_matches_serial_and_stops_with_window(self):
        actor = self.window.animator
        actor.use_detail = True
        pool = self.window.pose_worker
        self.assertIsNotNone(pool)
        worker = pool.submit(current_thread).result()
        self.assertIsNot(worker, current_thread())
        for i in range(16):
            now = 101 + i/30
            pose = AmbientPose(cos(i), 5.3*cos(i/4), -2.7*cos(i/6), eyelid=i % 9)
            spec = dict(ambient=pose, eyes=(2.1*cos(i/5), .43))
            # Repeat at the exact same instant so the pose spring stays put.
            paired = actor.render(("idle", 0), now, "none", pose_worker=pool, **spec)
            serial = actor.render(("idle", 0), now, "none", **spec)
            self.assertEqual(paired.tobytes(), serial.tobytes())
            self.assertEqual(paired.info["daily_detail"].tobytes(), serial.info["daily_detail"].tobytes())
        self.window.close()
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.window.pose_worker)

    def test_parked_eyes_reuse_only_the_exact_look_and_keep_live_breathing(self):
        w = self.window
        actor = w.animator
        pose = AmbientPose(.25, -1.7, 3.2)
        eyes = (-1.7, 3.)
        actor.use_detail = True
        actor.render(("idle", 0), 100., "none", ambient=pose, eyes=eyes)

        def compare(now, current=pose, gaze=eyes, **kwargs):
            opts = dict(ambient=current, eyes=gaze, **kwargs)
            actual = actor.render(("idle", 0), now, "none", pose_worker=w.pose_worker, **opts)
            alpha = actor.alpha.tobytes()
            with patch.object(actor, "_parked_layers", return_value=None):
                expected = actor.render(("idle", 0), now, "none", **opts)
            self.assertTrue(actual.tobytes() == expected.tobytes())
            self.assertTrue(alpha == expected.getchannel("A").tobytes())
            self.assertEqual("daily_detail" in actual.info, "daily_detail" in expected.info)
            if "daily_detail" in expected.info:
                self.assertTrue(actual.info["daily_detail"].tobytes() == expected.info["daily_detail"].tobytes())
            return actual

        compare(101.)
        first = compare(101.1)
        saved = actor._parked_look
        self.assertIsNotNone(saved)
        with patch.object(actor, "_warp_head", wraps=actor._warp_head) as warp:
            second = actor.render(("idle", 0), 101.2, "none", pose_worker=w.pose_worker,
                                  ambient=replace(pose, breath=-.94), eyes=eyes)
            warp.assert_not_called()
        self.assertIs(actor._parked_look, saved)
        self.assertNotEqual(first.tobytes(), second.tobytes())
        compare(101.3, replace(pose, eyelid=6))
        compare(101.4, replace(pose, pouch_sway=1.75))
        compare(101.5, replace(pose, head_x=-1.701))
        compare(101.6, gaze=(-.6, 2.9))
        compare(101.7, head_offset=1.7)
        actor.use_detail = False
        self.assertNotIn("daily_detail", compare(101.8).info)
        self.assertNotIn("daily_detail", compare(101.9).info)
        actor.use_detail = True
        self.assertIn("daily_detail", compare(102.).info)
        self.assertIn("daily_detail", compare(102.1).info)
        actor.discard_cancelled_pose(103.)
        self.assertIsNone(actor._parked_look)

    def test_idle_detail_runs_alongside_the_base_pose_without_changing_either_layer(self):
        for smooth in (False, True):
            with self.subTest(smooth=smooth):
                self.check_idle_layers(smooth)

    def check_idle_layers(self, smooth):
        w = self.window
        actor = w.animator
        actor.use_detail = True
        actor._smooth_edges = smooth
        actor._warp_head = partial(warp_head, smooth_edges=smooth)
        owner = current_thread()
        transformed = []

        def record(image, size, matrix):
            transformed.append((image.width, current_thread() is owner, False))
            return transform_pose(image, size, matrix)

        def record_sprite(image, size, method, data, *, smooth_edges=False):
            if method == Image.Transform.AFFINE:
                transformed.append((image.width, current_thread() is owner, smooth_edges))
            return transform_sprite(image, size, method, data, smooth_edges=smooth_edges)

        for frame in range(6):
            now = 101.+frame/30
            params = dict(ambient=AmbientPose(.35*cos(frame), 0, 0), eyes=(.8, -.1),
                          motion=MotionStyle(squash=.006*cos(frame)))
            expected = actor.render(("idle", 0), now, "none", **params)
            transformed.clear()
            with patch("lulu_pet.animation.transform_pose", new=record), \
                    patch("lulu_pet.animation.transform_sprite", new=record_sprite):
                actual = actor.render(("idle", 0), now, "none", pose_worker=w.pose_worker, **params)
            self.assertCountEqual(transformed, [(192, True, smooth), (384, False, False)])
            self.assertTrue(actual.tobytes() == expected.tobytes())
            self.assertTrue(actual.info["daily_detail"].tobytes() == expected.info["daily_detail"].tobytes())
            self.assertTrue(actor.alpha.tobytes() == expected.getchannel("A").tobytes())

    def test_idle_worker_failure_rebuilds_the_same_detail_and_stops_retrying(self):
        w = self.window
        actor = w.animator
        actor.use_detail = True
        worker = w.pose_worker.submit(current_thread).result()
        owner = current_thread()
        failures = []

        def fail_remote(image, size, matrix):
            if current_thread() is not owner:
                failures.append(image.width)
                raise RuntimeError("test detail failure")
            return transform_pose(image, size, matrix)

        params = dict(ambient=AmbientPose(.35, 0, 0), eyes=(.8, -.1))
        expected = actor.render(("idle", 0), 101., "none", **params)
        with patch("lulu_pet.animation.transform_pose", new=fail_remote), \
                self.assertLogs("lulu_pet.animation", level="WARNING") as messages:
            for _ in range(2):
                actual = actor.render(("idle", 0), 101., "none", pose_worker=w.pose_worker, **params)
                self.assertTrue(actual.tobytes() == expected.tobytes())
                self.assertTrue(actual.info["daily_detail"].tobytes() == expected.info["daily_detail"].tobytes())
        self.assertEqual(failures, [384])
        self.assertEqual(len(messages.records), 1)
        messages.records.clear()
        self.show(102.)
        self.assertIsNone(w.pose_worker)
        self.assertFalse(worker.is_alive())

    def test_enlarging_a_warm_idle_pose_does_not_reuse_low_resolution_art(self):
        animator = self.window.animator
        animator.idle_cache.clear()
        still = AmbientPose(0, 0, 0)
        animator.use_detail = False
        animator.render(("idle", 0), 100, "none", ambient=still)
        small = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertIn("lulu_render", small.info)
        self.assertNotIn("daily_detail", small.info)
        animator.use_detail = True
        large = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertIn("daily_detail", large.info)
        self.assertIs(large, animator.render(("idle", 0), 101, "none", ambient=still))
        animator.idle_cache.clear()
        reference = animator.render(("idle", 0), 101, "none", ambient=still)
        self.assertEqual(large.info["daily_detail"].tobytes(), reference.info["daily_detail"].tobytes())
        self.assertEqual(large.tobytes(), reference.tobytes())

    def test_idle_cache_keeps_breathing_and_does_not_cache_a_transition(self):
        animator = self.window.animator
        animator.render(("idle", 0), 100, "none")
        frames = [animator.render(("idle", 0), 101 + i / 30, "none", calm=True) for i in range(180)]
        self.assertGreater(len({frame.tobytes() for frame in frames}), 6)
        self.assertLessEqual(len(animator.idle_cache), 48)
        self.assertTrue(any(frame.info.get("lulu_render") for frame in frames))
        transitional = animator.render(("gaze", 1), 107.1, "none", calm=True)
        self.assertNotIn("lulu_render", transitional.info)
        self.window.close()
        self.assertFalse(animator.idle_cache)

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        display = Display("main", Rect(0, 0, 2560, 1440), Rect(0, 0, 2560, 1440), 1.5, True)
        self.window = PetWindow(self.root, ASSETS, display_provider=lambda: DesktopRegion((display,)))
        for job in (self.window.state_job, self.window.motion_job, self.window.frame_job):
            self.root.after_cancel(job)
        self.window.companion = replace(begin(self.window.companion, Action.PET, 100),
                                        touching_head=True, strokes=4)

    def tearDown(self):
        self.window.close()

    def show(self, now):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=now):
            self.window._show_current_frame()
        return self.window.display_frame

    def pixels(self, photo):
        return ImageTk.getimage(photo).convert("RGBa").tobytes()

    def test_ear_taps_keep_the_rest_of_the_current_high_resolution_pose(self):
        w = self.window
        w.companion = begin(w.companion, Action.NONE, 100.)
        now = 101.
        for work in (False, True):
            w.state = replace(w.state, mood=PetMood.IDLE, work_mode=work)
            for side in (-1, 1):
                with self.subTest(work=work, side=side):
                    now += .6
                    w.ear_tap = None
                    self.show(now-.1)
                    before = ImageTk.getimage(self.show(now)).convert("RGBa")
                    w.ear_tap = now-.04, side
                    flick = ImageTk.getimage(self.show(now)).convert("RGBa")
                    w.ear_tap = None
                    restored = ImageTk.getimage(self.show(now)).convert("RGBa")
                    self.assertTrue(before.tobytes() == restored.tobytes())
                    self.assertEqual(w.last_actor_pose.size, (192, 208))
                    delta = ImageChops.difference(before, flick)
                    self.assertIsNotNone(delta.getbbox(alpha_only=False))
                    x = 46 if side == -1 else 122
                    scale = w.render_scale
                    delta.paste(0, (round(x*scale)-3, round(36*scale)-3,
                                    round((x+24)*scale)+3, round(58*scale)+3))
                    self.assertIsNone(delta.getbbox(alpha_only=False))

    def test_a_quicker_paw_exit_for_lifting_keeps_the_actual_frame_source(self):
        actor = self.window.animator
        actor.use_detail = True
        for action in (Action.IDLE_CHEEK, Action.IDLE_STRETCH):
            for raw in (True, False):
                with self.subTest(action=action, raw=raw):
                    actor.discard_cancelled_pose(100.)
                    pose = actor.render(("idle", 0), 100.68, action.value, .68)
                    self.assertTrue(actor.raw_dense)
                    token = actor.dense_token
                    self.assertIsNotNone(actor.display_detail(pose, token))
                    if not raw:
                        # A modified pose can keep the original image metadata.
                        pose = pose.copy()
                        pose.putpixel((90, 112), (255, 0, 0, 255))
                        actor.raw_dense = False
                    end = actor.finish_reaction_before("none", 100.69, pose)
                    self.assertGreater(end, 100.9)
                    shown = actor.render(("idle", 0), 100.69, "none")
                    self.assertIs(shown, pose)
                    self.assertEqual(actor.raw_dense, raw)
                    short = actor.finish_reaction_before("lift", 100.702, shown)
                    self.assertLess(short, end)
                    first = actor.render(("poke", 2), 100.702, "lift")
                    self.assertIs(first, pose)
                    self.assertEqual(actor.dense_token, token)
                    self.assertEqual(actor.raw_dense, raw)

    def test_dense_cache_and_motion_frames_do_not_mutate_displayed_photos(self):
        first = self.show(100.7)
        pixels = self.pixels(first)
        next_frame = self.show(100.8)
        self.assertIsNot(first, next_frame)
        self.assertNotEqual(pixels, self.pixels(next_frame))
        self.window.companion = replace(self.window.companion, started_at=100.8)
        self.assertIs(first, self.show(101.5))
        self.window.companion = begin(self.window.companion, Action.TICKLE, 102)
        moving = self.show(102.3)
        before = self.pixels(moving)
        following = self.show(102.4)
        self.assertIsNot(moving, following)
        self.assertNotEqual(before, self.pixels(following))
        self.assertEqual(before, self.pixels(moving), "The next frame mutated the currently displayed photo")
        self.assertEqual(pixels, self.pixels(first), "Mutable painting changed an immutable cached photo")

    def test_pause_resume_preserves_dense_phase_and_cached_image(self):
        first = self.show(100.7)
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._toggle_paused()
        self.assertIs(first, self.show(110))
        self.window.paused_var.set(False)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=110.7):
            self.window._toggle_paused()
        self.assertIs(first, self.window.display_frame)
        self.assertIsNot(first, self.show(110.8))

    def test_resize_discards_old_cache_and_keeps_the_scaled_hit_mask(self):
        first = self.show(100.7)
        old_names = {str(entry[0]) for entry in self.window.photo_cache.values()}
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.7):
            self.window._apply_desktop_options(60, "main", True, False)
        self.root.update_idletasks()
        self.assertEqual(self.window.display_frame.width(), 173)
        self.assertEqual(self.window.animator.alpha.size, (173, 187))
        self.assertTrue(old_names.isdisjoint(str(entry[0]) for entry in self.window.photo_cache.values()))
        self.assertIsNot(first, self.window.display_frame)
        mask = self.window.animator.alpha
        for y in range(0, mask.height, 7):
            for x in range(0, mask.width, 7):
                self.assertEqual(self.window._opaque_at(x, y), mask.getpixel((x, y)) >= 48)
        self.assertFalse(self.window._opaque_at(-1, 0))
        self.assertFalse(self.window._opaque_at(mask.width, mask.height))
        self.window.companion = replace(self.window.companion, started_at=100.8)
        self.assertIs(self.window.display_frame, self.show(101.5))

    def test_dense_photo_cache_is_bounded_by_bytes_and_entries(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100):
            self.window._apply_desktop_options(140, "main", True, False)
        for tick in range(24):
            self.show(100.6 + tick / 30)
        self.window.companion = begin(self.window.companion, Action.RELEASE, 102)
        for tick in range(24):
            self.show(102 + tick / 30)
        self.assertGreater(len(self.window.photo_cache), 0)
        self.assertLessEqual(len(self.window.photo_cache), 32)
        self.assertLessEqual(self.window.photo_cache_bytes, 24 * 1024 * 1024)
        self.assertEqual(self.window.photo_cache_bytes, sum(item[2] for item in self.window.photo_cache.values()))

    def test_long_task_loops_reuse_spaced_frames_without_pinning_them_when_the_clip_changes(self):
        w = self.window
        w.companion = begin(w.companion, Action.NONE, 100)
        w.state = replace(w.state, mood=PetMood.IDLE)
        w.photo_cache.clear()
        w.photo_cache_bytes = 0
        w._reused_idle.clear()
        names = ("thinking", "talking")
        now = 100.
        for name in names:
            clip = "expression-"+name
            count = w.animator.clips.count(clip)
            with patch.object(w, "_task_pose", return_value=(name, 0)):
                self.show(now)
                now += 2.
                hits = []
                fingerprints = {}
                for i in range(2*count):
                    existing = {id(entry[0]) for entry in w.photo_cache.values()}
                    frame = self.show(now+(i+.2)/30)
                    token = w.animator.dense_token
                    self.assertEqual(token[0], clip)
                    if i >= count and id(frame) in existing:
                        hits.append(i-count)
                    digest = hash((self.pixels(frame), w.animator.alpha.tobytes()))
                    self.assertEqual(fingerprints.setdefault(token, digest), digest)
                self.assertEqual(len(fingerprints), count)
                self.assertGreaterEqual(len(hits), 24)
                self.assertLessEqual(max(b-a for a, b in zip(hits, hits[1:])), 4)
                self.assertLessEqual(len(w.photo_cache), 32)
                self.assertLessEqual(w.photo_cache_bytes, 24*1024*1024)
                self.assertTrue(all(k[0][0] == clip for k in w.photo_cache))
                now += 2*count/30.

    def test_missing_detail_never_strands_a_lower_resolution_frame_in_the_photo_cache(self):
        w = self.window
        w.companion = begin(w.companion, Action.NONE, 100)
        with patch.object(w, "_task_pose", return_value=("thinking", 0)):
            self.show(100)
            with patch.object(w.animator.clips, "detail_frame", return_value=None):
                fallback = self.pixels(self.show(101.001))
            token = w.animator.dense_token
            self.assertNotIn(token, {k[0] for k in w.photo_cache})
            normal = self.pixels(self.show(101.002))
            self.assertEqual(w.animator.dense_token, token)
            self.assertFalse(normal == fallback)
            self.assertIn(token, {k[0] for k in w.photo_cache})

    def test_reused_idle_photos_can_still_be_evicted_and_never_outlive_the_cache(self):
        w = self.window
        with (patch("lulu_pet.pet_window.PHOTO_CACHE_LIMIT", 8),
              patch("lulu_pet.pet_window.PHOTO_CACHE_BYTES", 80)):
            w.photo_cache.clear()
            w.photo_cache_bytes = 0
            w._reused_idle.clear()
            for key in range(8):
                w._cache_photo(key, object(), None, 10, None, idle=True)
            w._reused_idle.add(0)
            w._cache_photo(8, object(), None, 10, None, idle=True)
            self.assertIn(0, w.photo_cache)
            self.assertNotIn(1, w.photo_cache)
            self.assertEqual(len(w.photo_cache), 8)
            w._reused_idle.update(w.photo_cache)
            w._cache_photo(9, object(), None, 30, None, idle=True)
            self.assertEqual(list(w.photo_cache), [4, 5, 6, 7, 8, 9])
            self.assertEqual(w.photo_cache_bytes, 80)
            self.assertLessEqual(w._reused_idle, w.photo_cache.keys())
            w._cache_photo(10, object(), None, 80, None, idle=False)
            self.assertEqual(list(w.photo_cache), [10])
            self.assertFalse(w._reused_idle)
            w._cache_photo(11, object(), None, 81, None, idle=True)
            self.assertEqual(list(w.photo_cache), [10])
        w._reused_idle.add(10)
        w._apply_desktop_options(120, "main", True, False)
        self.assertFalse(w._reused_idle)

    def test_one_pose_breathing_keeps_turning_points_and_respects_small_photo_budgets(self):
        w = self.window

        def at(x, y):
            token = ("idle-render", ("idle", 0), 1+x*.0004, 1+y*.0004, True)
            return token, 1.5, 16, (0, 0), 0, None

        turning, brief = at(10, 18), at(1, 3)
        for slots, single_pose in ((12, True), (12, False), (4, True)):
            with (self.subTest(slots=slots, single_pose=single_pose),
                  patch("lulu_pet.pet_window.PHOTO_CACHE_BYTES", slots*10)):
                w.photo_cache.clear()
                w._reused_idle.clear()
                w.photo_cache_bytes = 0
                poses = [turning, brief, at(0, 0), at(-10, -18), at(1, 2), at(-1, -2),
                         at(2, 4), at(-2, -4), at(3, 5), at(-3, -5), at(4, 7), at(-4, -7), at(5, 9)]
                for key in poses[:slots+1]:
                    w._cache_photo(key, object(), None, 10, None, idle=True, single_pose_idle=single_pose)
                self.assertEqual(len(w.photo_cache), slots)
                self.assertEqual(w.photo_cache_bytes, slots*10)
                self.assertIn(poses[slots], w.photo_cache)
                self.assertEqual(turning in w.photo_cache, single_pose and slots == 12)
                self.assertEqual(brief in w.photo_cache, not single_pose or slots == 4)

    def test_one_pose_reuse_keeps_cached_breaths_pixel_identical_across_detail_changes(self):
        animator = self.window.animator
        animator.idle_cache.clear()
        for i in range(360):
            animator.use_detail = 120 <= i < 240
            pose = AmbientPose(-cos(i*2*pi/109.5), 0, 0)
            frame = animator.render(("idle", 0), 100+i/30, "none", ambient=pose, single_pose_idle=True)
            self.assertLessEqual(len(animator.idle_cache), 48)
            if i % 30 == 25:
                token = frame.info["lulu_render"]
                self.assertEqual(token[-1], animator.use_detail)
                self.assertEqual("daily_detail" in frame.info, animator.use_detail)
                self.assertEqual(animator.alpha.tobytes(), frame.getchannel("A").tobytes())
                cached = animator.render(("idle", 0), 100+i/30, "none", ambient=pose, single_pose_idle=True)
                self.assertIs(cached, frame)
                del animator.idle_cache[token]
                fresh = animator.render(("idle", 0), 100+i/30, "none", ambient=pose)
                self.assertEqual(cached.tobytes(), fresh.tobytes())
                if animator.use_detail:
                    self.assertEqual(cached.info["daily_detail"].tobytes(), fresh.info["daily_detail"].tobytes())

    def test_leaning_dense_frames_still_use_the_motion_renderer(self):
        animator = self.window.animator
        animator.render(("petting", 0), 100.7, "pet", 0.7, motion=MotionStyle(lean=0.8))
        self.assertFalse(animator.raw_dense, "Stationary cache suppressed the remaining movement lean")

    def test_close_releases_both_image_caches_and_remains_idempotent(self):
        self.show(100.7)
        self.assertTrue(self.window.photo_cache)
        self.window.close()
        self.assertFalse(self.window.photo_cache)
        self.assertEqual(self.window.photo_cache_bytes, 0)
        self.assertIsNone(self.window.render_photo)
        self.assertIsNone(self.window.render_photo_back)
        self.assertIsNone(self.window.display_frame)
        self.window.close()
