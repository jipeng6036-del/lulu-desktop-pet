from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.companion import Action
from lulu_pet.displays import Display,DesktopRegion,Rect,map_legacy_position
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.movement import Point
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import load_preferences
from lulu_pet.tray_bridge import TrayBridge
from lulu_pet.pet_toss import PetToss
from lulu_pet.work_buddy import WorkBuddy


ASSETS=Path(__file__).resolve().parents[1]/"assets/lulu"


class DesktopWindowV3Tests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        main=Display("main",Rect(0,0,1707,1067),Rect(0,0,1707,1067),1,True)
        left=Display("left",Rect(-1280,0,1280,1000),Rect(-1280,0,1280,1024),1.25)
        self.region=DesktopRegion((main,left))
        self.window=PetWindow(self.root,ASSETS,display_provider=lambda:self.region)
        self.root.deiconify()
        self.root.update_idletasks()
        for job in (self.window.state_job,self.window.motion_job,self.window.frame_job):self.root.after_cancel(job)

    def tearDown(self):
        self.window.close()

    def event(self,x,y):
        return SimpleNamespace(x_root=round(self.window.label.winfo_rootx()+x*self.window.render_scale),
                               y_root=round(self.window.label.winfo_rooty()+y*self.window.render_scale))

    def test_releasing_a_startup_read_lock_does_not_overwrite_the_unloaded_settings(self):
        from lulu_pet.preferences import PreferencesError

        self.window.close()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"settings.json"
            original = b'{"version":3,"size_percent":120,"work_mode":true}'
            path.write_bytes(original)
            self.root = tk.Tk()
            self.root.withdraw()
            with (patch("lulu_pet.pet_window.load_preferences", side_effect=PreferencesError("busy")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=lambda: self.region)
            w = self.window
            self.root.update_idletasks()
            w.life.persist(w._now())
            w._open_settings()
            self.root.update_idletasks()
            self.assertIn("重启", w.settings_window.message.cget("text"))
            self.assertEqual(path.read_bytes(), original)
            w.close()
            self.assertEqual(path.read_bytes(), original)
            self.root = tk.Tk()
            self.root.withdraw()
            self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=lambda: self.region)
            self.root.update_idletasks()
            self.assertEqual(self.window.size_percent, 120)
            self.assertTrue(self.window.state.work_mode)
            self.assertFalse(self.window._preference_write_pending)
            self.window.close()

    def test_loading_the_animator_does_not_deduct_startup_time_twice(self):
        from lulu_pet.animation import SpriteAnimator
        from lulu_pet.life_reminders import ReminderSnapshot
        from lulu_pet.preferences import Preferences, save_preferences

        self.window.close()
        wall = 1800000000
        for loading in (4, 90):
            with self.subTest(seconds=loading), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"settings.json"
                state = ReminderSnapshot(saved_at=wall, water_due=wall+602, rest_due=wall+341, mute_until=wall+1800)
                save_preferences(path, Preferences(work_mode=True, break_minutes=50, reminder_state=state))
                elapsed = 0

                def load(*args, **kwargs):
                    nonlocal elapsed
                    actor = SpriteAnimator(*args, **kwargs)
                    elapsed += loading
                    return actor

                self.root = tk.Tk()
                self.root.withdraw()
                with (patch("lulu_pet.pet_window.SpriteAnimator", side_effect=load),
                      patch("time.time", side_effect=lambda: wall+elapsed)):
                    self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=lambda: self.region,
                                            clock=lambda: 100+elapsed)
                    self.root.update_idletasks()
                    saved = load_preferences(path).reminder_state
                    self.window.close()
                self.assertEqual(elapsed, loading)
                self.assertEqual(saved.saved_at, wall+loading)
                # A long closed interval freezes the remaining countdown.
                spent = loading if loading < 60 else 0
                self.assertEqual(saved.water_due-saved.saved_at, 602-spent)
                self.assertEqual(saved.rest_due-saved.saved_at, 341-spent)
                self.assertEqual(saved.mute_until, wall+1800)

    def test_all_sizes_keep_proportional_rendering_hit_testing_and_toy(self):
        for attempt, percent in enumerate((60, 100, 140)):
            with self.subTest(percent=percent):
                now = 100 + attempt * 30
                with patch("lulu_pet.pet_window.time.monotonic", return_value=now - 2):
                    self.window._apply_desktop_options(percent,"main",True,False)
                    self.window._show_current_frame()
                self.root.update_idletasks()
                self.assertEqual(self.window.display_frame.width(),round(192*percent/100))
                self.assertEqual(self.window.display_frame.height(),round(208*percent/100))
                with patch("lulu_pet.pet_window.time.monotonic",return_value=now):
                    event=self.event(60,145)
                    self.window._on_press(event)
                    self.window._on_release(event)
                self.assertEqual(self.window.companion.action,Action.FEED)
                self.window.companion=replace(self.window.companion,action=Action.NONE,feed_available_at=0)
                with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 10):
                    self.window._start_fetch()
                for frame in range(1, 80):
                    if not self.window.pending_fetch:
                        break
                    with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 10 + frame / 30):
                        self.window._show_current_frame()
                        self.window._advance_state()
                        self.root.after_cancel(self.window.state_job)
                game=self.window.fetch_game
                self.assertIsNotNone(game)
                game.advance(now + 13, game.origin)
                x, y = game.recovery["offer"][-1] if game.recovery else (96, 130)
                expected=Point(round(self.window.label.winfo_rootx()+x*self.window.render_scale),
                               round(self.window.label.winfo_rooty()+y*self.window.render_scale))
                self.assertEqual(game.ball_position,expected)
                self.assertEqual(self.window.toy_window.image.width(),round(48*percent/100))
                side=self.window.toy_window.image.width()
                with patch("lulu_pet.pet_window.time.monotonic",return_value=now + 13.1):
                    self.window.toy_window._press(SimpleNamespace(x=side//2,y=side//2,
                                          x_root=game.ball_position.x,y_root=game.ball_position.y))
                self.assertEqual(game.phase,FetchPhase.DRAGGING)
                with patch("lulu_pet.pet_window.time.monotonic", return_value=now + 14):
                    self.window._cancel_fetch(restore=False)

    def test_negative_monitor_move_is_absolute_and_unplug_recovers(self):
        self.window._apply_desktop_options(100,"left",True,False)
        self.root.update_idletasks()
        self.assertLess(self.root.winfo_x(),0)
        self.assertEqual(self.window.display_frame.width(),240)
        self.region=DesktopRegion((self.region.displays[0],))
        self.window.next_display_check=0
        self.window._refresh_displays(100)
        self.root.update_idletasks()
        self.assertEqual(self.window.display_id,"main")
        self.assertTrue(self.region.contains_window(self.window.home_position,192,208))

    def test_settings_controls_apply_and_persist_without_clearing_bond(self):
        with tempfile.TemporaryDirectory() as folder:
            self.window.settings_path=Path(folder)/"settings.json"
            self.window._open_settings()
            settings=self.window.settings_window
            settings.size_var.set(75)
            settings.confine_var.set(False)
            settings.throw_var.set(True)
            settings.apply()
            saved=load_preferences(self.window.settings_path)
            self.assertEqual(saved.size_percent,75)
            self.assertTrue(saved.allow_throw)
            self.assertFalse(saved.confine_screen)
            self.assertEqual(saved.bond,self.window.bond)
            self.window.settings_path=None

    def test_hide_restore_and_tray_quit_use_the_main_thread(self):
        self.window.tray=TrayBridge(ASSETS/"idle/frame_001.png")
        self.window.tray.commands.put("toggle")
        self.window._poll_tray()
        self.assertEqual(self.root.state(),"withdrawn")
        self.assertTrue(self.window.state.paused)
        self.window.tray.commands.put("toggle")
        self.window._poll_tray()
        self.assertFalse(self.window.hidden)
        self.assertFalse(self.window.state.paused)
        self.window.tray.commands.put("quit")
        self.window._poll_tray()
        self.assertTrue(self.window.closed)

    def test_opt_in_throw_and_midair_grab_stop_immediately(self):
        self.window.allow_throw=True
        press=self.event(112,150)
        moved=SimpleNamespace(x_root=press.x_root-140,y_root=press.y_root-50)
        with patch("lulu_pet.pet_window.time.monotonic",return_value=100):self.window._on_press(press)
        with patch("lulu_pet.pet_window.time.monotonic",return_value=100.1):self.window._on_drag(moved)
        with patch("lulu_pet.pet_window.time.monotonic",return_value=100.12):self.window._on_release(moved)
        self.assertIsNotNone(self.window.pet_toss)
        self.assertIsNone(self.window.label.grab_current())
        self.root.update_idletasks()
        with patch("lulu_pet.pet_window.time.monotonic",return_value=100.3):self.window._on_press(self.event(96,75))
        self.assertIsNone(self.window.pet_toss)
        self.assertEqual(self.window.companion.action,Action.PET)

    def test_legacy_position_mapping_uses_each_monitor_not_a_single_global_scale(self):
        legacy=DesktopRegion((Display("left",Rect(-1024,0,1024,800),Rect(-1024,0,1024,819),1),))
        mapped=map_legacy_position(Point(-800,200),legacy,self.region)
        self.assertEqual(mapped.x,-1000)
        self.assertEqual(mapped.y,round(200*1024/819))

    def test_explicit_resize_while_paused_keeps_the_clock_but_resizes_pixels(self):
        self.window.paused_var.set(True)
        with patch("lulu_pet.pet_window.time.monotonic",return_value=100):self.window._toggle_paused()
        with patch("lulu_pet.pet_window.time.monotonic",return_value=200):
            self.window._apply_desktop_options(60,"main",True,False)
        self.assertTrue(self.window.state.paused)
        self.assertEqual(self.window.paused_at,100)
        self.assertEqual(self.window.display_frame.width(),115)
        self.assertEqual(self.window.animator.alpha.size,(115,125))

    def test_toss_finishes_at_a_visible_position_and_updates_home(self):
        point=Point(800,400)
        self.window._place(point)
        self.root.update_idletasks()
        self.window.pet_toss=PetToss(point,(-700,-150),self.region.primary.work,(192,208),100,1)
        self.window.last_motion_at=100
        for tick in range(1,110):
            with patch("lulu_pet.pet_window.time.monotonic",return_value=100+tick/30):
                self.window._advance_motion()
            self.root.after_cancel(self.window.motion_job)
            self.root.update_idletasks()
            if self.window.pet_toss is None:break
        self.assertIsNone(self.window.pet_toss)
        self.assertTrue(self.region.contains_window(self.window.home_position,192,208))
        self.assertNotEqual(self.window.home_position,point)

    def test_open_settings_defers_an_overdue_work_reminder(self):
        self.window.state=replace(self.window.state,work_mode=True)
        self.window.work_buddy=WorkBuddy.new(0,25)
        self.window._open_settings()
        self.root.update_idletasks()
        with patch("lulu_pet.pet_window.time.monotonic",return_value=1501):self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.assertEqual(self.window.companion.action,Action.NONE)
        self.assertEqual(self.window.work_buddy.next_break_at,1500)
