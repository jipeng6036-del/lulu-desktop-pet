from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from lulu_pet.bond import Bond
from lulu_pet.companion import Action
from lulu_pet.displays import Display,DesktopRegion,Rect,map_legacy_position
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.ground_geometry import ground_anchor, map_anchor
from lulu_pet.movement import Point
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import Preferences, load_preferences, save_preferences
from lulu_pet.tray_bridge import TrayBridge
from lulu_pet.pet_toss import PetToss
from lulu_pet.work_buddy import WorkBuddy
from window_test_support import display_provider, fail_call


ASSETS=Path(__file__).resolve().parents[1]/"assets/lulu"


class DesktopWindowV3Tests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        main=Display("main",Rect(0,0,1707,1067),Rect(0,0,1707,1067),1,True)
        left=Display("left",Rect(-1280,0,1280,1000),Rect(-1280,0,1280,1024),1.25)
        self.region=DesktopRegion((main,left))
        self.window=PetWindow(self.root,ASSETS,display_provider=display_provider(self))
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
            with (patch("lulu_pet.pet_window.load_preferences", new=fail_call(PreferencesError, "busy")),
                  self.assertLogs("lulu_pet.pet_window", level="WARNING")):
                self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=display_provider(self))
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
            self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=display_provider(self))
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
                    self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=display_provider(self),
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

    def test_a_midair_regrab_uses_only_the_latest_reverse_flick(self):
        w = self.window
        w.allow_throw = True
        w._place(Point(480, 300))
        self.root.update()
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            for side in (1, -1):
                press = self.event(112, 150)
                w._on_press(press)
                self.assertIsNone(w.pet_toss)
                now += .08
                w._on_drag(SimpleNamespace(x_root=press.x_root+side*180, y_root=press.y_root))
                self.assertTrue(w.drag_active)
                now += .06
                w._on_release(SimpleNamespace(x_root=press.x_root+side*100, y_root=press.y_root))
                toss = w.pet_toss
                self.assertIsNotNone(toss)
                self.assertLess(side*toss.body.velocity.x, 0)
                before = toss.position
                now += .05
                w._tick_motion()
                self.root.update_idletasks()
                self.assertLess(side*(self.root.winfo_x()-before.x), 0)
                self.assertIsNone(w.label.grab_current())

    def test_stroking_the_head_before_a_small_lift_is_not_a_reverse_throw(self):
        w = self.window
        w.allow_throw = True
        self.root.update()
        press = self.event(96, 75)
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            now += .05
            w._on_drag(SimpleNamespace(x_root=press.x_root-16, y_root=press.y_root))
            self.assertFalse(w.drag_active)
            now += .04
            w._on_release(SimpleNamespace(x_root=press.x_root+19, y_root=press.y_root))
        self.assertIsNone(w.pet_toss)
        self.assertFalse(w._pointer_down)

    def test_a_blocked_drag_against_the_display_edge_does_not_throw(self):
        w = self.window
        w.allow_throw = w.confine_screen = True
        point = Point(self.region.primary.work.right-self.root.winfo_width(), 300)
        w._place(point)
        self.root.update()
        press = self.event(112, 150)
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            now += .08
            w._on_drag(SimpleNamespace(x_root=press.x_root+72, y_root=press.y_root))
            self.assertTrue(w.drag_active)
            now += .06
            w._on_release(SimpleNamespace(x_root=press.x_root+30, y_root=press.y_root))
        self.assertEqual(w.home_position, point)
        self.assertIsNone(w.pet_toss)

    def test_crossing_the_head_threshold_by_one_pixel_after_a_hold_is_not_a_flick(self):
        w = self.window
        w.allow_throw = True
        self.root.update()
        press = self.event(96, 75)
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            now += .20
            w._on_drag(SimpleNamespace(x_root=press.x_root+16, y_root=press.y_root))
            self.assertFalse(w.drag_active)
            now += .03
            w._on_release(SimpleNamespace(x_root=press.x_root+19, y_root=press.y_root))
        self.assertFalse(w._pointer_down)
        self.assertIsNone(w.pet_toss)

    def edge_drag(self, side, *, slide=0, released=.15, back=0):
        w = self.window
        w.allow_throw = w.confine_screen = True
        wall = self.region.primary.work.right - self.root.winfo_width() if side > 0 else 0
        w._place(Point(wall - side*100, 300))
        self.root.update()
        press = self.event(112, 150)
        now = 100.
        def moved(distance, along):
            return SimpleNamespace(x_root=press.x_root + side*distance, y_root=press.y_root + along)
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            now += .04
            w._on_drag(moved(100, 0))
            if released >= .08:
                now = 100.08
                w._on_drag(moved(170, slide//3))
            if back:
                now = 100.11
                w._on_drag(moved(130, slide//2))
            now = 100. + released
            w._on_release(moved(100-back if back else 120, slide))
            self.assertFalse(w._pointer_down)
            if w.pet_toss is None:
                now += .1
                w._tick_motion()
                self.root.update_idletasks()
                self.assertEqual(self.root.winfo_x(), wall-side*back)

    def test_turning_back_within_the_blocked_edge_does_not_throw_toward_the_wall(self):
        for side in (1, -1):
            with self.subTest(side=side):
                self.edge_drag(side)
                self.assertIsNone(self.window.pet_toss)

    def test_throwing_along_a_wall_keeps_only_the_moving_axis(self):
        self.edge_drag(1, slide=155)
        velocity = self.window.pet_toss.body.velocity
        self.assertEqual(velocity.x, 0)
        self.assertGreater(velocity.y, 0)

    def test_stepping_one_pixel_away_from_a_settled_wall_does_not_rearm_the_throw(self):
        self.edge_drag(-1, back=1)
        self.assertIsNone(self.window.pet_toss)

    def test_stepping_away_from_a_wall_does_not_cancel_a_real_inward_flick(self):
        self.edge_drag(1, back=90)
        self.assertLess(self.window.pet_toss.body.velocity.x, 0)

    def test_a_flick_released_just_as_it_touches_the_wall_still_bounces(self):
        self.edge_drag(1, released=.048)
        self.assertGreater(self.window.pet_toss.body.velocity.x, 0)

    def test_after_a_long_grip_a_recent_stationary_sample_can_start_a_flick(self):
        w = self.window
        w.allow_throw = True
        self.root.update()
        press = self.event(112, 150)
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            for at, dx in ((.20, 3), (.232, 45)):
                now = 100. + at
                w._on_drag(SimpleNamespace(x_root=press.x_root+dx, y_root=press.y_root))
                self.assertEqual(w.drag_active, dx > 3)
            now = 100.25
            w._on_release(SimpleNamespace(x_root=press.x_root+75, y_root=press.y_root))
        self.assertIsNotNone(w.pet_toss)
        self.assertGreater(w.pet_toss.body.velocity.x, 0)

    def test_a_fast_release_can_still_supply_the_only_drag_sample(self):
        w = self.window
        w.allow_throw = True
        self.root.update()
        press = self.event(112, 150)
        now = 100.
        with patch("time.monotonic", new=lambda: now):
            w._on_press(press)
            now += .1
            w._on_release(SimpleNamespace(x_root=press.x_root-100, y_root=press.y_root))
        self.assertIsNotNone(w.pet_toss)
        self.assertLess(w.pet_toss.body.velocity.x, 0)

    def test_dragging_to_an_equal_scale_display_maps_the_nest_before_saving(self):
        w = self.window
        left = replace(self.region.display("left"), scale=1.)
        w.region = self.region = DesktopRegion((self.region.primary, left))
        w.confine_screen = w.allow_throw = False
        w._place(Point(480, 300))
        self.root.update()
        w._set_nest()
        expected = map_anchor(w.nest_anchor, w.nest_area, left.work)
        with tempfile.TemporaryDirectory() as folder:
            path = w.settings_path = Path(folder)/"settings.json"
            try:
                now = 100.
                with patch("time.monotonic", new=lambda: now):
                    press = self.event(112, 150)
                    w._on_press(press)
                    drop = SimpleNamespace(x_root=-300+112, y_root=240+150)
                    now += .12
                    w._on_drag(drop)
                    now += .12
                    w._on_release(drop)
                    self.root.update_idletasks()
                self.assertEqual(w.display_id, left.id)
                self.assertEqual(w.home_position, Point(-300, 240))
                self.assertEqual(w.nest_display, left.id)
                self.assertEqual(w.nest_area, left.work)
                self.assertEqual(w.nest_anchor, expected)
                contact = ground_anchor(w._nest_target(), w.render_scale, w._client_offset())
                self.assertEqual(contact, expected)
                saved = load_preferences(path)
                self.assertEqual((saved.nest_display, saved.nest_anchor), (left.id, expected))
                self.assertEqual(saved.nest_position, w._nest_target())
                self.assertEqual(saved.position, w.home_position)
            finally:
                w.settings_path = None

    def test_reopening_an_old_cross_screen_save_repairs_the_mismatched_nest_once(self):
        self.window.close()
        left = self.region.display("left")
        old = Point(550, 480)
        expected = map_anchor(old, self.region.primary.work, left.work)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"settings.json"
            save_preferences(path, replace(
                Preferences(), position=Point(-390, 240), preferred_display="left",
                nest_enabled=True, nest_anchor=old, nest_display="main", nest_position=Point(454, 293)))
            for _ in range(2):
                root = self.root = tk.Tk()
                root.withdraw()
                w = self.window = PetWindow(root, ASSETS, settings_path=path, display_provider=display_provider(self))
                try:
                    self.assertEqual(w.display_id, "left")
                    self.assertEqual(w.nest_anchor, expected)
                    self.assertEqual(w.nest_display, "left")
                    self.assertEqual(load_preferences(path).nest_anchor, expected)
                finally:
                    w.close()

    def open_saved_nest(self, path):
        self.window.close()
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = PetWindow(self.root, ASSETS, settings_path=path, display_provider=display_provider(self))
        self.root.deiconify()
        self.root.update_idletasks()
        return self.window

    def check_reconnected_nest(self, *, anchor_saved):
        both = self.region
        left = both.display("left")
        self.region = DesktopRegion((both.primary,))
        old_position = Point(-740, 230)
        old_anchor = ground_anchor(old_position, left.scale)
        expected = map_anchor(old_anchor, left.work, both.primary.work)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            saved = replace(Preferences(), position=Point(300, 280), preferred_display="main",
                            nest_position=old_position, nest_enabled=True, nest_display="left",
                            nest_anchor=old_anchor if anchor_saved else None)
            save_preferences(path, saved)
            w = self.open_saved_nest(path)
            try:
                w._apply_desktop_options(100, "main", True, True)
                pending = load_preferences(path)
                self.assertEqual(pending.nest_display, "left")
                self.assertEqual(pending.nest_anchor, saved.nest_anchor)
                self.assertEqual(pending.nest_position, old_position)
                self.assertTrue(pending.allow_throw)
                self.assertTrue(self.region.contains_window(w._nest_target(), 192, 208))
                self.region = both
                w._refresh_displays(150.)
                self.assertEqual(w.nest_anchor, expected)
                self.assertEqual(w.nest_display, "main")
                self.assertEqual(load_preferences(path).nest_anchor, expected)
                w = self.open_saved_nest(path)
                self.assertEqual((w.nest_display, w.nest_anchor), ("main", expected))
                self.assertTrue(w.allow_throw)
            finally:
                w.close()

    def test_a_missing_monitor_is_not_silently_replaced_when_saving_other_settings(self):
        self.check_reconnected_nest(anchor_saved=True)

    def test_old_nest_without_an_anchor_waits_for_the_source_monitor_scale(self):
        self.check_reconnected_nest(anchor_saved=False)

    def check_missing_legacy_nest(self, *, save_display):
        both = self.region
        original = Point(-740, 230)
        left = both.display("left")
        expected = map_anchor(ground_anchor(original, left.scale), left.work, both.primary.work)
        self.region = DesktopRegion((both.primary,))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            saved = replace(Preferences(), position=Point(-390, 240), preferred_display="left",
                            nest_position=original, nest_enabled=True, nest_display="left" if save_display else None,
                            bond=Bond(visits=23, pets=7, highfives=4), quiet_mode=True)
            save_preferences(path, saved)
            w = self.open_saved_nest(path)
            try:
                w._apply_desktop_options(140, "main", True, True)
                w = self.open_saved_nest(path)
                pending = load_preferences(path)
                self.assertEqual((pending.nest_display, pending.nest_anchor, pending.nest_position),
                                 ("left", None, original))
                self.assertEqual(pending.size_percent, 140)
                self.assertEqual(pending.nest_source_percent, 100)
                self.region = both
                w._refresh_displays(150.)
                self.assertEqual(w.nest_anchor, expected)
                self.assertEqual(w.nest_display, "main")
                w = self.open_saved_nest(path)
                restored = load_preferences(path)
                self.assertEqual(restored.nest_anchor, expected)
                self.assertIsNone(restored.nest_source_percent)
                self.assertEqual(restored.size_percent, 140)
                self.assertTrue(restored.allow_throw and restored.quiet_mode and restored.nest_enabled)
                self.assertEqual((restored.bond.visits, restored.bond.pets, restored.bond.highfives), (26, 7, 4))
            finally:
                w.close()

    def test_old_nest_with_only_a_position_keeps_the_disconnected_screen_identity(self):
        self.check_missing_legacy_nest(save_display=False)

    def test_resizing_before_a_monitor_returns_preserves_the_legacy_nest_scale(self):
        self.check_missing_legacy_nest(save_display=True)

    def test_an_old_nests_visible_origin_takes_precedence_over_the_pet_screen(self):
        left = self.region.display("left")
        original = Point(-740, 230)
        expected = map_anchor(ground_anchor(original, left.scale), left.work, self.region.primary.work)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, Preferences(position=Point(390, 240), preferred_display="main",
                                               nest_position=original, nest_enabled=False))
            w = self.open_saved_nest(path)
            try:
                saved = load_preferences(path)
                self.assertEqual((saved.nest_display, saved.nest_anchor), ("main", expected))
                self.assertFalse(w.nest_enabled)
                self.assertIsNone(saved.nest_source_percent)
            finally:
                w.close()

    def test_a_replacement_primary_cannot_assume_ownership_of_an_old_nest(self):
        origin = Point(300, 230)
        main = self.region.primary
        self.region = DesktopRegion((main,))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, Preferences(position=Point(330, 330), preferred_display="oldMain",
                                               nest_position=origin, nest_enabled=True))
            w = self.open_saved_nest(path)
            try:
                pending = load_preferences(path)
                self.assertEqual((pending.nest_display, pending.nest_anchor, pending.nest_position),
                                 ("oldMain", None, origin))
                w = self.open_saved_nest(path)
                old = Display("oldMain", Rect(0, 0, 1280, 1000), Rect(0, 0, 1280, 1024), 1.25, True)
                other = Rect(1280, 0, 1707, 1067)
                self.region = DesktopRegion((old, Display("main", other, other)))
                w._refresh_displays(150.)
                expected = map_anchor(ground_anchor(origin, old.scale), old.work, other)
                self.assertEqual(load_preferences(path).nest_anchor, expected)
            finally:
                w.close()

    def test_disabled_legacy_nest_keeps_the_first_known_monitor_dpi(self):
        origin = Point(300, 230)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, Preferences(position=Point(330, 330), preferred_display="main",
                                               nest_position=origin, nest_enabled=False))
            w = self.open_saved_nest(path)
            try:
                self.region = DesktopRegion((replace(self.region.primary, scale=2.),))
                w._refresh_displays(150.)
                saved = load_preferences(path)
                self.assertEqual(saved.nest_anchor, ground_anchor(origin, 1.))
                self.assertFalse(saved.nest_enabled)
            finally:
                w.close()

    def test_legacy_nest_waits_when_the_source_returns_in_an_unrecognized_location(self):
        origin = Point(300, 230)
        main = self.region.primary
        self.region = DesktopRegion((main,))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, Preferences(position=Point(330, 330), preferred_display="oldMain",
                                               nest_position=origin, nest_enabled=True, bond=Bond(pets=9)))
            w = self.open_saved_nest(path)
            try:
                new_area = Rect(main.work.right, 0, 1280, 1000)
                moved = Display("oldMain", new_area, new_area, 1.25)
                self.region = DesktopRegion((main, moved))
                w._refresh_displays(150.)
                w._apply_desktop_options(140, "main", True, True)
                for _ in range(2):
                    saved = load_preferences(path)
                    self.assertEqual((saved.nest_position, saved.nest_display, saved.nest_anchor),
                                     (origin, "oldMain", None))
                    self.assertEqual(saved.nest_source_percent, 100)
                    self.assertTrue(main.work.contains(w._nest_target()))
                    w = self.open_saved_nest(path)
                old_area = Rect(0, 0, 1280, 1000)
                other = Rect(1280, 0, 1707, 1067)
                self.region = DesktopRegion((Display("oldMain", old_area, old_area, 1.25, True),
                                             Display("main", other, other)))
                w._refresh_displays(155.)
                expected = map_anchor(ground_anchor(origin, 1.25), old_area, other)
                restored = load_preferences(path)
                self.assertEqual(restored.nest_anchor, expected)
                self.assertEqual(restored.bond.pets, 9)
                self.assertTrue(restored.allow_throw)
            finally:
                w.close()

    def test_a_known_nest_keeps_its_relative_position_across_a_cold_monitor_rearrangement(self):
        main = self.region.primary
        old_area = Rect(0, 0, 1280, 1000)
        self.region = DesktopRegion((Display("original", old_area, old_area, 1.25, True),))
        origin = Point(300, 230)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, Preferences(position=origin, preferred_display="original"))
            w = self.open_saved_nest(path)
            try:
                w._set_nest()
                anchor = w.nest_anchor
                self.assertEqual(anchor, ground_anchor(origin, 1.25))
                self.assertEqual(load_preferences(path).nest_work_area, old_area)
                self.region = DesktopRegion((main,))
                w = self.open_saved_nest(path)
                self.assertEqual((w.nest_display, w.nest_anchor), ("original", anchor))
                self.assertEqual(load_preferences(path).nest_work_area, old_area)
                self.assertEqual(ground_anchor(w._nest_target(), 1.), map_anchor(anchor, old_area, main.work))
                new_area = Rect(main.work.right, -300, 1500, 1100)
                self.region = DesktopRegion((main, Display("original", new_area, new_area, 1.75)))
                w = self.open_saved_nest(path)
                expected = map_anchor(anchor, old_area, main.work)
                self.assertEqual((w.nest_display, w.nest_anchor), ("main", expected))
                w = self.open_saved_nest(path)
                self.assertEqual(load_preferences(path).nest_anchor, expected)
                self.assertEqual(load_preferences(path).nest_work_area, main.work)
                w._clear_nest()
                self.assertIsNone(load_preferences(path).nest_position)
                self.assertIsNone(load_preferences(path).nest_work_area)
            finally:
                w.close()

    def test_a_known_source_screen_supplies_the_missing_legacy_anchor(self):
        left = self.region.display("left")
        original = Point(-740, 230)
        expected = map_anchor(ground_anchor(original, left.scale), left.work, self.region.primary.work)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, replace(Preferences(), position=Point(300, 280), preferred_display="main",
                                           nest_position=original, nest_display="left", nest_enabled=True))
            w = self.open_saved_nest(path)
            try:
                self.assertEqual((w.nest_display, w.nest_anchor), ("main", expected))
                self.assertEqual(load_preferences(path).nest_anchor, expected)
            finally:
                w.close()

    def test_mapping_an_extreme_but_readable_old_anchor_never_writes_an_unreadable_save(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            save_preferences(path, replace(Preferences(), position=Point(300, 280), preferred_display="main",
                                           nest_position=Point(-740, 230), nest_display="left",
                                           nest_anchor=Point(999999, -1000000), nest_enabled=True))
            w = self.open_saved_nest(path)
            try:
                saved = load_preferences(path)
                self.assertTrue(self.region.primary.work.contains(saved.nest_anchor))
                self.assertEqual(saved.nest_display, "main")
                self.assertEqual(saved.nest_position, w._nest_target())
            finally:
                w.close()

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
