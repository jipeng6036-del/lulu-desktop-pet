from pathlib import Path
import unittest
from unittest.mock import patch
from lulu_pet.animation import SpriteAnimator
from lulu_pet.ambient_motion import AmbientPose
from lulu_pet.clip_library import ClipLibrary

ASSETS=Path(__file__).resolve().parents[1]/"assets/lulu"

class MotionHandoffTests(unittest.TestCase):
    def setUp(self):
        paths={p.name:sorted(p.glob("frame_*.png")) for p in ASSETS.iterdir()
               if p.is_dir() and any(p.glob("frame_*.png"))}
        self.actor=SpriteAnimator(paths,0)

    def draw(self,action,now,age=0,**options):
        return self.actor.render(("idle",0),now,action,age,**options)

    def test_early_work_wake_reverses_the_visible_pose(self):
        for age in (.10,.35,.70,1.10):
            self.draw("work_nap",100,age)
            prior=self.actor.dense_token
            self.draw("wake",100,0)
            self.assertEqual(prior,self.actor.dense_token)
            self.draw("wake",100.067,.067)
            self.assertEqual(self.actor.dense_token[0],"work-nap-enter")
            self.assertLess(self.actor.dense_token[1],prior[1])

    def check_interrupted_rise(self, action, clip):
        self.draw(action, 100., .4)
        self.draw("wake", 100.1)
        shown = self.draw("wake", 100.22, .12)
        name, index = self.actor.dense_token
        self.assertEqual(name, clip)
        self.assertGreater(index, 1)
        # The state timer can finish waking up before the next paint.
        end = self.actor.finish_reaction_before("none", 100.6, shown)
        self.assertIsNotNone(end)
        first = self.draw("none", 100.6)
        self.assertTrue(first.tobytes() == shown.tobytes())
        self.draw("none", (100.6+end)/2)
        self.assertLess(self.actor.dense_token[1], index)
        self.draw("none", end+.001)
        self.assertEqual(self.actor.dense_token, (clip, 0))

    def test_interrupted_rise_from_sleep_lands_from_the_last_frame(self):
        self.check_interrupted_rise("sleep", "sleep-enter")

    def test_interrupted_rise_from_work_nap_lands_from_the_last_frame(self):
        self.check_interrupted_rise("work_nap", "work-nap-enter")

    def test_work_loop_moves_chest_with_feet_at_same_height(self):
        frames=[self.draw("work_nap",100+i/30,2+i/30,calm=True) for i in range(16)]
        self.assertGreaterEqual(len({im.crop((63,105,130,152)).tobytes() for im in frames}),3)
        floors=[im.getchannel("A").point(lambda v:255 if v>=96 else 0).getbbox()[3] for im in frames]
        self.assertLessEqual(max(floors)-min(floors),1)

    def test_switch_during_join_keeps_presented_pose(self):
        self.draw("expression-thinking",1)
        self.draw("expression-thinking",2)
        self.draw("expression-talking",2.01)
        prev=self.draw("expression-talking",2.18)
        nxt=self.draw("expression-failed",2.18)
        self.assertEqual(prev.convert("RGBa").tobytes(),nxt.convert("RGBa").tobytes())
        self.draw("expression-failed",2.80)
        self.assertEqual(self.actor.dense_token[0],"expression-failed")

    def test_gaze_can_blink_without_resetting_head(self):
        pose=lambda blink:AmbientPose(0,0,0,scan=-1,eyelid=blink)
        opened=self.draw("none",10,ambient=pose(0))
        closed=self.draw("none",10,ambient=pose(8))
        self.assertNotEqual(opened.crop((42,45,145,80)).tobytes(),closed.crop((42,45,145,80)).tobytes())
        self.assertEqual(opened.crop((20,100,165,190)).tobytes(),closed.crop((20,100,165,190)).tobytes())

    def test_first_recovery_frame_and_detail_skip_full_atlas_decode(self):
        lib=ClipLibrary(ASSETS/"clips")
        with patch.object(lib,"_decode",side_effect=AssertionError("Unexpected full atlas decode")):
            index=lib.count("recovery-offer")-1
            self.assertEqual(lib.frame("recovery-offer",100).size,(192,208))
            self.assertEqual(lib.detail_frame(("recovery-offer",index)).size,(384,416))
