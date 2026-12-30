from dataclasses import replace
import unittest
from unittest.mock import Mock, patch
from lulu_pet.companion import Action, begin
from lulu_pet.fetch_game import FetchGame, FetchPhase
import test_work_touch_preview as fixture

class DanceFramePacingTests(unittest.TestCase):
    setUp=fixture.WorkTouchPreviewTests.setUp

    def test_expression_timer_includes_settling_and_interruptions_but_never_the_loop(self):
        pet = self.pet
        actor = pet.animator
        pet.companion = begin(pet.companion, Action.NONE, 100)
        pet._now = lambda: now
        actor.last_action = "expression-thinking"
        actor.expression_started_at = 100
        actor.expression_join = ("expression-waiting", 15, 1, 18, "join-waiting-thinking", None)
        with (patch.object(pet.interaction_timer, "set_active") as timer,
              patch.object(pet, "_schedule_frame"), patch.object(pet, "_show_current_frame"),
              patch.object(pet.root, "winfo_viewable", return_value=True) as visible):
            for now, expected in ((100.05, True), (100.29, True), (100.31, False), (105., False)):
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (expected,), now)
            actor.expression_join = ("expression-waiting", 0, 0, 0, "join-waiting-thinking",
                                     ("join-happy-waiting", 2, 4))
            now = 100.27
            pet._advance_frame()
            self.assertEqual(timer.call_args.args, (True,))
            for changes in ({"quiet_mode": True}, {"hidden": True}, {"reduced": True}, {"covered": True}):
                pet.state = replace(pet.state, quiet_mode=changes.get("quiet_mode", False))
                pet.hidden = changes.get("hidden", False)
                pet.preferences = replace(pet.preferences, behavior=replace(
                    pet.preferences.behavior, reduced_motion=changes.get("reduced", False)))
                visible.return_value = not changes.get("covered", False)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (False,), changes)

    def test_gaze_uses_the_timer_only_while_following_a_moving_pointer(self):
        pet = self.pet
        pet.companion = begin(pet.companion, Action.NONE, 100)
        pet._now = lambda: now
        with (patch.object(pet.interaction_timer, "set_active") as timer,
              patch.object(pet, "_schedule_frame"), patch.object(pet, "_show_current_frame"),
              patch.object(pet.root, "winfo_viewable", return_value=True)):
            for working in (False, True):
                pet.state = replace(pet.state, work_mode=working)
                mode = "work" if working else "normal"
                now = 100 + 4*int(working)
                motion = pet.ambient_motion
                motion.look(now, 154, 70, mode, allowed=True, crown=False)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (True,))
                for i in range(45):
                    now += 1/30
                    motion.look(now, 154, 70, mode, allowed=True, crown=False)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (False,))
                now += .05
                motion.look(now, 146, 90, mode, allowed=True, crown=False)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (True,))
                now += .05
                motion.look(now, 146, 90, mode, allowed=True, crown=False, pointer_present=False)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args, (False,))

    def test_timer_follows_visible_dance_and_feed_and_respects_reduced_motion(self):
        pet=self.pet
        with patch.object(pet.interaction_timer,"set_active") as timer, patch.object(pet,"_schedule_frame"), \
                patch.object(pet,"_show_current_frame"), patch.object(pet.root,"winfo_viewable",return_value=True):
            for action,reduced,wanted in ((Action.DANCE,False,True),(Action.DANCE,True,False),
                                          (Action.IDLE_FULL_STRETCH,False,True),(Action.IDLE_FULL_STRETCH,True,False),
                                          (Action.FEED,False,True),(Action.FEED,True,False),
                                          (Action.FULL,False,True),(Action.FULL,True,False),
                                          (Action.NONE,False,False)):
                pet.preferences=replace(pet.preferences,behavior=replace(pet.preferences.behavior,reduced_motion=reduced))
                pet.companion=begin(pet.companion,action,100)
                pet._advance_frame()
                self.assertEqual(timer.call_args.args,(wanted,))

    def test_running_timer_ends_when_the_ball_is_ready_or_motion_is_reduced(self):
        pet = self.pet
        game = Mock(spec=FetchGame)
        game.mode = "basket"
        pet.fetch_game = game
        with patch.object(pet.interaction_timer, "set_active") as timer, patch.object(pet, "_schedule_frame"), \
                patch.object(pet, "_show_current_frame"), patch.object(pet.root, "winfo_viewable", return_value=True):
            for mode in ("basket","fetch"):
                game.mode = mode
                for phase, reduced, expected in ((FetchPhase.CHASE, False, True), (FetchPhase.CARRY, False, True),
                                                 (FetchPhase.CHASE, True, False), (FetchPhase.READY, False, False)):
                    with self.subTest(mode=mode, phase=phase, reduced=reduced):
                        game.phase = phase
                        pet.preferences = replace(pet.preferences, behavior=replace(
                            pet.preferences.behavior, reduced_motion=reduced))
                        pet._advance_frame()
                        self.assertEqual(timer.call_args.args, (expected,))
