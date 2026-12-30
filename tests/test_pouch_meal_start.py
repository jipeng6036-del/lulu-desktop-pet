import unittest
from unittest.mock import patch

import test_desktop_window_v3 as desktop_tests
from lulu_pet.companion import Action
from lulu_pet.pet_state import PetMood


class PouchMealStartTests(unittest.TestCase):
    setUp=desktop_tests.DesktopWindowV3Tests.setUp
    tearDown=desktop_tests.DesktopWindowV3Tests.tearDown
    event=desktop_tests.DesktopWindowV3Tests.event

    def test_holding_the_pouch_does_not_raise_an_unrelated_paw(self):
        pet=self.window
        with patch('time.monotonic',return_value=100):
            pet._on_press(self.event(60,145))
        with patch('time.monotonic',return_value=100.39):
            pet._show_current_frame()
        self.assertEqual(pet.companion.action,Action.NONE)
        self.assertEqual(pet.state.mood,PetMood.IDLE)
        self.assertNotIn((pet.animator.dense_token or ('',0))[0],('notice-happy','expression-happy'))

    def test_on_pouch_release_only_the_meal_is_painted(self):
        pet=self.window
        actions=[]
        render=pet._show_current_frame
        def observe():
            actions.append(pet.companion.action)
            render()
        with patch('time.monotonic',return_value=100):
            pet._on_press(self.event(60,145))
        with patch('time.monotonic',return_value=100.12), patch.object(pet,'_show_current_frame',new=observe):
            pet._on_release(self.event(60,145))
        self.assertEqual(actions,[Action.FEED])
