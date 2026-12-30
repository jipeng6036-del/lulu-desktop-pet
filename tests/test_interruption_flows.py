"""Interruptions through the real Tk menu, press, drag and pause handlers."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_orange_relay_window as relay
from lulu_pet.companion import Action, begin, sleep
from lulu_pet.fetch_game import FetchPhase
from lulu_pet.movement import Point
from lulu_pet.pet_state import PetMood


class InterruptionTests(TestCase):
    tearDown = relay.OrangeRelayWindowTests.tearDown

    def setUp(self):
        relay.OrangeRelayWindowTests.setUp(self)
        self.now = self.window._now()
        self.enterContext(patch("time.monotonic", new=lambda: self.now))
        self.window.next_display_check = self.now + 1000
        self.root.update()

    def tick(self, elapsed):
        self.now += elapsed
        self.window._advance_state()
        self.root.after_cancel(self.window.state_job)
        self.window._show_current_frame()
        self.root.update_idletasks()

    def press_body(self):
        w = self.window
        return SimpleNamespace(x_root=w.label.winfo_rootx()+round(112*w.render_scale),
                               y_root=w.label.winfo_rooty()+round(145*w.render_scale))

    def lift_and_release(self, press):
        w = self.window
        moved = SimpleNamespace(x_root=press.x_root-65, y_root=press.y_root-32)
        self.now += .06
        w._on_drag(moved)
        self.assertTrue(w.drag_active)
        for _ in range(46):
            self.now += .05
            w._show_current_frame()
        self.assertEqual(w.animator.dense_token[0], "lift-loop")
        w._on_release(moved)
        self.assertFalse(w.drag_active)
        self.assertIsNone(w.label.grab_current())
        self.assertEqual(w.companion.action, Action.NONE)
        self.assertIsNotNone(w.animator.setdown)
        self.now += .08
        w._show_current_frame()
        self.assertEqual(w.animator.dense_token[0], "land")
        self.tick(1)
        self.assertEqual(w.companion.action, Action.NONE)

    def test_double_click_drag_does_not_resume_tickle_on_landing(self):
        w = self.window
        press = self.press_body()
        w._on_press(press)
        self.now += .06
        w._on_release(press)
        self.now += .1
        w._on_double_click(press)
        self.assertEqual(w.companion.action, Action.TICKLE)
        self.lift_and_release(press)

    def test_lift_takes_over_foreground_actions_and_clears_their_chains(self):
        w = self.window
        for action in (Action.HAT, Action.TICKLE, Action.FULL, Action.BELLY_GUARD, Action.NOD):
            with self.subTest(action=action):
                w.companion = begin(w.companion, action, self.now)
                self.now += .3
                w._show_current_frame()
                press = self.press_body()
                w._on_press(press)
                self.lift_and_release(press)
                self.assertEqual(w.companion.after, ())

    def test_exit_after_extended_play_never_counts_the_round_as_neglect(self):
        w = self.window
        for mode in ("fetch", "roll", "pass", "rhythm", "basket"):
            with self.subTest(mode=mode):
                w._start_fetch(mode)
                for _ in range(45):
                    if not w.pending_fetch:
                        break
                    self.tick(.05)
                self.assertTrue(w.game_busy)
                self.now += 310
                w._on_close(None)
                self.assertFalse(w.game_busy)
                self.tick(.1)
                self.assertEqual(w.state.mood, PetMood.IDLE)
                self.assertAlmostEqual(w.state.last_interaction_at, self.now-.1)
                self.assertGreater(w.companion.next_habit_at, self.now)
                self.assertGreater(w.work_buddy.next_action_at, self.now)
                self.assertFalse(w.closed)

    def pause(self, value):
        self.window.paused_var.set(value)
        self.window._toggle_paused()
        self.root.update_idletasks()

    def test_pause_cancels_pending_basket_instead_of_leaving_the_card_behind(self):
        w = self.window
        w.companion = sleep(w.companion, self.now)
        w._start_fetch("basket")
        self.assertTrue(w.pending_fetch)
        card = w.game_card.window
        self.pause(True)
        self.assertFalse(w.pending_fetch)
        self.assertFalse(card.winfo_exists())
        self.assertIsNone(w.game_card)
        self.now += 4
        self.pause(False)
        self.tick(5)
        self.assertFalse(w.game_busy)

    def test_pausing_rhythm_drops_the_displayed_palm_with_its_controls(self):
        w = self.window
        w._start_fetch("rhythm")
        self.tick(.5)
        self.assertIsNotNone(w.rhythm_game)
        self.assertIn("highfive", str(w.animator.dense_token))
        self.pause(True)
        self.assertIsNone(w.rhythm_game)
        self.assertIsNone(w.game_card)
        self.assertNotIn("highfive", str(w.animator.dense_token))
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertIn(w.source_frame, w.frames["idle"])

    def test_pause_during_manual_chase_does_not_strand_lulu(self):
        w = self.window
        w._chase_from_menu()
        origin = w.chase_origin
        self.assertIsNotNone(origin)
        self.assertEqual(w.state.mood, PetMood.CHASE)
        w._place(Point(origin.x-150, origin.y))
        self.root.update_idletasks()
        self.pause(True)
        self.now += 6
        self.pause(False)
        self.assertIsNone(w.chase_origin)
        self.assertEqual(w.return_target, origin)
        self.assertTrue(w.ambient_motion.returning_home)
        self.assertFalse(w.nap_after_return)

    def _interrupt_roll_with_quiet(self, phase):
        w = self.window
        w._start_fetch("roll")
        game = w.fetch_game
        home = w.home_position
        w.last_motion_at = self.now
        for _ in range(500):
            self.now += 1/30
            w._tick_motion()
            self.root.update_idletasks()
            if game.phase == phase and abs(w.root.winfo_x()-game.origin.x) > 60:
                break
        self.assertEqual(game.phase, phase)
        self.assertGreater(abs(w.root.winfo_x()-game.origin.x), 60)
        w.quiet_var.set(True)
        w._toggle_quiet()
        self.assertTrue(w.state.quiet_mode)
        self.assertIsNone(w.fetch_game)
        self.assertFalse(w.toy_window.visible)
        self.assertEqual(w.return_target, game.origin)
        self.assertTrue(w.ambient_motion.returning_home)
        self.assertEqual(w.home_position, home)
        self.assertFalse(w.nap_after_return)
        self.assertEqual(w.bond.games, 0)
        return game.origin

    def _check_quiet_return(self, phase):
        w = self.window
        origin = self._interrupt_roll_with_quiet(phase)
        self.assertNotEqual(Point(w.root.winfo_x(), w.root.winfo_y()), origin)
        for _ in range(210):
            self.now += 1/30
            w._tick_motion()
            self.root.update_idletasks()
            if w.return_target is None:
                break
        self.assertIsNone(w.return_target)
        self.assertFalse(w.ambient_motion.returning_home)
        self.assertEqual(Point(w.root.winfo_x(), w.root.winfo_y()), origin)
        self.assertEqual(w.bond.games, 0)

    def test_switch_to_quiet_while_chasing_the_orange_walks_home(self):
        self._check_quiet_return(FetchPhase.CHASE)

    def test_switch_to_quiet_while_picking_up_walks_home(self):
        self._check_quiet_return(FetchPhase.PICKUP)

    def test_switch_to_quiet_while_carrying_walks_home(self):
        self._check_quiet_return(FetchPhase.CARRY)

    def test_quiet_return_uses_the_walking_pose_and_yields_to_a_real_drag(self):
        w = self.window
        origin = self._interrupt_roll_with_quiet(FetchPhase.PICKUP)
        strides = []
        for _ in range(12):
            self.now += 1/30
            w._tick_motion()
            w._show_current_frame()
            self.root.update_idletasks()
            strides.append(w.ambient_motion.stride)
        self.assertGreater(max(strides), .1)
        press = self.press_body()
        w._on_press(press)
        self.lift_and_release(press)
        self.assertIsNone(w.return_target)
        self.assertNotEqual(w.home_position, origin)
        self.assertEqual(w.bond.games, 0)

    def test_quiet_during_pointer_chase_keeps_a_single_trip_back(self):
        w = self.window
        w._chase_from_menu()
        origin = w.chase_origin
        self.assertIsNotNone(origin)
        w._place(Point(origin.x-120, origin.y))
        self.root.update_idletasks()
        for enabled in (True, False):
            w.quiet_var.set(enabled)
            w._toggle_quiet()
            self.assertEqual(w.return_target, origin)
            self.assertIsNone(w.chase_origin)
            self.assertFalse(w.nap_after_return)
            self.assertTrue(w.ambient_motion.returning_home)

    def test_all_games_reflect_busy_or_feeding_state_in_the_menu(self):
        w = self.window
        menu = w.games_menu
        w._start_fetch("fetch")
        w._sync_games_menu()
        self.assertEqual([menu.entrycget(i, "state") for i in range(6)],
                         ["disabled", "normal", "normal", "normal", "disabled", "disabled"])
        w._cancel_fetch(restore=False)
        w._start_fetch("rhythm")
        w._sync_games_menu()
        self.assertIn("进行中", menu.entrycget(5, "label"))
        self.assertTrue(all(menu.entrycget(i, "state") == "disabled" for i in range(6)))
        w._cancel_fetch(restore=False)
        w.companion = begin(w.companion, Action.FEED, self.now)
        w._sync_games_menu()
        self.assertTrue(all(menu.entrycget(i, "state") == "disabled" for i in range(6)))

    def test_preparing_rhythm_cannot_be_silently_replaced_by_precision(self):
        w = self.window
        w.companion = sleep(w.companion, self.now)
        w._start_fetch("rhythm")
        w._sync_games_menu()
        self.assertIn("准备中", w.games_menu.entrycget(5, "label"))
        self.assertEqual(w.games_menu.entrycget(4, "state"), "disabled")
        w._start_fetch("precision")
        self.assertEqual(w.pending_fetch_mode, "rhythm")

    def test_gift_command_takes_over_a_normal_orange_game(self):
        w = self.window
        w._start_fetch("fetch")
        self.assertIsNotNone(w.fetch_game)
        w._start_gift_story()
        self.assertIsNone(w.fetch_game)
        self.assertEqual(w.companion.action, Action.GIFT_INVITE)
        self.assertFalse(w.toy_window.window.winfo_viewable())

    def test_paused_game_cancel_does_not_defer_lift_for_the_pause_duration(self):
        w = self.window
        w._start_fetch("fetch")
        self.pause(True)
        self.now += 30
        w._on_close(None)
        self.assertFalse(w.game_busy)
        self.assertTrue(w.state.paused)
        self.pause(False)
        self.assertLessEqual(w.animator.exit_finishes_at, self.now+.01)
        self.assertLessEqual(w.companion.started_at, self.now+.01)
        press = self.press_body()
        w._on_press(press)
        self.lift_and_release(press)

    def test_switching_game_during_pause_does_not_queue_a_stale_idle_paint(self):
        w = self.window
        w._start_fetch("roll")
        self.pause(True)
        self.now += 12
        paints = []
        render = w._show_current_frame
        def record():
            paints.append((w.state.paused, w.fetch_game is not None))
            render()
        with patch.object(w, "_show_current_frame", new=record):
            w._start_fetch("basket")
        self.assertNotIn((True, False), paints)
        self.assertFalse(w.state.paused)
        self.assertLessEqual(w.animator.exit_finishes_at, self.now+1)

    def test_pause_preserves_the_exact_wake_frame_when_only_a_request_was_cancelled(self):
        w = self.window
        w.companion = sleep(w.companion, self.now)
        self.now += 1.8
        w._show_current_frame()
        w._start_fetch("basket")
        self.now += .18
        w._show_current_frame()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertTrue(w.pending_fetch)
        token = w.animator.dense_token
        original = w.display_frame
        self.pause(True)
        self.assertFalse(w.pending_fetch)
        self.assertIs(w.display_frame, original)
        self.assertEqual(w.animator.dense_token, token)
        self.assertEqual(w.companion.action, Action.WAKE)

    def test_pause_during_nonwake_preparation_clears_the_happy_reaction(self):
        w = self.window
        w._highfive_from_menu()
        for _ in range(9):
            self.now += .05
            w._show_current_frame()
        w._start_fetch("basket")
        self.assertTrue(w.pending_fetch)
        self.assertEqual(w.companion.action, Action.NONE)
        self.pause(True)
        self.assertFalse(w.pending_fetch)
        self.assertEqual(w.state.mood, PetMood.IDLE)
        self.assertIn(w.source_frame, w.frames["idle"])

    def test_waking_to_eat_reserves_the_meal_until_it_finishes(self):
        w = self.window
        w.companion = sleep(w.companion, self.now)
        w._feed_from_menu()
        self.assertEqual(w.companion.action, Action.WAKE)
        self.assertEqual(w.companion.wake_into, Action.FEED)
        w._sync_games_menu()
        w._sync_interaction_menu()
        self.assertEqual(w.interaction_menu.entrycget(w.gift_menu_index, "state"), "disabled")
        self.assertTrue(all(w.games_menu.entrycget(i, "state") == "disabled" for i in range(6)))
        for mode in ("fetch", "roll", "pass", "basket", "precision", "rhythm"):
            w._start_fetch(mode)
            self.assertFalse(w.pending_fetch)
        w._start_gift_story()
        self.assertEqual(w.companion.wake_into, Action.FEED)
        self.tick(2)
        self.assertEqual(w.companion.action, Action.FEED)

    def test_wake_to_meal_survives_menu_gestures_and_mode_edits(self):
        w = self.window
        w.companion = sleep(w.companion, self.now)
        w._feed_from_menu()
        first = w.companion
        self.assertTrue(first.meal_in_progress)
        for command in (w._pat_from_menu, w._highfive_from_menu, w._balance_from_menu, w._hat_from_menu,
                        w._rest_from_menu, w._start_cup_story, w._start_gift_story,
                        lambda: w._play_from_menu(Action.DANCE), lambda: w._play_from_menu(Action.TICKLE)):
            with self.subTest(command=command):
                w.companion = first
                command()
                self.assertTrue(w.companion.meal_in_progress)
        w.companion = first
        w.brush_var.set(True)
        w._toggle_brush()
        self.assertIsNone(w.brush)
        for variable, fn in ((w.quiet_var, w._toggle_quiet),(w.work_var, w._toggle_work)):
            w.companion = first
            variable.set(True)
            fn()
            self.assertTrue(w.companion.meal_in_progress)

    def test_fast_toss_during_wake_to_meal_lands_without_dropping_food(self):
        w = self.window
        w.allow_throw = True
        w.companion = sleep(w.companion, self.now)
        w._feed_from_menu()
        p = self.press_body()
        w._on_press(p)
        self.now += .09
        q = SimpleNamespace(x_root=p.x_root-150, y_root=p.y_root-40)
        w._on_drag(q)
        self.assertTrue(w.drag_active)
        self.assertEqual(w.companion.wake_into, Action.FEED)
        self.now += .02
        w._on_release(q)
        self.assertIsNone(w.pet_toss)
        self.assertTrue(w.companion.meal_in_progress)
        self.tick(2)
        self.assertEqual(w.companion.action, Action.FEED)

    def test_paused_toy_is_retired_before_settings_or_passthrough(self):
        from unittest.mock import Mock
        w = self.window
        w.tray = Mock(ready=True)
        w.tray.drain.return_value = []
        for mode in ("settings", "observation"):
            with self.subTest(mode=mode):
                w._start_fetch("fetch")
                self.root.update_idletasks()
                self.assertTrue(w.game_busy)
                self.pause(True)
                self.assertTrue(w.toy_window.visible)
                frozen = w.paused_at
                if mode == "settings":
                    w._open_settings()
                else:
                    w._set_observation(True)
                self.root.update()
                self.assertFalse(w.game_busy)
                self.assertFalse(w.toy_window.visible)
                self.assertIsNone(w.game_card)
                self.assertFalse(w._grab_toy(Point(0,0)))
                self.assertTrue(w.state.paused)
                self.assertEqual(w.paused_at, frozen)
                if mode == "settings":
                    w.settings_window.close()
                else:
                    self.assertTrue(w.observation)
                    w._set_observation(False)
                self.pause(False)
