from dataclasses import replace
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import ImageTk

from lulu_pet.companion import Action
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.pet_window import PetWindow


ASSETS = Path(__file__).resolve().parents[1] / 'assets/lulu'
AUTOMATIC_REACTIONS = {Action.HAPPY_WIGGLE, Action.SHY_GLANCE, Action.WORK_BREATHE}


class WorkTouchPreviewTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tk()
        root.withdraw()
        root.attributes('-alpha', 0)
        display = Display('preview', Rect(0, 0, 1500, 950), Rect(0, 0, 1500, 950), 1, True)
        with patch('time.monotonic', return_value=100.0):
            self.pet = PetWindow(root, ASSETS, display_provider=lambda: DesktopRegion((display,)))
        self.addCleanup(self.pet.close)
        root.deiconify()
        root.update_idletasks()
        for job in (self.pet.frame_job, self.pet.motion_job, self.pet.state_job):
            root.after_cancel(job)
        self.pet.state = replace(self.pet.state, work_mode=True)
        self.pet.work_var.set(True)
        self.pet.life.model.configure(ReminderOptions(water_enabled=False, toilet_enabled=False), 100.0)

    def event(self, x=96, y=75):
        return SimpleNamespace(x_root=self.pet.label.winfo_rootx() + x,
                               y_root=self.pet.label.winfo_rooty() + y)

    def test_normal_head_press_paints_only_after_touch_state_is_ready(self):
        self.pet.state = replace(self.pet.state, work_mode=False)
        actions = []
        paint = self.pet._show_current_frame
        def observe():
            actions.append(self.pet.companion.action)
            paint()
        with patch.object(self.pet, "_show_current_frame", new=observe):
            self.act(101, self.pet._on_press, self.event())
        self.assertEqual(actions, [Action.PET])

    def act(self, at, handler, event):
        with patch('time.monotonic', return_value=at):
            handler(event)

    def paint(self, at):
        with patch('time.monotonic', return_value=at):
            self.pet._advance_state()
            self.pet.root.after_cancel(self.pet.state_job)
            self.pet._show_current_frame()

    def pixels(self):
        return ImageTk.getimage(self.pet.display_frame).convert('RGBa').tobytes()

    def slow_touch(self):
        self.act(101.0, self.pet._on_press, self.event())
        self.act(101.24, self.pet._on_drag, self.event(105))
        self.act(101.52, self.pet._on_drag, self.event(86))
        self.assertEqual(self.pet.companion.strokes, 2)
        for step in range(16, 29):
            self.paint(101.0 + step / 30)
        return 101.0 + 29 / 30, self.event(86)

    def test_work_slow_release_holds_the_displayed_pose_then_moves(self):
        release_at, pointer = self.slow_touch()
        before = self.pixels()
        self.assertGreater(abs(self.pet.touch_feel.offset), 0.1)
        self.act(release_at, self.pet._on_release, pointer)
        self.assertTrue(before == self.pixels(), 'Release must retain the actual on-screen pose, including head offset')
        frames = []
        tokens = []
        actions = set()
        for tick in range(1, 70):
            self.paint(release_at + tick / 30)
            if tick <= 2:
                frames.append(self.pixels())
            tokens.append(self.pet.animator.dense_token)
            actions.add(self.pet.companion.action)
        self.assertTrue(any(frame != before for frame in frames), 'Do not freeze before starting the response')
        self.assertEqual({token[0] for token in tokens if token}, {'touch-relax-enter'})
        self.assertFalse(actions & AUTOMATIC_REACTIONS)
        self.assertEqual(self.pet.companion.action, Action.NONE)

    def test_long_hold_uses_the_relaxed_anchor_and_no_second_reaction(self):
        pointer = self.event()
        self.act(101.0, self.pet._on_press, pointer)
        for tick in range(1, 61):
            self.paint(101.0 + tick / 30)
        self.assertEqual(self.pet.animator.dense_token[0], 'touch-relax-enter')
        self.pet.work_buddy = replace(self.pet.work_buddy, next_action_at=102.0)
        self.act(103.0, self.pet._on_release, pointer)
        self.paint(103.0 + 1 / 30)
        self.assertEqual(self.pet.animator.dense_token[0], 'touch-relax-enter')
        seen = set()
        for tick in range(2, 121):
            self.paint(103.0 + tick / 30)
            seen.add(self.pet.companion.action)
        self.assertFalse(seen & AUTOMATIC_REACTIONS)
        self.assertEqual(self.pet.companion.action, Action.NONE)

    def test_retouch_and_drag_cancel_the_old_touch_pose(self):
        pointer = self.event()
        self.act(101.0, self.pet._on_press, pointer)
        for tick in range(1, 61):
            self.paint(101.0 + tick / 30)
        self.act(103.0, self.pet._on_release, pointer)
        self.paint(103.62)
        self.assertEqual(self.pet.animator.dense_token[0], 'touch-relax-enter')
        self.act(103.63, self.pet._on_press, self.event())
        self.assertEqual(self.pet.companion.action, Action.PET)
        moved = self.event(137, 84)
        self.act(103.68, self.pet._on_drag, moved)
        self.assertTrue(self.pet.drag_active)
        self.assertEqual(self.pet.animator.last_action, 'lift')
        self.paint(103.87)
        self.assertTrue(self.pet.animator.dense_token[0].startswith('lift'))
        self.act(103.9, self.pet._on_release, moved)
        for tick in range(1, 80):
            self.paint(103.9 + tick / 30)
            self.assertNotIn(self.pet.companion.action, AUTOMATIC_REACTIONS)
            token = self.pet.animator.dense_token
            self.assertFalse(token and token[0].startswith('touch-'))

    def test_retouch_reuses_the_face_without_queueing_an_exit(self):
        pointer = self.event()
        self.act(101.0, self.pet._on_press, pointer)
        for tick in range(1, 61):
            self.paint(101.0 + tick / 30)
        self.act(103.0, self.pet._on_release, pointer)
        self.paint(103.35)
        self.assertEqual(self.pet.animator.dense_token[0], 'touch-relax-enter')
        prior_pose = self.pet.live_touch.pose
        self.act(103.36, self.pet._on_press, self.event())
        self.assertFalse(self.pet.animator.exit_segments)
        self.assertEqual(self.pet.live_touch.pose, prior_pose)
        self.act(103.48, self.pet._on_drag, self.event(104))
        self.act(103.60, self.pet._on_drag, self.event(87))
        self.assertEqual(self.pet.companion.started_at, 103.36)
        self.act(103.62, self.pet._on_release, self.event(87))
        self.assertEqual(self.pet.companion.action, Action.WORK_CUDDLE)
        for tick in range(1, 46):
            self.paint(103.62 + tick / 30)
            self.assertIn(self.pet.companion.action, {Action.WORK_CUDDLE, Action.NONE})


if __name__ == '__main__':
    unittest.main()
