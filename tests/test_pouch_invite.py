"""An invitation uses the unfilled pouch, never a second meal or reward."""

from dataclasses import replace
from pathlib import Path
import random
import unittest
from unittest.mock import patch

from PIL import ImageTk

from lulu_pet.action_director import ActionDirector
from lulu_pet.behavior_options import BehaviorOptions
from lulu_pet.companion import Action, FEED_COOLDOWN, FEED_SECONDS, begin
from lulu_pet.interaction import HitZone, hit_zone
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood
from lulu_pet.pouch_invite import INTRO, RAISE, DURATION, pouch_frame
from lulu_pet.session_presence import SessionPresence
import test_work_touch_preview as preview


class PouchCueTests(unittest.TestCase):
    def test_invitation_follows_the_pufferfish_belly_and_fin_but_excludes_shorts(self):
        for scale in (1, 1.25, 1.965):
            def target(x, y, pose=None):
                return hit_zone(round(x*scale), round(y*scale), round(192*scale), round(208*scale),
                                pose, pouch_invite=True)
            for pose in (None, ("feed-open", 0), ("feed-open", 12), ("feed-open", 28)):
                with self.subTest(scale=scale, pose=pose):
                    self.assertEqual(target(60, 146, pose), HitZone.POUCH)
                    self.assertEqual(target(91, 153, pose), HitZone.BODY)
            for x, y in ((60, 160), (75, 160), (83, 146), (53, 151)):
                self.assertEqual(target(x, y), HitZone.POUCH)
            self.assertEqual(target(80, 160), HitZone.BODY)
            self.assertEqual(target(76, 152, ("feed-open", 28)), HitZone.POUCH)
            self.assertEqual(target(57, 166, ("feed-open", 28)), HitZone.POUCH)
            self.assertEqual(target(80, 160, ("feed-open", 28)), HitZone.BODY)

    def test_peek_never_reveals_food_and_returns_to_the_exact_start_pose(self):
        for attention in (0, .5, 1):
            self.assertIsNone(pouch_frame(INTRO-.001, attention))
            frames = [pouch_frame(INTRO+i/30, attention) for i in range(round(30*(DURATION-INTRO))+2)]
            self.assertEqual((frames[0], frames[-1]), (0, 0))
            self.assertGreaterEqual(max(frames), 26)
            self.assertLessEqual(max(frames), 28)
            self.assertTrue(all(abs(a-b) <= 1 for a, b in zip(frames, frames[1:])))
        self.assertGreater(pouch_frame(INTRO+RAISE+1, 1), pouch_frame(INTRO+RAISE+1, 0))

    def test_story_weights_respect_opt_out_reduced_motion_and_cooldown(self):
        director = ActionDirector(Path(__file__).resolve().parents[1]/"assets/lulu", rng=random.Random(11))
        def choices(now=100, enabled=True, favorite="pet"):
            return {director.choose("story", now, favorite, allow_pouch=enabled) for _ in range(150)}
        self.assertNotIn(Action.POUCH_INVITE, choices(enabled=False))
        self.assertNotIn(Action.POUCH_INVITE, choices(favorite="work"))
        self.assertIn(Action.POUCH_INVITE, choices())
        director.remember(Action.POUCH_INVITE, 100)
        director.recent.clear()
        self.assertNotIn(Action.POUCH_INVITE, choices(325))
        self.assertIn(Action.POUCH_INVITE, choices(342))
        director.options = BehaviorOptions(reduced_motion=True)
        self.assertNotIn(Action.POUCH_INVITE, choices(345))


class PouchWindowTests(unittest.TestCase):
    event = preview.WorkTouchPreviewTests.event

    def setUp(self):
        preview.WorkTouchPreviewTests.setUp(self)
        w = self.pet
        w.state = replace(w.state, work_mode=False, mood=PetMood.IDLE)
        w.work_var.set(False)
        w.life.presence = SessionPresence(lambda: True)
        w.bond = replace(w.bond, pets=2)
        w._apply_desktop_options(125, "preview", True, False)
        w.root.update()
        w.next_display_check = 1000
        self.now = 105.
        self.enterContext(patch.object(w, "_now", new=lambda: self.now))
        w.companion = begin(w.companion, Action.NONE, self.now)
        w.ambient_motion.far_since = 90
        w.pointer_present = True
        self.hit = self.event(round(60*w.render_scale), round(146*w.render_scale))

    def schedule(self):
        w = self.pet
        w.companion = replace(w.companion, next_habit_at=self.now, next_story_at=self.now)
        with patch.object(w.director.rng, "choices", side_effect=lambda items, **kw: [
            Action.POUCH_INVITE if Action.POUCH_INVITE in items else items[0]]):
            w._tick_state()

    def show(self, age, *, hover=False):
        w = self.pet
        self.now = 105+age
        point = Point(self.hit.x_root, self.hit.y_root) if hover else Point(-800, -400)
        with patch("lulu_pet.pet_window.desktop_pointer", new=lambda _: point):
            w._tick_motion()
            w._tick_state()
            w._show_current_frame()
            w.root.update_idletasks()

    def open_bag(self):
        self.schedule()
        self.assertEqual(self.pet.companion.action, Action.POUCH_INVITE)
        self.show(.53)
        self.assertGreater(self.pet.last_render_request[12].head_y, 3.)
        self.show(3)
        self.assertEqual(self.pet.animator.dense_token[0], "feed-open")
        self.assertIn(self.pet.animator.dense_token[1], range(22, 29))

    def test_when_ignored_the_invitation_never_feeds_adds_bond_or_resets_idle(self):
        w = self.pet
        before = (w.bond, w.state.last_interaction_at, w.companion.feed_available_at)
        self.open_bag()
        self.show(4.2)
        self.show(DURATION-.05)
        self.show(DURATION+.1)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertEqual(before, (w.bond, w.state.last_interaction_at, w.companion.feed_available_at))
        self.assertIsNone(w.speech.text)
        self.assertIsNone(w.fetch_game)

    def test_click_continues_the_displayed_frame_and_never_shortens_cooldown(self):
        w = self.pet
        self.open_bag()
        for i in range(1, 11):
            self.show(3+i/30, hover=True)
        frame = w.animator.dense_token
        self.assertGreaterEqual(frame[1], 27)
        before = ImageTk.getimage(w.display_frame).tobytes()
        w._on_press(self.hit)
        self.now += .3
        w._show_current_frame()
        self.assertEqual(ImageTk.getimage(w.display_frame).tobytes(), before)
        w._on_release(self.hit)
        self.assertEqual(w.companion.action, Action.FEED)
        self.assertEqual(w.animator.dense_token, frame)
        self.assertEqual(ImageTk.getimage(w.display_frame).tobytes(), before)
        self.assertGreaterEqual(w.companion.feed_available_at, self.now+FEED_SECONDS+FEED_COOLDOWN)
        self.show(4.6)
        self.assertEqual(w.animator.dense_token[0], "feed-eat")

    def test_escape_during_a_press_or_a_drag_cannot_turn_the_invitation_into_a_meal(self):
        w = self.pet
        self.open_bag()
        w._on_press(self.hit)
        self.now += .08
        w._on_escape(None)
        w._on_release(self.hit)
        self.assertFalse(w.closed)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(w.companion.feed_available_at, 0)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertIsNotNone(w.animator.gesture_exit)
        self.show(5.)
        self.show(5.1)
        self.assertIsNone(w.animator.gesture_exit)

    def test_dragging_the_pouch_takes_over_the_invitation(self):
        w = self.pet
        self.open_bag()
        w._on_press(self.hit)
        self.now += .06
        move = self.event(170, 192)
        w._on_drag(move)
        self.assertTrue(w.drag_active)
        self.now += .35
        w._on_release(move)
        self.assertIsNone(w.drag_offset)
        self.assertEqual(w.companion.feed_available_at, 0)
        self.assertNotEqual(w.companion.action, Action.POUCH_INVITE)

    def test_feed_cooldown_excludes_invitation_from_scheduling(self):
        self.pet.companion = replace(self.pet.companion, feed_available_at=150)
        self.schedule()
        self.assertNotEqual(self.pet.companion.action, Action.POUCH_INVITE)

    def test_nearby_shorts_neither_raise_the_paw_nor_spend_a_meal(self):
        w = self.pet
        self.open_bag()
        point = self.event(round(91*w.render_scale), round(153*w.render_scale))
        w._follow_desktop_pointer(self.now, .25, Point(point.x_root, point.y_root),
                                  Point(w.label.winfo_rootx(), w.label.winfo_rooty()),
                                  w.root.winfo_width(), w.root.winfo_height())
        self.assertEqual(w.pouch_attention, 0.)
        w._on_press(point)
        self.assertEqual(w.press_zone, HitZone.BODY)
        self.now += .08
        w._on_release(point)
        self.assertEqual(w.companion.feed_available_at, 0.)
        self.assertNotEqual(w.companion.action, Action.FEED)
        self.assertEqual(hit_zone(91, 153, 192, 208), HitZone.POUCH)

    def test_feeding_from_open_menu_preserves_the_paw_until_selected(self):
        w = self.pet
        self.open_bag()
        frame = w.animator.dense_token
        before = ImageTk.getimage(w.display_frame).tobytes()
        w._menu_shortcut(None)
        w.root.update_idletasks()
        self.assertTrue(w.menu.winfo_ismapped())
        self.show(8.5)
        self.assertEqual(w.companion.action, Action.POUCH_INVITE)
        self.assertEqual(ImageTk.getimage(w.display_frame).tobytes(), before)
        if w.menu.panels:
            w.menu._expand(w.menu.panels[0], True)
            w.menu._activate(w.menu.panels[-1], w.feed_menu_index, True)
        else:
            w.menu.unpost()
            w.interaction_menu.invoke(w.feed_menu_index)
        self.assertEqual(w.companion.action, Action.FEED)
        self.assertEqual(w.animator.dense_token, frame)
        self.assertIsNone(w.animator.gesture_exit)
        self.assertEqual(ImageTk.getimage(w.display_frame).tobytes(), before)

    def test_closing_the_menu_returns_the_paw_without_feeding(self):
        w = self.pet
        self.open_bag()
        w._menu_shortcut(None)
        self.show(3.25)
        self.assertEqual(w.companion.action, Action.POUCH_INVITE)
        if w.menu.panels:
            w.menu.dismiss()
        else:
            w.menu.unpost()
        self.show(3.35)
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertIsNotNone(w.animator.gesture_exit)
        self.show(4.2)
        self.assertEqual(w.companion.feed_available_at, 0.)

    def test_early_reply_releases_the_glance_before_opening(self):
        w = self.pet
        self.schedule()
        self.show(.5)
        before = ImageTk.getimage(w.display_frame).tobytes()
        w._on_press(self.hit)
        self.now += .08
        w._on_release(self.hit)
        self.assertEqual(w.companion.action, Action.FEED)
        self.assertEqual(w.display_frame.width(), w.root.winfo_width())
        self.assertTrue(ImageTk.getimage(w.display_frame).tobytes() == before)
        self.assertIsNone(w.animator.dense_token)
        head = w.last_render_request[12].head_y
        self.show(.7)
        self.assertTrue(0 < w.last_render_request[12].head_y < head)
        self.show(.93)
        self.assertEqual(w.animator.dense_token[0], "feed-open")
        self.assertIn(w.animator.dense_token[1], range(5))
        self.assertGreaterEqual(w.companion.feed_available_at, w.companion.started_at+FEED_SECONDS+FEED_COOLDOWN)
