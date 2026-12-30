import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lulu_pet.movement import Point
from lulu_pet.ambient_motion import AmbientMotion
from lulu_pet.companion import Action, Companion
from lulu_pet.bond import Bond
from lulu_pet.pet_state import PetMood, PetState, start_chase
from lulu_pet.pet_window import PetWindow
from lulu_pet.pointer_play import PointerPlay
from lulu_pet.preferences import Preferences
from lulu_pet.motion_feel import LiveTouch, MotionFeel, TouchFeel
from lulu_pet.work_buddy import WorkBuddy
from lulu_pet.action_director import ActionDirector
from lulu_pet.pet_toss import PointerTrail
from pathlib import Path


class PetWindowInteractionTests(unittest.TestCase):
    def setUp(self):
        self.window = PetWindow.__new__(PetWindow)
        self.window.preferences = Preferences()
        self.window.root = Mock()
        self.window.root.winfo_x.return_value = 100
        self.window.root.winfo_y.return_value = 100
        self.window.root.winfo_width.return_value = 192
        self.window.root.winfo_height.return_value = 208
        self.window.root.winfo_pointerx.return_value = 1100
        self.window.root.winfo_pointery.return_value = 800
        self.window.label = Mock()
        self.window.label.winfo_rootx.return_value = 100
        self.window.label.winfo_rooty.return_value = 100
        self.window.menu = Mock()
        self.window.menu.winfo_ismapped.return_value = False
        self.window.animator = None
        self.window.state = PetState.new(now=100.0)
        self.window.companion = Companion.new(now=100.0)
        self.window.bond = Bond()
        self.window.bond_awards = {}
        self.window.fetch_game = None
        self.window.basket_game = None
        self.window.pending_fetch = False
        self.window.motion_feel = MotionFeel(100)
        self.window.ambient_motion = AmbientMotion(100)
        self.window.touch_feel = TouchFeel(100)
        self.window.live_touch = LiveTouch()
        self.window.work_buddy = WorkBuddy.new(100)
        self.window.director=ActionDirector(Path(__file__).resolve().parents[1]/"assets/lulu")
        self.window.pointer_trail=PointerTrail()
        self.window.pointer_play = PointerPlay()
        self.window.pet_toss=None
        self.window.render_scale=1.0
        self.window.confine_screen=True
        self.window.closed=False
        self.window.state_job = "after#1"
        self.window.observation=False
        self.window.hidden = False
        self.window.paused_at = None
        self.window.settings_path = None
        self.window.head_pointer = None
        self.window.nap_after_return = False
        self.window.happy_until = 0.0
        self.window.drag_offset = None
        self.window.drag_start = None
        self.window.drag_active = False
        self.window.chase_origin = None
        self.window.return_target = None
        self.window.frame_index = 0
        self.window._show_current_frame = Mock()
        self.window._sync_menu_variables = Mock()
        self.window._opaque_at = Mock(return_value=True)

    def test_pouch_release_starts_feeding_with_extended_feedback(self):
        event = SimpleNamespace(x_root=155, y_root=245)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_press(event)
        self.assertNotEqual(self.window.companion.action, Action.FEED)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
            self.window._on_release(event)
        self.assertEqual(self.window.companion.action, Action.FEED)
        self.assertGreaterEqual(self.window.happy_until, 101.5)

    def test_body_double_click_keeps_celebration_after_release(self):
        # Window origin is (100,100); this point lies on the belly.
        event = SimpleNamespace(x_root=211, y_root=240)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_double_click(event)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
            self.window._on_release(event)
        self.assertAlmostEqual(self.window.happy_until, 101.8)

    def test_crown_double_click_finishes_with_the_guard(self):
        event = SimpleNamespace(x_root=196, y_root=130)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_double_click(event)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.1):
            self.window._on_release(event)
        self.assertEqual(self.window.companion.action, Action.CAP_GUARD)
        self.assertLessEqual(self.window.happy_until, 100.1)

    def test_small_hand_movement_does_not_move_the_pet(self):
        with patch("lulu_pet.pet_window.time.monotonic", return_value=100.0):
            self.window._on_press(SimpleNamespace(x_root=196, y_root=130))
        self.window._on_drag(SimpleNamespace(x_root=198, y_root=131))
        self.window.root.geometry.assert_not_called()

    def test_timers_do_not_start_actions_during_a_drag(self):
        self.window.drag_offset = (96, 30)
        self.window.state = PetState.new(now=0.0)
        with patch("lulu_pet.pet_window.time.monotonic", return_value=301.0):
            self.window._advance_state()
        self.assertEqual(self.window.state.mood, PetMood.IDLE)
        self.window.root.geometry.assert_not_called()
        self.window.root.after.assert_called_once()
        self.assertIs(self.window.state_job, self.window.root.after.return_value)

    def test_a_chase_that_cannot_catch_mouse_returns_home(self):
        self.window.state = start_chase(
            PetState(mood=PetMood.ANGRY, last_interaction_at=0.0), now=300.0
        )
        self.window.chase_origin = Point(100, 100)
        self.window.root.winfo_pointerx.return_value = 2000
        self.window.root.winfo_pointery.return_value = 2000
        with patch("lulu_pet.pet_window.time.monotonic", return_value=309.0):
            self.window._advance_state()
        self.assertNotEqual(self.window.state.mood, PetMood.CHASE)
        self.assertEqual(self.window.state.last_chase_at, 309.0)


if __name__ == "__main__":
    unittest.main()
