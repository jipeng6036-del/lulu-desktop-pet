import unittest
from dataclasses import replace
from unittest.mock import patch
from lulu_pet.companion import Action, BrushSession, begin, sleep
from lulu_pet.pet_state import PetMood
import test_work_touch_preview as fixture


class ToolSelectionTests(unittest.TestCase):
    setUp=fixture.WorkTouchPreviewTests.setUp
    event=fixture.WorkTouchPreviewTests.event
    paint=fixture.WorkTouchPreviewTests.paint
    act=fixture.WorkTouchPreviewTests.act

    def select(self,now):
        self.pet.brush_var.set(True)
        with patch('time.monotonic',return_value=now):
            self.pet._toggle_brush()

    def test_selecting_a_brush_waits_for_contact_in_both_modes(self):
        for work in (False,True):
            self.pet.state=replace(self.pet.state,work_mode=work)
            self.select(101)
            self.assertIsNotNone(self.pet.brush)
            for j in range(1,23):
                self.paint(101+j/30)
                self.assertEqual(self.pet.companion.action,Action.NONE)
                self.assertNotEqual(self.pet.state.mood,PetMood.HAPPY)
                self.assertNotIn(self.pet.animator.last_action,('brush','expression-happy'))
            self.act(102,self.pet._on_press,self.event(124,141))
            self.assertEqual(self.pet.companion.action,Action.BRUSH)
            self.act(102.01,self.pet._on_release,self.event(124,141))
            self.pet._stop_brush(102.02)

    def start_waking_with_brush(self):
        self.pet.companion = sleep(self.pet.companion, 100., 20)
        for stamp in (100., 100.5, 101.2, 102., 103., 104.):
            self.paint(stamp)
        self.select(104.2)
        self.paint(104.36)
        self.assertEqual(self.pet.companion.action, Action.WAKE)
        self.assertTrue(self.pet._opaque_at(126, 154))

    def test_first_stroke_while_waking_keeps_contact_and_does_not_drag_the_pet(self):
        self.start_waking_with_brush()
        w = self.pet
        started = w.companion.started_at
        before = w.root.geometry()
        self.act(104.37, w._on_press, self.event(126, 154))
        for stamp, x in ((104.42, 137), (104.48, 122), (104.53, 135)):
            self.act(stamp, w._on_drag, self.event(x, 154))
        w.root.update_idletasks()
        self.assertFalse(w.drag_active)
        self.assertIsNotNone(w.brush)
        self.assertEqual(w.brush.strokes, 3)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.companion.started_at, started)
        self.assertEqual(w.root.geometry(), before)
        for step in range(1, 52):
            self.paint(104.54+step/30)
        self.assertEqual(w.companion.action, Action.BRUSH)
        self.assertEqual(w.brush.strokes, 3)
        self.assertIsNotNone(w.brush.contact)
        self.act(106.3, w._on_release, self.event(135, 154))
        self.assertEqual(w.companion.action, Action.BRUSH_EXIT)
        self.assertIsNone(w.drag_start)

    def test_release_while_waking_does_not_replay_an_unseen_brush_or_stop_the_wake(self):
        self.start_waking_with_brush()
        w = self.pet
        self.act(104.37, w._on_press, self.event(126, 154))
        self.act(104.41, w._on_drag, self.event(137, 154))
        self.act(104.44, w._on_release, self.event(137, 154))
        self.assertTrue(w.brush_var.get())
        self.assertIsNone(w.brush.contact)
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertIsNone(w.drag_offset)
        for step in range(1, 61):
            self.paint(104.44+step/30)
            self.assertNotIn(w.companion.action, (Action.BRUSH, Action.BRUSH_EXIT))
        self.act(106.5, w._on_press, self.event(124, 141))
        self.assertEqual(w.companion.action, Action.BRUSH)
        self.act(106.55, w._on_release, self.event(124, 141))

    def finish_wake_before_brush_paint(self, *, cancel):
        self.start_waking_with_brush()
        w = self.pet
        self.act(104.37, w._on_press, self.event(126, 154))
        self.act(104.42, w._on_drag, self.event(137, 154))
        deadline = w.companion.started_at + w.companion.wake_duration
        self.paint(deadline-.01)
        self.assertEqual(w.animator.last_action, "wake")
        # State and presentation are separate timers. Release the grip in
        # the gap after selecting the next action but before it is painted.
        with patch("time.monotonic", new=lambda: deadline+.01):
            w._tick_state()
        self.assertEqual(w.companion.action, Action.BRUSH)
        self.assertEqual(w.animator.last_action, "wake")
        with patch("time.monotonic", new=lambda: deadline+.02):
            if cancel:
                self.assertTrue(w._cancel_pointer_press())
            else:
                w._on_release(self.event(137, 154))
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertIsNone(w.drag_start)
        self.assertTrue(w.brush_var.get())
        for tick in range(8):
            self.paint(deadline+.03+tick/30)
            token = w.animator.dense_token
            self.assertFalse(token and token[0] == "brush-exit")

    def test_lifted_mouse_before_first_brush_paint_never_shows_the_deep_stroke(self):
        self.finish_wake_before_brush_paint(cancel=False)

    def test_capture_lost_before_first_brush_paint_never_shows_the_deep_stroke(self):
        self.finish_wake_before_brush_paint(cancel=True)

    def test_a_deliberate_lift_can_still_take_over_a_waking_brush_stroke(self):
        self.start_waking_with_brush()
        w = self.pet
        self.act(104.37, w._on_press, self.event(126, 154))
        self.act(104.42, w._on_drag, self.event(137, 154))
        self.assertIsNotNone(w.brush)
        self.assertFalse(w.drag_active)
        farther = self.event(172, 129)
        self.act(104.48, w._on_drag, farther)
        w.root.update_idletasks()
        self.assertIsNone(w.brush)
        self.assertTrue(w.drag_active)
        self.assertFalse(w.brush_var.get())
        self.act(104.56, w._on_release, farther)
        self.assertIsNone(w.drag_start)
        self.assertNotIn(w.companion.action, (Action.BRUSH, Action.BRUSH_EXIT))

    def test_rapid_ear_taps_do_not_start_a_face_or_brush_action(self):
        for selected in (False, True):
            if selected:
                self.select(101)
            for side, (x, y) in ((-1, (59, 48)), (1, (134, 48))):
                for index in range(4):
                    now = 101.1 + index * .15
                    event = self.event(x, y)
                    handler = self.pet._on_press if index == 0 else self.pet._on_double_click
                    self.act(now, handler, event)
                    self.assertEqual(self.pet.ear_press, side)
                    self.act(now + .045, self.pet._on_release, event)
                    self.assertEqual(self.pet.ear_tap, (now + .045, side))
                    self.assertEqual(self.pet.companion.action, Action.NONE)
                    self.assertEqual(self.pet.companion.head_clicks, ())
                    self.assertIs(self.pet.brush_var.get(), selected)
            if selected:
                self.act(102, self.pet._on_press, self.event(124, 141))
                self.act(102.1, self.pet._on_drag, self.event(137, 141))
                self.assertEqual(self.pet.companion.action, Action.BRUSH)
                self.assertEqual(self.pet.brush.strokes, 1)

    def test_ear_press_still_lifts_after_crossing_the_head_drag_threshold(self):
        self.select(101)
        self.act(101.1, self.pet._on_press, self.event(59, 48))
        self.act(101.15, self.pet._on_drag, self.event(67, 48))
        self.assertFalse(self.pet.drag_active)
        event = self.event(83, 48)
        self.act(101.2, self.pet._on_drag, event)
        self.assertTrue(self.pet.drag_active)
        self.act(101.25, self.pet._on_release, event)
        self.assertIsNone(self.pet.ear_tap)
        self.assertFalse(self.pet.brush_var.get())

    def test_release_during_a_pending_stroke_does_not_replay_an_unseen_gesture(self):
        self.select(102)
        self.pet.companion=begin(self.pet.companion,Action.TICKLE,102)
        self.paint(102.45)
        self.act(102.46,self.pet._on_press,self.event(124,141))
        self.assertIsNotNone(self.pet.animator.gesture_exit)
        self.assertEqual(self.pet.animator.dense_token[0],'act-tickle')
        self.act(102.47,self.pet._on_drag,self.event(136,141))
        self.act(102.49,self.pet._on_release,self.event(136,141))
        self.assertEqual(self.pet.companion.action,Action.NONE)
        for tick in range(30):
            self.paint(102.50+tick/30)
            token=self.pet.animator.dense_token
            self.assertFalse(token and token[0]=='brush-exit')

    def test_stroke_samples_are_kept_without_painting_each_mouse_message(self):
        self.select(101)
        self.act(101.1,self.pet._on_press,self.event(124,141))
        with patch.object(self.pet,"_show_current_frame") as paint:
            for j,x in enumerate((131,137,129,118,128,138)):
                self.act(101.11+j/1000,self.pet._on_drag,self.event(x,141))
            self.assertGreaterEqual(self.pet.brush.strokes,3)
            paint.assert_not_called()
            with patch.object(self.pet,"_schedule_frame"):
                self.pet._advance_frame()
            paint.assert_called_once()

    def test_drag_from_brushing_presents_lift_from_frame_zero(self):
        self.select(101)
        self.act(101.0,self.pet._on_press,self.event(124,141))
        self.act(101.2,self.pet._on_drag,self.event(137,141))
        self.paint(101.8)
        self.act(101.81,self.pet._on_drag,self.event(181,115))
        self.assertTrue(self.pet.drag_active)
        timer=self.pet.animator.gesture_exit
        self.assertIsNotNone(timer)
        self.assertLessEqual(timer.duration, .2)
        self.paint(timer.end+.001)
        self.paint(timer.end+.04)
        self.assertEqual(self.pet.animator.dense_token,("lift-enter",0))
        self.paint(timer.end+.08)
        self.assertEqual(self.pet.animator.dense_token,("lift-enter",1))

    def test_brush_reversal_is_continuous_and_work_mode_gently_releases(self):
        for calm,amplitude in ((True,.29),(False,.72)):
            brush=BrushSession()
            brush.press(124,141)
            brush.head_offset(1.0,calm=calm)
            brush.move(140,141)
            before=brush.head_offset(1.20,calm=calm)
            brush.move(115,141)
            same=brush.head_offset(1.20,calm=calm)
            self.assertEqual(before,same)
            self.assertGreater(before,0)
            self.assertLessEqual(before,amplitude)
            after=brush.head_offset(1.20+1/30,calm=calm)
            self.assertLess(abs(after-before),amplitude)
            brush.release()
            released=brush.head_offset(1.20+1/30,calm=calm,settling=True)
            self.assertEqual(released,after)
            self.assertLess(abs(brush.head_offset(1.40,calm=calm,settling=True)),abs(after))
