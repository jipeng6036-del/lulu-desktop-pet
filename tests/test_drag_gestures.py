import tkinter as tk
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lulu_pet.companion import Action
from lulu_pet.movement import Point
from lulu_pet.preferences import load_preferences
from lulu_pet.pet_window import PetWindow


class DragGestureTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, Path(__file__).resolve().parents[1] / "assets" / "lulu")
        self.root.deiconify()
        self.root.update()

    def tearDown(self):
        self.window.close()

    def event_at(self, x, y):
        label = self.window.label
        return SimpleNamespace(x_root=label.winfo_rootx() + round(x * label.winfo_width() / 192),
                               y_root=label.winfo_rooty() + round(y * label.winfo_height() / 208))

    def test_large_pull_from_head_moves_the_pet(self):
        press = self.event_at(96, 65)
        old = (self.root.winfo_x(), self.root.winfo_y())
        self.window._on_press(press)
        moved = SimpleNamespace(x_root=press.x_root + 45, y_root=press.y_root + 22)
        self.window._on_drag(moved)
        self.root.update_idletasks()
        self.assertTrue(self.window.drag_active)
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), (old[0] + 45, old[1] + 22))
        self.window._on_release(moved)

    def test_first_lift_moves_before_paint_and_keeps_one_frame_timer(self):
        press = self.event_at(96, 75)
        self.window._on_press(press)
        old_x = self.root.winfo_x()
        previous_job = self.window.frame_job
        positions = []
        paint = self.window._show_current_frame
        def observe():
            positions.append(self.root.winfo_x())
            paint()
        moved = SimpleNamespace(x_root=press.x_root + 44, y_root=press.y_root)
        with patch.object(self.window, "_show_current_frame", side_effect=observe):
            self.window._on_drag(moved)
        jobs = self.root.tk.call("after", "info")
        self.assertEqual(positions, [old_x + 44])
        self.assertNotIn(previous_job, jobs)
        self.assertIn(self.window.frame_job, jobs)
        self.assertIn(self.window.state_job, jobs)
        self.window._on_release(moved)

    def test_pulling_the_pouch_moves_without_spending_a_meal(self):
        press = self.event_at(60, 145)
        old = (self.root.winfo_x(), self.root.winfo_y())
        self.window._on_press(press)
        self.assertNotEqual(self.window.companion.action, Action.FEED)
        moved = SimpleNamespace(x_root=press.x_root + 40, y_root=press.y_root + 20)
        self.window._on_drag(moved)
        self.root.update_idletasks()
        self.window._on_release(moved)
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), (old[0] + 40, old[1] + 20))
        self.assertEqual(self.window.companion.feed_available_at, 0.0)

    def test_pouch_click_only_feeds_on_release(self):
        press = self.event_at(60, 145)
        self.window._on_press(press)
        self.assertNotEqual(self.window.companion.action, Action.FEED)
        self.window._on_release(press)
        self.assertEqual(self.window.companion.action, Action.FEED)

    def test_active_drag_captures_pointer_and_release_relinquishes_it(self):
        self.root.deiconify()
        self.root.update()
        press = self.event_at(112, 160)
        self.window._on_press(press)
        moved = SimpleNamespace(x_root=press.x_root + 30, y_root=press.y_root + 20)
        self.window._on_drag(moved)
        self.assertIs(self.window.label.grab_current(), self.window.label)
        self.window._on_release(moved)
        self.assertIsNone(self.window.label.grab_current())

    def test_fast_release_uses_the_final_pointer_position(self):
        press = self.event_at(96, 65)
        old = (self.root.winfo_x(), self.root.winfo_y())
        self.window._on_press(press)
        self.window._on_drag(SimpleNamespace(x_root=press.x_root + 30, y_root=press.y_root + 20))
        self.window._on_release(SimpleNamespace(x_root=press.x_root + 48, y_root=press.y_root + 34))
        self.assertEqual(self.window.home_position, Point(old[0] + 48, old[1] + 34))

    def test_release_handles_a_drag_without_an_intermediate_motion_event(self):
        for x, y in ((96, 65), (60, 145)):
            press = self.event_at(x, y)
            old = (self.root.winfo_x(), self.root.winfo_y())
            self.window._on_press(press)
            self.window._on_release(SimpleNamespace(x_root=press.x_root - 32, y_root=press.y_root - 20))
            self.assertEqual(self.window.home_position, Point(old[0] - 32, old[1] - 20))
            self.assertEqual(self.window.companion.feed_available_at, 0.0)

    def test_dragging_does_not_count_as_repeated_head_pokes(self):
        for timestamp in (100.0, 100.3, 100.6):
            press = self.event_at(96, 65)
            moved = SimpleNamespace(x_root=press.x_root + 25, y_root=press.y_root + 15)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp):
                self.window._on_press(press)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp + 0.05):
                self.window._on_drag(moved)
            with patch("lulu_pet.pet_window.time.monotonic", return_value=timestamp + 0.1):
                self.window._on_release(moved)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.9):
            self.window._on_press(self.event_at(96, 65))
        self.assertEqual(self.window.companion.action, Action.PET)

    def test_carrying_pauses_and_resumes_the_meal(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._feed_from_menu()
        press = self.event_at(112, 160)
        moved = SimpleNamespace(x_root=press.x_root + 30, y_root=press.y_root + 20)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=101.0):
            self.window._on_press(press)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=102.0):
            self.window._on_drag(moved)
        self.assertIs(self.window.source_frame, self.window.frames["poke"][2])
        with patch("lulu_pet.pet_window.time.monotonic", return_value=107.0):
            self.window._on_release(moved)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.assertEqual(self.window.companion.started_at, 105.0)

    def test_position_and_modes_are_restored_on_the_next_window(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            self.window.settings_path = path
            press = self.event_at(96, 65)
            moved = SimpleNamespace(x_root=press.x_root - 50, y_root=press.y_root - 30)
            self.window._on_press(press)
            self.window._on_drag(moved)
            self.window._on_release(moved)
            position = self.window.home_position
            self.window.quiet_var.set(True)
            self.window._toggle_quiet()
            self.window.chase_var.set(False)
            self.window._toggle_chase()
            self.assertEqual(load_preferences(path).position, position)
            second_root = tk.Tk()
            second_root.withdraw()
            other = PetWindow(second_root, Path(__file__).resolve().parents[1] / "assets" / "lulu", settings_path=path)
            try:
                second_root.deiconify()
                second_root.update()
                self.assertEqual((second_root.winfo_x(), second_root.winfo_y()), (position.x, position.y))
                self.assertTrue(other.state.quiet_mode)
                self.assertFalse(other.state.chase_enabled)
            finally:
                other.close()
            self.window.settings_path = None

    def test_return_to_corner_sets_a_stable_home(self):
        self.window._return_to_corner()
        self.root.update_idletasks()
        work = self.window.region.display(self.window.display_id).work
        width, height = self.root.winfo_width(), self.root.winfo_height()
        self.assertEqual(self.window.home_position,
                         Point(work.right - width - 120, work.bottom - height - 120))


if __name__ == "__main__":
    unittest.main()
