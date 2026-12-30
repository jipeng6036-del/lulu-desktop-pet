from math import tau
from pathlib import Path
import unittest

from lulu_pet.ambient_motion import AmbientMotion, AmbientPose
from lulu_pet.gait import GaitPlayer, PHASES, gait_index
from lulu_pet.clip_library import ClipLibrary
from lulu_pet.interaction import hit_zone, is_hat, is_nose, HitZone
from lulu_pet.movement import Motion, Point, ease_toward


ASSETS=Path(__file__).resolve().parents[1]/"assets/lulu"


class DirectionalMotionTests(unittest.TestCase):
    def test_stroll_ankle_is_free_between_footfalls_and_planted_during_contact(self):
        gait = GaitPlayer(ASSETS/"clips")
        self.addCleanup(gait.clips.close)

        def patch(phase, x, side="right"):
            token = "gait-"+side, 13+2*PHASES+phase
            pose = gait.clips.frame(token[0], token[1]/gait.clips.fps)
            return gait.stroll_foot_patch(token, pose, x)

        self.assertIsNone(patch(2, 112))
        self.assertEqual(patch(2, 115)[1], (-3, 0))
        self.assertIsNone(patch(7, 120))
        self.assertIsNone(patch(9, 124))
        self.assertIsNone(patch(13, 144))
        self.assertIsNone(patch(0, 180, "left"))
        for phase in (1, 2, 3):
            adjustment = patch(phase, 180-4*phase, "left")
            if adjustment:
                self.assertLess(adjustment[0][0], 100)
                self.assertLessEqual(abs(adjustment[1][0]), 6)
        self.assertIsNone(patch(5, 160, "left"))
        self.assertIsNone(gait.contact_key)

    def test_compact_pose_cache_reconstructs_the_same_visible_sprite(self):
        normal=ClipLibrary(ASSETS/"clips")
        compact=ClipLibrary(ASSETS/"clips",compact=True)
        for name in ("gait-left","gait-right","nuzzle-to-lift"):
            for i in (0,19,64):
                im=compact.frame(name,i/30)
                self.assertEqual(im.convert("RGBa").tobytes(),normal.frame(name,i/30).convert("RGBa").tobytes())
                self.assertEqual(im.info["lulu_frame"],(name,i))

    def test_arrival_does_not_teleport_across_the_target_on_a_reversal(self):
        start=Motion(0,0,155,0)
        moved=ease_toward(start,Point(-2,0),1/30)
        self.assertGreater(moved.x,0)
        self.assertGreater(moved.vx,0)
        for _ in range(100):
            moved=ease_toward(moved,Point(-2,0),1/30)
        self.assertEqual(moved,Motion(-2,0))

    def test_short_approach_keeps_facing_and_uses_the_small_stride_bank(self):
        motion = AmbientMotion(0, cycle_distances=(72, 54))
        motion.facing = 1.0
        motion.position = (100, 0)
        motion.walk_remaining = 18
        pose = motion.sample(1/30, (101, 0), 1, "normal", walking=True, looking=False, pursuing=True)
        self.assertGreater(pose.facing, .68)
        self.assertIn(gait_index(pose.facing, pose.step_phase, pose.travel_stride), range(13, 31))
        self.assertAlmostEqual(pose.step_phase, tau/54)

        motion.walk_remaining = 0
        for i in range(2, 8):
            pose = motion.sample(i/30, (101, 0), 1, "normal", walking=True, looking=False, pursuing=True)
        self.assertEqual(gait_index(pose.facing, pose.step_phase, pose.travel_stride), 0)

    def test_two_authored_gaits_loop_and_can_unwind_from_the_visible_phase(self):
        player=GaitPlayer(ASSETS/"clips")
        for yaw,side in ((1.0,"right"),(-1.0,"left")):
            seen=set()
            for i in range(PHASES):
                phase=tau*i/PHASES
                pose=AmbientPose(0,0,0,step_phase=phase,facing=yaw,walking=True)
                frame=player.sample(pose,5+i/30)
                clip,index=frame.info["lulu_frame"]
                self.assertEqual(clip,"gait-"+side)
                self.assertEqual(index,gait_index(yaw,phase))
                seen.add(frame.tobytes())
            self.assertGreaterEqual(len(seen),PHASES-2)
            targets=player.hit_targets
            self.assertTrue(is_hat(targets.hat_x,targets.hat_y,192,208,targets))
            self.assertTrue(is_nose(targets.nose_x,targets.nose_y,192,208,targets))
            self.assertGreaterEqual(frame.getpixel((targets.nose_x,targets.nose_y))[3],96)
            self.assertEqual(hit_zone(targets.pouch_x,targets.pouch_y,192,208,targets),HitZone.POUCH)
            self.assertEqual(gait_index(yaw,0),gait_index(yaw,tau))
            time=5+(PHASES-1)/30
            self.assertEqual(player.sample(None,time).info["lulu_frame"],(clip,index))
            for i in range(1,11):
                last=player.sample(None,time+i/30)
            self.assertIsNone(last)

    def test_pointer_distance_marks_solitude_without_its_own_animation(self):
        motion=AmbientMotion(0)
        motion.look(0, 600, 500, "normal", allowed=True, crown=False)
        self.assertFalse(motion.alone(1.99))
        self.assertTrue(motion.alone(2.0))
        self.assertEqual(motion.sample(9.9, (0, 0), 1, "normal", walking=False, looking=True).scan, 0)
        motion.look(10, 60, 78, "normal", allowed=True, crown=False)
        self.assertLess(motion.eyes[0], 0)
        self.assertFalse(motion.alone(15))
        motion.look(16, 0, 0, "work", allowed=True, crown=False, pointer_present=False)
        self.assertTrue(motion.alone(18))
        motion.look(18.1, 0, 0, "quiet", allowed=False, crown=False)
        self.assertFalse(motion.alone(30))

    def test_fully_seated_floor_sleep_uses_seated_hit_targets(self):
        for token in (("sleep-enter",44),("sleep-loop",31),("wake",7)):
            self.assertEqual(hit_zone(96,163,192,208,token),HitZone.POUCH)
            self.assertTrue(is_hat(96,59,192,208,token))
