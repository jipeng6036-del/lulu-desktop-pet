from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

from lulu_pet.displays import Rect
from lulu_pet.life_reminders import KINDS, ReminderOptions
from lulu_pet.reminder_surface import PAPER
from lulu_pet.reminder_window import ReminderWindow, reminder_label
from lulu_pet.reminder_panel import ReminderPanel


ASSETS = Path(__file__).resolve().parents[1]/"assets/lulu"


class ReminderUiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.scaling = self.root.tk.call("tk", "scaling")
        self.root.geometry("192x208+200+200")
        self.root.update_idletasks()
        self.area = Rect(0, 0, 1200, 800)

    def tearDown(self):
        self.root.tk.call("tk", "scaling", self.scaling)
        self.root.update_idletasks()
        self.root.destroy()

    def test_combined_prompt_responses_are_per_row_and_token_bound(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response)
        prompt.show(("water", "toilet", "rest"), 1, self.area, False)
        prompt.buttons["water", "done"].invoke()
        response.assert_called_once_with("water", "done", 1)
        prompt.show(("toilet", "rest"), 1, self.area, True)
        self.assertNotIn(("water", "done"), prompt.buttons)
        self.assertIn("起身", prompt.labels["toilet"].cget("text"))
        prompt.buttons["rest", "later"].invoke()
        self.assertEqual(response.call_args.args, ("rest", "later", 1))
        self.assertTrue(prompt.visible)
        prompt.hide()
        self.assertFalse(prompt.visible)
        prompt.close()

    def assert_in_canvas(self, prompt, widget):
        canvas = prompt.canvas
        self.assertGreaterEqual(widget.winfo_rooty(), canvas.winfo_rooty())
        self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                             canvas.winfo_rooty()+canvas.winfo_height())
        self.assertGreaterEqual(widget.winfo_rootx(), canvas.winfo_rootx())
        self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                             canvas.winfo_rootx()+canvas.winfo_width())

    def test_inline_pair_can_fit_both_rows_without_smaller_text_or_controls(self):
        self.root.tk.call("tk", "scaling", 1.965*96/72)
        kinds = ("water", "meal")
        for standard in (False, True):
            with self.subTest(standard=standard), closing(
                    ReminderWindow(self.root, Mock(), standard=standard, asset_root=ASSETS)) as prompt:
                prompt.show(kinds, 2, Rect(0, 0, 1600, 1800))
                self.root.update()

                def controls():
                    return [(widget.winfo_reqwidth(), widget.winfo_reqheight()) for kind in kinds
                            for widget in (prompt.labels[kind], prompt.titles[kind], prompt.buttons[kind, "done"],
                                           prompt.buttons[kind, "skip"], prompt.snooze_buttons[kind])]

                original = controls()
                large_art = prompt.illustrations["water"].height()
                original_height = prompt.frame.winfo_reqheight()
                gutters = original_height-sum(card.winfo_reqheight() for card in prompt.cards.values())
                # Scaling the Tk text doesn't change the native title bar.
                # Allow eight logical pixels of padding around actual text.
                chrome = sum(prompt.frame_padding)+2*prompt.rim
                content = max(w.winfo_reqheight() for k in kinds
                              for w in (prompt.labels[k].master, prompt.buttons[k, "done"].master))
                short = Rect(0, 0, 1600, round((chrome+gutters+2*(content+32))/.42))
                prompt.show(kinds, 2, short)
                self.root.update()
                self.assertFalse(prompt.scrollbar.winfo_ismapped())
                self.assertLessEqual(prompt.window.winfo_height()+sum(prompt.frame_padding), round(short.height*.42))
                self.assertEqual(controls(), original)
                for kind in kinds:
                    self.assert_in_canvas(prompt, prompt.cards[kind])
                    self.assert_in_canvas(prompt, prompt.illustration_widgets[kind])
                    self.assert_in_canvas(prompt, prompt.buttons[kind, "skip"])
                    self.assertGreaterEqual(prompt.illustrations[kind].height(),
                                            min(large_art, prompt.labels[kind].master.winfo_reqheight()))
                small_art = prompt.illustrations["water"].height()
                self.assertLess(prompt.frame.winfo_reqheight(), original_height)
                before_x = [prompt.snooze_buttons[k].winfo_rootx() for k in kinds]
                prompt.snooze_buttons["meal"].invoke()
                self.root.update()
                self.assertEqual([prompt.snooze_buttons[k].winfo_rootx() for k in kinds], before_x)
                for option in ("later5", "later", "later15"):
                    self.assert_in_canvas(prompt, prompt.buttons["meal", option])
                self.assertEqual(prompt.illustrations["water"].height(), small_art)
                prompt.snooze_buttons["meal"].invoke()
                self.root.update()
                self.assertEqual(prompt.canvas.yview(), (0., 1.))
                self.assert_in_canvas(prompt, prompt.cards["meal"])
                prompt.show(kinds, 2, Rect(0, 0, 1600, 1800))
                self.root.update()
                self.assertEqual(prompt.illustrations["water"].height(), large_art)

    def test_short_work_area_preserves_readability_and_reveals_first_rows_snooze_choices(self):
        self.root.tk.call("tk", "scaling", 2*96/72)
        for standard in (False, True):
            with self.subTest(standard=standard), closing(
                    ReminderWindow(self.root, Mock(), standard=standard, asset_root=ASSETS)) as prompt:
                kinds = ("water", "meal")
                prompt.show(kinds, 1, Rect(0, 0, 450, 560))
                self.root.update()
                height = sum(prompt.frame_padding)+2*prompt.rim+prompt.cards["water"].winfo_reqheight()+16
                prompt.show(kinds, 1, Rect(0, 0, 450, height))
                self.root.update()
                self.assertTrue(prompt.scrollbar.winfo_ismapped())
                self.assert_in_canvas(prompt, prompt.snooze_buttons["water"])
                prompt.snooze_buttons["water"].invoke()
                self.root.update()
                self.assertLessEqual(prompt.window.winfo_height()+sum(prompt.frame_padding), height)
                for option in ("later5", "later", "later15"):
                    self.assert_in_canvas(prompt, prompt.buttons["water", option])
                prompt.snooze_buttons["water"].invoke()
                self.root.update()
                self.assert_in_canvas(prompt, prompt.snooze_buttons["water"])
                self.assertEqual(prompt.canvas.yview()[0], 0)

    def combined(self, standard=True, kinds=("water", "toilet", "rest"), area=None):
        pending = list(kinds)
        choices = []

        def respond(kind, response, token):
            choices.append((kind, response))
            pending.remove(kind)
            prompt.show(tuple(pending), token, area or self.area)

        prompt = ReminderWindow(self.root, respond, standard=standard)
        prompt.show(kinds, 7, area or self.area)
        self.root.update()
        return prompt, choices

    def test_held_return_only_skips_one_row_and_keeps_skip_focused(self):
        prompt, choices = self.combined()
        try:
            prompt.buttons["water", "skip"].focus_force()
            self.root.update()
            for _ in range(3):
                self.root.focus_get().event_generate("<KeyPress-Return>")
                self.root.update()
            self.assertEqual(choices, [("water", "skip")])
            self.assertIs(self.root.focus_get(), prompt.buttons["toilet", "skip"])
            self.root.focus_get().event_generate("<KeyRelease-Return>")
            self.root.focus_get().event_generate("<KeyPress-Return>")
            self.root.update()
            self.assertEqual(choices, [("water", "skip"), ("toilet", "skip")])
        finally:
            prompt.close()

    def test_space_keeps_the_next_action_in_view_near_the_end_of_the_list(self):
        prompt, choices = self.combined(kinds=KINDS, area=Rect(0, 0, 470, 360))
        try:
            focused = prompt.buttons[KINDS[-2], "done"]
            focused.focus_force()
            self.root.update()
            focused.event_generate("<KeyPress-space>")
            focused.event_generate("<KeyRelease-space>")
            self.root.update()
            self.assertEqual(choices, [(KINDS[-2], "done")])
            next_button = prompt.buttons[KINDS[-1], "done"]
            self.assertIs(self.root.focus_get(), next_button)
            self.assert_in_canvas(prompt, next_button)
            next_button.event_generate("<KeyPress-space>")
            next_button.event_generate("<KeyRelease-space>")
            self.root.update()
            self.assertIs(self.root.focus_get(), prompt.buttons[KINDS[-3], "done"])
        finally:
            prompt.close()

    def test_after_snoozing_the_next_row_keeps_its_snooze_button_focused(self):
        prompt, choices = self.combined()
        try:
            prompt.snooze_buttons["water"].invoke()
            amount = prompt.buttons["water", "later5"]
            amount.focus_force()
            self.root.update()
            amount.event_generate("<Return>")
            self.root.update()
            self.assertEqual(choices, [("water", "later5")])
            trigger = prompt.snooze_buttons["toilet"]
            self.assertIs(self.root.focus_get(), trigger)
            trigger.event_generate("<Return>")
            self.assertIsNone(prompt.open_snooze)
            trigger.event_generate("<KeyRelease-Return>")
            trigger.event_generate("<Return>")
            self.assertEqual(prompt.open_snooze, "toilet")
            self.assertEqual(len(choices), 1)
        finally:
            prompt.close()

    def test_focus_leaving_the_window_clears_a_missing_key_release(self):
        prompt, choices = self.combined()
        try:
            first = prompt.buttons["water", "done"]
            first.focus_force()
            self.root.update()
            first.event_generate("<Return>")
            self.root.update()
            self.root.focus_force()
            self.root.update()
            next_button = prompt.buttons["toilet", "skip"]
            next_button.focus_force()
            self.root.update()
            next_button.event_generate("<Return>")
            self.assertEqual(choices, [("water", "done"), ("toilet", "skip")])
        finally:
            prompt.close()

    def test_escape_recovers_after_key_up_went_to_a_different_application(self):
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 focus queue")
        from ctypes import WinDLL, wintypes

        set_focus = WinDLL("user32", use_last_error=True).SetFocus
        set_focus.argtypes = [wintypes.HWND]
        set_focus.restype = wintypes.HWND
        prompt, choices = self.combined()
        try:
            trigger = prompt.snooze_buttons["water"]
            trigger.invoke()
            trigger.focus_force()
            self.root.update()
            trigger.event_generate("<Escape>")
            self.root.update()
            self.assertIsNone(prompt.open_snooze)
            # Clear only this thread's current focus. A second Tk interpreter
            # on the same thread may not deliver WM_KILLFOCUS to the first.
            self.assertIs(self.root.focus_get(), trigger)
            self.assertTrue(set_focus(None))
            self.root.update()
            self.assertIsNone(prompt.window.focus_get())
            trigger.focus_force()
            self.root.update()
            trigger.event_generate("<Escape>")
            self.assertEqual([value for _, value in choices], ["skip", "skip", "skip"])
        finally:
            prompt.close()

    def test_double_click_cannot_answer_the_next_row_in_the_same_place(self):
        for standard in (True, False):
            with self.subTest(standard=standard):
                prompt, choices = self.combined(standard=standard)
                try:
                    def click(kind, at, root_x=540):
                        item = prompt.buttons[kind, "done"]
                        for event, time in (("<ButtonPress-1>", at), ("<ButtonRelease-1>", at+15)):
                            item.event_generate(event, time=time, x=10, y=10, rootx=root_x, rooty=230)
                        self.root.update()

                    click("water", 100)
                    click("toilet", 180, 541)
                    self.assertEqual(choices, [("water", "done")])
                    click("toilet", 250, 565)
                    self.assertEqual(choices[-1], ("toilet", "done"))
                    click("rest", 1000, 565)
                    self.assertEqual(choices[-1], ("rest", "done"))
                finally:
                    prompt.close()

    def test_double_click_on_snooze_cannot_select_a_different_action_that_moved_under_it(self):
        for standard in (False, True):
            with self.subTest(standard=standard):
                prompt, choices = self.combined(standard=standard, kinds=("water", "meal"))
                with closing(prompt):
                    def click(widget, at, x):
                        for event, time in (("<ButtonPress-1>", at), ("<ButtonRelease-1>", at+15)):
                            widget.event_generate(event, time=time, x=12, y=12, rootx=x, rooty=140)
                        self.root.update()

                    click(prompt.snooze_buttons["water"], 100, 540)
                    self.assertEqual(prompt.open_snooze, "water")
                    click(prompt.buttons["water", "later"], 250, 540)
                    self.assertEqual(choices, [])
                    self.assertEqual(prompt.open_snooze, "water")
                    click(prompt.buttons["water", "later"], 335, 570)
                    self.assertEqual(choices, [("water", "later")])

    def test_200_percent_decorated_window_shows_first_row_and_scrolls_to_focused_actions(self):
        self.root.tk.call("tk", "scaling", 2*96/72)
        area = Rect(0, 0, 450, 350)
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True, display_size="large", asset_root=ASSETS)
        prompt.show(KINDS, 8, area, no_snooze=("work_end",))
        self.root.update()
        self.assertTrue(prompt.scrollbar.winfo_ismapped())
        border, caption = prompt.frame_padding
        window = prompt.window
        self.assertLessEqual(window.winfo_x()+window.winfo_width()+2*border, area.right)
        self.assertLessEqual(window.winfo_y()+window.winfo_height()+caption+border, area.bottom)
        self.assertEqual(prompt.canvas.yview()[0], 0)
        self.assert_in_canvas(prompt, prompt.titles["water"])
        self.assert_in_canvas(prompt, prompt.labels["water"])
        for action in ("done", "skip"):
            self.assert_in_canvas(prompt, prompt.buttons["water", action])
        self.assert_in_canvas(prompt, prompt.snooze_buttons["water"])
        for action in ("later5", "later", "later15"):
            self.assertFalse(prompt.buttons["water", action].winfo_viewable())
            self.assertNotIn(("work_end", action), prompt.buttons)
            self.assertIn(("meal", action), prompt.buttons)
        self.assertNotIn("work_end", prompt.snooze_buttons)
        prompt.snooze_buttons["water"].invoke()
        self.root.update()
        for action in ("later5", "later", "later15"):
            self.assert_in_canvas(prompt, prompt.buttons["water", action])
        prompt.snooze_buttons["water"].invoke()

        for kind in KINDS:
            button = prompt.buttons[kind, "done"]
            button.focus_force()
            self.root.update()
            self.assert_in_canvas(prompt, button)
            button.event_generate("<Return>")
            button.event_generate("<KeyRelease-Return>")
        self.assertEqual([call.args for call in response.call_args_list], [(kind, "done", 8) for kind in KINDS])
        position = prompt.canvas.yview()
        prompt.show(KINDS, 8, area, no_snooze=("work_end",))
        self.assertEqual(prompt.canvas.yview(), position)
        prompt.show(KINDS[1:], 8, area, no_snooze=("work_end",))
        self.root.update()
        self.assertEqual(prompt.canvas.yview()[0], 0)
        self.assert_in_canvas(prompt, prompt.snooze_buttons["toilet"])
        prompt.close()

    def test_primary_button_and_snooze_choices_have_distinct_visual_hierarchy(self):
        prompt = ReminderWindow(self.root, Mock())
        prompt.show(("water",), 1, self.area)
        self.root.update_idletasks()
        done = prompt.buttons["water", "done"]
        skip = prompt.buttons["water", "skip"]
        choices = [prompt.buttons["water", action] for action in ("later5", "later", "later15")]
        self.assertEqual(str(done.cget("font")), str(prompt.done_font))
        self.assertEqual(done.role, "primary")
        self.assertEqual(done.cget("background"), PAPER)
        self.assertEqual(done.cget("foreground"), "#ffffff")
        self.assertEqual(skip.cget("background"), skip.master.cget("background"))
        self.assertTrue(all(not button.winfo_viewable() for button in choices))
        prompt.snooze_buttons["water"].invoke()
        self.root.update_idletasks()
        self.assertGreater(done.winfo_height(), choices[0].winfo_height())
        self.assertEqual([button.cget("text") for button in choices], ["5 分钟", "10 分钟", "15 分钟"])
        self.assertEqual(len({button.master for button in choices}), 1)
        self.assertGreater(choices[0].winfo_rooty(), done.winfo_rooty())
        prompt.close()

    def test_size_presets_have_distinct_footprints_and_full_width_banner_inset(self):
        self.root.tk.call("tk", "scaling", 1.5*96/72)
        area = Rect(0, 0, 2560, 1600)
        geometry = {}
        for size in ("compact", "prominent", "large"):
            prompt = ReminderWindow(self.root, Mock(), display_size=size, asset_root=ASSETS)
            prompt.show(("water",), 1, area)
            self.root.update_idletasks()
            window = prompt.window
            header = prompt.titles["water"]
            geometry[size] = (window.winfo_width(), window.winfo_height())
            self.assertAlmostEqual(window.winfo_x()+window.winfo_width()/2, area.width/2, delta=1)
            self.assertGreater(header.winfo_rootx(), prompt.cards["water"].winfo_rootx())
            if size == "large":
                card = prompt.cards["water"]
                left = card.winfo_rootx() - window.winfo_rootx()
                right = window.winfo_width() - left - card.winfo_width()
                self.assertTrue(0 < left < 48 and 0 < right < 48, (left, right))
            prompt.show(KINDS, 2, area)
            self.root.update_idletasks()
            self.assertTrue(prompt.scrollbar.winfo_ismapped())
            self.assert_in_canvas(prompt, prompt.titles["water"])
            self.assert_in_canvas(prompt, prompt.snooze_buttons["water"])
            prompt.close()
        small, middle, large = (geometry[size] for size in ("compact", "prominent", "large"))
        self.assertLess(small[0], middle[0])
        self.assertLess(middle[0], large[0])
        self.assertEqual(large[0], area.width)
        self.assertNotEqual(small[1], middle[1])
        self.assertGreater(large[1], 1.4*max(small[1], middle[1]))

    def test_display_position_presets(self):
        for position in ("center", "top_right", "pet"):
            if position == "pet":
                self.root.geometry("192x208+200+20")
                self.root.update_idletasks()
            prompt = ReminderWindow(self.root, Mock(), display_size="large", display_position=position)
            prompt.show(("water",), 1, self.area)
            self.root.update_idletasks()
            window = prompt.window
            self.assertLess(window.winfo_width(), self.area.width)
            if position == "center":
                self.assertAlmostEqual(window.winfo_x()+window.winfo_width()/2, self.area.width/2, delta=1)
                self.assertAlmostEqual(window.winfo_y()+window.winfo_height()/2, self.area.height/2, delta=1)
            elif position == "top_right":
                self.assertEqual(window.winfo_x()+window.winfo_width(), self.area.right-24)
            else:
                self.assertEqual(window.winfo_y(), self.root.winfo_y()+self.root.winfo_height()+8)
                self.root.geometry("192x208+200+500")
                self.root.update_idletasks()
                prompt.show(("water",), 1, self.area)
                self.root.update_idletasks()
                self.assertEqual(window.winfo_y()+window.winfo_height()+8,self.root.winfo_y())
            prompt.close()

    def test_short_screen_puts_following_reminders_beside_the_pet_even_after_expansion(self):
        self.root.overrideredirect(True)
        for area in (Rect(0, 0, 1280, 480), Rect(-1280, -180, 1280, 480)):
            for x in (area.x, area.right-288):
                with self.subTest(area=area, pet_x=x):
                    self.root.geometry(f"288x312+{x}+{area.y+84}")
                    self.root.update()
                    prompt = ReminderWindow(self.root, Mock(), display_size="compact", display_position="pet")
                    try:
                        prompt.show(("water",), 1, area)
                        for expanded in (False, True):
                            if expanded:
                                prompt.snooze_buttons["water"].invoke()
                            self.root.update()
                            card = prompt.window
                            border, caption = prompt.frame_padding
                            right = card.winfo_x()+card.winfo_width()+2*border
                            bottom = card.winfo_y()+card.winfo_height()+caption+border
                            self.assertGreaterEqual(card.winfo_x(), area.x)
                            self.assertGreaterEqual(card.winfo_y(), area.y)
                            self.assertLessEqual(right, area.right)
                            self.assertLessEqual(bottom, area.bottom)
                            if x == area.x:
                                self.assertGreaterEqual(card.winfo_x(), x+288+8)
                            else:
                                self.assertLessEqual(right+8, x)
                    finally:
                        prompt.close()

    def test_following_card_can_narrow_on_either_side_of_a_centered_pet(self):
        self.root.overrideredirect(True)
        self.root.tk.call("tk", "scaling", 2.)
        for area in (Rect(0, 0, 1280, 480), Rect(-1280, -180, 1280, 480)):
            for standard in (False, True):
                with self.subTest(area=area, standard=standard):
                    pet = Rect(area.x+496, area.y+84, 288, 312)
                    self.root.geometry(f"288x312+{pet.x}+{pet.y}")
                    self.root.update()
                    response = Mock()
                    prompt = ReminderWindow(self.root, response, standard=standard, display_size="prominent",
                                            display_position="pet", asset_root=ASSETS)
                    try:
                        for expanded in (False, True):
                            prompt.show(("water", "rest"), 4, area)
                            if expanded:
                                prompt.snooze_buttons["water"].invoke()
                            self.root.update()
                            card = prompt.window
                            border, caption = prompt.frame_padding
                            outer = Rect(card.winfo_x(), card.winfo_y(), card.winfo_width()+2*border,
                                         card.winfo_height()+border+caption)
                            self.assertEqual(pet.overlap(outer), 0)
                            self.assertEqual(area.overlap(outer), outer.width*outer.height)
                            self.assertTrue(outer.right+8 <= pet.x or outer.x >= pet.right+8)
                            for name in ("done", "skip", "later15") if expanded else ("done", "skip"):
                                button = prompt.buttons["water", name]
                                self.assertTrue(button.winfo_viewable())
                                self.assertEqual(button.winfo_width(), button.winfo_reqwidth())
                                self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),
                                                     prompt.canvas.winfo_rootx()+prompt.canvas.winfo_width())
                        prompt.show(("water", "rest"), 4, area)
                        self.assertEqual(prompt.open_snooze, "water")
                        prompt.buttons["water", "later15"].invoke()
                        response.assert_called_once_with("water", "later15", 4)
                    finally:
                        prompt.close()

    def test_following_card_does_not_switch_sides_when_the_pet_moves_one_pixel(self):
        self.root.overrideredirect(True)
        self.root.tk.call("tk", "scaling", 2.)
        area = Rect(0, 0, 1280, 480)
        prompt = ReminderWindow(self.root, Mock(), asset_root=ASSETS, display_position="pet")
        try:
            for x in (487, 488, 494, 496, 497, 496):
                self.root.geometry(f"288x312+{x}+84")
                self.root.update()
                prompt.show(("water", "rest"), 4, area)
                self.root.update()
                self.assertGreaterEqual(prompt.window.winfo_x(), x+288, x)
            self.root.geometry("288x312+900+84")
            self.root.update()
            prompt.show(("water", "rest"), 4, area)
            self.root.update()
            self.assertLessEqual(prompt.window.winfo_x()+prompt.window.winfo_width(), 900)
        finally:
            prompt.close()

    def test_single_decorated_reminder_needs_no_reserved_scrollbar_on_short_high_dpi_screen(self):
        self.root.overrideredirect(True)
        self.root.tk.call("tk", "scaling", 1.965*96/72)
        self.root.geometry("288x312+496+84")
        self.root.update()
        area = Rect(0, 0, 1280, 480)
        prompt = ReminderWindow(self.root, Mock(), standard=True, asset_root=ASSETS, display_position="pet")
        try:
            prompt.show(("rest",), 4, area)
            prompt.snooze_buttons["rest"].invoke()
            self.root.update()
            card = prompt.window
            edge, caption = prompt.frame_padding
            outer = Rect(card.winfo_x(), card.winfo_y(), card.winfo_width()+2*edge,
                         card.winfo_height()+edge+caption)
            self.assertFalse(prompt.scrollbar.winfo_ismapped())
            self.assertEqual(outer.overlap(Rect(496, 84, 288, 312)), 0)
            self.assert_in_canvas(prompt, prompt.buttons["rest", "later15"])
        finally:
            prompt.close()

    def test_held_snooze_keeps_keyboard_focus_when_following_switches_to_a_narrow_layout(self):
        self.root.overrideredirect(True)
        self.root.tk.call("tk", "scaling", 2.)
        area = Rect(0, 0, 1280, 480)
        self.root.geometry("288x312+0+84")
        self.root.update()
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True, asset_root=ASSETS, display_position="pet")
        try:
            prompt.show(("water", "rest"), 4, area)
            prompt.snooze_buttons["water"].invoke()
            choice = prompt.buttons["water", "later15"]
            choice.focus_force()
            self.root.update()
            choice.event_generate("<KeyPress-space>")
            self.assertTrue(choice.key_down)
            initial = prompt.window.winfo_width()
            self.root.geometry("288x312+496+84")
            self.root.update()
            prompt.show(("water", "rest"), 4, area)
            self.root.update()
            self.assertLess(prompt.window.winfo_width(), initial)
            new_choice = prompt.buttons["water", "later15"]
            self.assertIsNot(new_choice, choice)
            self.assertIs(self.root.focus_get(), new_choice)
            self.assertTrue(new_choice.focused and new_choice.key_down)
            self.assert_in_canvas(prompt, new_choice)
            response.assert_not_called()
            new_choice.event_generate("<KeyRelease-space>")
            self.root.update()
            response.assert_called_once_with("water", "later15", 4)
        finally:
            prompt.close()

    def test_narrow_work_break_wraps_at_the_pause_and_preserves_the_message(self):
        self.root.tk.call("tk", "scaling", 2.)
        prompt = ReminderWindow(self.root, Mock(), asset_root=ASSETS)
        try:
            prompt.show(("rest",), 1, Rect(0, 0, 536, 520))
            self.root.update()
            text = prompt.labels["rest"].cget("text")
            self.assertEqual(text, "先歇一下，\n噜噜在这里等你")
            self.assertEqual(text.replace("\n", ""), reminder_label("rest"))
            self.assert_in_canvas(prompt, prompt.labels["rest"])
        finally:
            prompt.close()

    def test_dense_snooze_buttons_stay_inside_the_rounded_tray_fill(self):
        from PIL import ImageColor, ImageTk
        self.root.tk.call("tk", "scaling", 1.965*96/72)
        prompt = ReminderWindow(self.root, Mock(), asset_root=ASSETS)
        try:
            prompt.show(("toilet",), 1, Rect(0, 0, 536, 480))
            prompt.snooze_buttons["toilet"].invoke()
            self.root.update()
            row, _ = prompt.snooze_rows["toilet"]
            background = ImageTk.getimage(row.photo)
            color = ImageColor.getrgb(row.fill)
            for action in ("later5", "later15"):
                button = prompt.buttons["toilet", action]
                self.assert_in_canvas(prompt, button)
                for x in (button.winfo_x(), button.winfo_x()+button.winfo_width()-1):
                    for y in (button.winfo_y(), button.winfo_y()+button.winfo_height()-1):
                        actual = background.getpixel((x, y))[:3]
                        self.assertLessEqual(max(abs(p-q) for p, q in zip(actual, color)), 2)
        finally:
            prompt.close()

    def test_kind_headers_have_distinct_text_and_colors(self):
        prompt = ReminderWindow(self.root, Mock())
        prompt.show(("water", "toilet", "rest"), 1, self.area)
        expected = {"water": ("喝水时间", "#166259"), "toilet": ("起身一下", "#8b4c27"),
                    "rest": ("工作休息", "#634797")}
        for kind, (title, accent) in expected.items():
            header = prompt.titles[kind]
            self.assertEqual(header.cget("background"), PAPER)
            self.assertEqual(header.cget("text"), title)
            self.assertEqual(header.cget("foreground"), accent)
        prompt.close()

    def test_kind_illustrations_use_existing_clips_and_fall_back_to_text(self):
        prompt = ReminderWindow(self.root, Mock(), asset_root=ASSETS)
        prompt.show(("water", "toilet", "rest"), 1, self.area)
        self.assertEqual(set(prompt.illustration_widgets), {"water", "toilet", "rest"})
        for kind in ("water", "toilet", "rest"):
            self.assertGreater(prompt.illustrations[kind].width(), 0)
            self.assertGreater(prompt.illustrations[kind].height(), 0)
            self.assertEqual(prompt.illustration_widgets[kind].cget("background"), PAPER)
        prompt.close()
        fallback = ReminderWindow(self.root, Mock())
        fallback.show(("water",), 1, self.area)
        self.assertEqual(fallback.illustration_widgets, {})
        fallback.close()
        compact = ReminderWindow(self.root, Mock(), display_size="compact", asset_root=ASSETS)
        compact.show(("meal",), 1, self.area)
        self.root.update_idletasks()
        self.assertIn("meal", compact.illustration_widgets)
        self.assert_in_canvas(compact, compact.labels["meal"])
        self.assert_in_canvas(compact, compact.snooze_buttons["meal"])
        compact.close()

    def test_snooze_expansion_is_local_and_clears_on_row_round_or_hide(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        kinds = ("water", "toilet")
        prompt.show(kinds, 1, self.area)
        prompt.snooze_buttons["water"].invoke()
        prompt.show(kinds, 1, self.area)
        self.assertEqual(prompt.open_snooze, "water")
        prompt.snooze_buttons["toilet"].invoke()
        self.assertEqual(prompt.open_snooze, "toilet")
        prompt.show(("toilet",), 1, self.area)
        self.assertIsNone(prompt.open_snooze)
        prompt.snooze_buttons["toilet"].invoke()
        prompt.show(("toilet",), 2, self.area)
        self.assertIsNone(prompt.open_snooze)
        prompt.snooze_buttons["toilet"].invoke()
        keep = prompt.buttons["toilet", "later15"]
        prompt.hide()
        keep.invoke()
        response.assert_not_called()
        prompt.show(("toilet",), 2, self.area)
        self.assertFalse(keep.winfo_viewable())
        prompt.close()

    def test_standard_escape_cancels_snooze_and_returns_focus_before_dismiss(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        prompt.show(("water",), 1, self.area)
        trigger = prompt.snooze_buttons["water"]
        trigger.focus_force()
        self.root.update()
        trigger.event_generate("<Return>")
        choice = prompt.buttons["water", "later5"]
        choice.focus_set()
        self.root.update()
        choice.event_generate("<Escape>")
        self.root.update()
        self.assertEqual(self.root.focus_get(), trigger)
        self.assertIsNone(prompt.open_snooze)
        self.assertTrue(prompt.visible)
        response.assert_not_called()
        trigger.event_generate("<Escape>")
        response.assert_not_called()
        trigger.event_generate("<KeyRelease-Escape>")
        trigger.event_generate("<Escape>")
        response.assert_called_once_with("water", "skip", 1)
        prompt.close()

    def test_midnight_rollover_keeps_valid_choices_and_does_not_redirect_a_space_release(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        kinds = ("water", "meal")
        prompt.show(kinds, 1, self.area)
        prompt.snooze_buttons["meal"].invoke()
        prompt.buttons["meal", "later5"].focus_force()
        self.root.update()
        prompt.show(kinds, 1, self.area, snooze_choices={"meal": ("later5", "later")})
        self.root.update()
        self.assertEqual(prompt.open_snooze, "meal")
        self.assertNotIn(("meal", "later15"), prompt.buttons)
        five = prompt.buttons["meal", "later5"]
        self.assertIs(five, self.root.focus_get())
        self.assertTrue(five.winfo_viewable())
        five.event_generate("<KeyPress-space>")
        prompt.show(kinds, 1, self.area, snooze_choices={"meal": ()})
        self.root.update()
        self.assertIsNone(prompt.open_snooze)
        self.assertNotIn("meal", prompt.snooze_buttons)
        self.assertIn(("water", "later15"), prompt.buttons)
        focus = self.root.focus_get()
        self.assertIs(focus, prompt.buttons["meal", "skip"])
        focus.event_generate("<KeyPress-space>")
        focus.event_generate("<KeyRelease-space>")
        self.root.update()
        response.assert_not_called()
        focus.event_generate("<KeyPress-space>")
        focus.event_generate("<KeyRelease-space>")
        response.assert_called_once_with("meal", "skip", 1)
        prompt.close()

    def test_space_release_still_activates_the_same_valid_choice_after_row_rebuild(self):
        for kind in ("meal", "water"):
            with self.subTest(kind=kind):
                response = Mock()
                prompt = ReminderWindow(self.root, response, standard=True)
                prompt.show(("water", "meal"), 1, self.area)
                prompt.snooze_buttons[kind].invoke()
                before = prompt.buttons[kind, "later5"]
                before.focus_force()
                self.root.update()
                before.event_generate("<KeyPress-space>")
                prompt.show(("water", "meal"), 1, self.area, snooze_choices={"meal": ("later5",)})
                self.root.update()
                after = prompt.buttons[kind, "later5"]
                self.assertIs(self.root.focus_get(), after)
                after.event_generate("<KeyRelease-space>")
                response.assert_called_once_with(kind, "later5", 1)
                prompt.close()

    def test_a_cancelled_space_is_not_revived_by_focus_return_and_a_cutoff(self):
        for action in ("done", "skip", "later5"):
            with self.subTest(action=action):
                response = Mock()
                prompt = ReminderWindow(self.root, response, standard=True)
                prompt.show(("meal",), 1, self.area)
                if action == "later5":
                    prompt.snooze_buttons["meal"].invoke()
                before = prompt.buttons["meal", action]
                before.focus_force()
                self.root.update()
                before.event_generate("<KeyPress-space>")
                self.assertTrue(before.key_down)
                prompt.snooze_buttons["meal"].focus_set()
                self.root.update()
                before.focus_set()
                self.root.update()
                self.assertFalse(before.key_down)
                prompt.show(("meal",), 1, self.area, snooze_choices={"meal": ("later5",)})
                self.root.update()
                after = prompt.buttons["meal", action]
                self.assertIs(after, self.root.focus_get())
                after.event_generate("<KeyPress-space>")
                after.event_generate("<KeyRelease-space>")
                response.assert_not_called()
                after.event_generate("<KeyPress-space>")
                after.event_generate("<KeyRelease-space>")
                response.assert_called_once_with("meal", action, 1)
                prompt.close()

    def test_a_midnight_cutoff_does_not_collapse_another_rows_snooze_controls(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response)
        kinds = ("water", "work_end")
        prompt.show(kinds, 1, self.area)
        prompt.snooze_buttons["water"].invoke()
        prompt.show(kinds, 1, self.area, snooze_choices={"work_end": ()})
        self.root.update()
        self.assertEqual(prompt.open_snooze, "water")
        self.assertTrue(prompt.buttons["water", "later15"].winfo_viewable())
        prompt.buttons["water", "later15"].invoke()
        response.assert_called_once_with("water", "later15", 1)
        prompt.close()

    def test_pointer_leave_during_keyboard_snooze_does_not_cancel_the_focused_choice(self):
        from types import SimpleNamespace

        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        prompt.show(("water", "meal"), 1, self.area)
        prompt.snooze_buttons["water"].invoke()
        button = prompt.buttons["water", "later5"]
        button.focus_force()
        self.root.update()
        button.event_generate("<KeyPress-space>")
        prompt._mouse_leave(SimpleNamespace(x_root=-1000, y_root=-1000))
        settled = tk.BooleanVar(self.root)
        self.root.after(200, settled.set, True)
        self.root.wait_variable(settled)
        self.assertIs(self.root.focus_get(), button)
        button.event_generate("<KeyRelease-space>")
        response.assert_called_once_with("water", "later5", 1)
        prompt.close()

    def test_hiding_or_closing_a_scrolling_prompt_stops_the_held_scrollbar(self):
        if not self.root.tk.call("info", "commands", "::ttk::CancelRepeat"):
            self.skipTest("Tk theme has no shared repeat timer")

        def repeating():
            return any("ttk::Repeat" in str(self.root.tk.call("after", "info", job)[0])
                       for job in self.root.tk.call("after", "info"))

        for standard, button in ((False, 1), (True, 1), (False, 2), (True, 2)):
            with self.subTest(standard=standard, button=button):
                prompt = ReminderWindow(self.root, Mock(), standard=standard)
                for token in (1, 2):
                    prompt.show(KINDS, token, self.area)
                    self.root.update()
                    bar = prompt.scrollbar
                    self.assertTrue(bar.winfo_viewable())
                    x, y = bar.winfo_width()//2, bar.winfo_height()-8
                    bar.event_generate(f"<ButtonPress-{button}>", x=x, y=y)
                    self.assertTrue(repeating())
                    if token == 1:
                        prompt.hide()
                    else:
                        prompt.close()
                    self.root.update()
                    self.assertFalse(repeating())

    def test_panel_display_presets_are_part_of_validated_options(self):
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, Mock(), Mock(), Mock(), Mock(), self.area)
        panel.display_size.set("大号")
        panel.display_position.set("右上角")
        options, _, _ = panel.values()
        self.assertEqual(options.display_size, "large")
        self.assertEqual(options.display_position, "top_right")
        panel.close()

    def test_panel_can_save_distinct_intervals_and_custom_time_weekdays(self):
        apply = Mock()
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, apply, Mock(), Mock(), Mock(), self.area)
        panel.notebook.select(2)
        for kind, enabled in panel.extra_enabled.items():
            self.assertFalse(enabled.get())
            enabled.set(True)
        panel.extra_minutes["look_far"].set("45")
        panel.extra_minutes["move"].set("55")
        panel.calendar_times["meal"].set("12:30")
        panel.calendar_times["work_end"].set("18:15")
        for kind, variables in panel.calendar_days.items():
            days = (1, 3, 5) if kind == "meal" else (4,)
            for day, variable in enumerate(variables):
                variable.set(day in days)
        panel.apply()
        options, interval, duration = apply.call_args.args
        self.assertEqual((interval, duration), (25, 2))
        self.assertEqual((options.look_far_minutes, options.move_minutes), (45, 55))
        self.assertEqual((options.meal_minute, options.meal_days), (750, (1, 3, 5)))
        self.assertEqual((options.work_end_minute, options.work_end_days), (1095, (4,)))
        panel.calendar_days["work_end"][4].set(False)
        panel.apply()
        apply.assert_called_once()
        self.assertTrue(panel.error.get())
        panel.close()

    def test_panel_uses_larger_controls_and_emphasized_countdowns(self):
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, Mock(), Mock(), Mock(), Mock(), self.area)
        self.assertEqual(panel.body_font.actual("size"), 11)
        self.assertEqual(str(panel.remaining_labels["water"].cget("font")), str(panel.emphasis_font))
        button_style = panel.done_buttons["water"].cget("style")
        self.assertEqual(ttk.Style(panel.window).lookup(button_style, "font"), str(panel.body_font))
        panel.close()

    def test_panel_validates_every_setting_before_callback(self):
        apply = Mock()
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, apply, Mock(), Mock(), Mock(), self.area)
        panel.water_minutes.set("45")
        panel.start.set("25:00")
        panel.apply()
        apply.assert_not_called()
        self.assertTrue(panel.error.get())
        panel.start.set("22:00")
        panel.end.set("06:00")
        panel.schedule.set(True)
        panel.private.set(True)
        panel.apply()
        options, interval, duration = apply.call_args.args
        self.assertEqual(options, replace(ReminderOptions(), water_minutes=45, schedule_enabled=True,
                                         start_minute=1320, end_minute=360, private_toilet=True))
        self.assertEqual((interval, duration), (25, 2))
        self.assertFalse(panel.error.get())

    def test_panel_manual_actions_and_dnd_are_independent_controls(self):
        done, mute, back = Mock(), Mock(), Mock()
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, Mock(), done, mute, back, self.area)
        panel.done_buttons["water"].invoke()
        done.assert_called_once_with("water")
        panel.mute_buttons[30].invoke()
        mute.assert_called_once_with(30)
        panel.update_status("暂时离开", {"water": "30:00", "toilet": "45:00", "rest": "关闭"}, True)
        self.assertEqual(str(panel.done_buttons["rest"].cget("state")), "disabled")
        self.assertEqual(str(panel.done_buttons["water"].cget("state")), "normal")
        panel.back_button.invoke()
        back.assert_called_once_with()

    def test_prompt_keeps_nonactivation_style_after_reopening(self):
        from lulu_pet.window_styles import NOACTIVATE
        from window_test_support import overlay_input_style
        prompt = ReminderWindow(self.root, Mock())
        prompt.show(("water",), 1, self.area)
        self.assertTrue(overlay_input_style(prompt.window) & NOACTIVATE)
        prompt.hide()
        prompt.show(("toilet",), 2, self.area)
        self.assertTrue(overlay_input_style(prompt.window) & NOACTIVATE)
        prompt.close()
        standard = ReminderWindow(self.root, Mock(), standard=True)
        standard.show(("water",), 1, self.area)
        self.assertFalse(overlay_input_style(standard.window) & NOACTIVATE)
        standard.close()

    def test_unchanged_status_does_not_rewrite_tk_variables(self):
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, Mock(), Mock(), Mock(), Mock(), self.area)
        remaining = {"water": "30:00", "toilet": "45:00", "rest": "关闭"}
        panel.update_status("提醒已开启", remaining)
        with patch.object(panel.status, "set") as status, patch.object(panel.remaining["water"], "set") as water:
            panel.update_status("提醒已开启", remaining)
            status.assert_not_called()
            water.assert_not_called()

    def test_standard_window_close_skips_current_rows_with_current_token(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        prompt.show(("water", "toilet"), 7, self.area)
        self.assertFalse(prompt.window.overrideredirect())
        prompt.dismiss()
        self.assertEqual([call.args for call in response.call_args_list],
                         [("water", "skip", 7), ("toilet", "skip", 7)])
        prompt.close()

    def test_standard_escape_matches_close_but_transparent_has_no_keyboard_binding(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        prompt.show(("water", "toilet"), 7, self.area)
        prompt.window.focus_force()
        self.root.update()
        prompt.window.event_generate("<Escape>")
        self.assertEqual([call.args for call in response.call_args_list],
                         [("water", "skip", 7), ("toilet", "skip", 7)])
        self.assertFalse(prompt.visible)
        prompt.close()
        transparent = ReminderWindow(self.root, Mock())
        self.assertEqual(transparent.window.bind("<Escape>"), "")
        transparent.close()

    def test_standard_enter_accepts_first_item_and_snooze_buttons_call_their_preset(self):
        response = Mock()
        prompt = ReminderWindow(self.root, response, standard=True)
        prompt.show(("water", "toilet"), 7, self.area)
        prompt.window.focus_force()
        self.root.update()
        prompt.window.event_generate("<Return>")
        response.assert_called_once_with("water", "done", 7)
        prompt.buttons["toilet", "later5"].invoke()
        prompt.buttons["toilet", "later15"].invoke()
        self.assertEqual(response.call_args_list[1].args, ("toilet", "later5", 7))
        self.assertEqual(response.call_args_list[2].args, ("toilet", "later15", 7))
        prompt.close()
        transparent = ReminderWindow(self.root, Mock())
        self.assertEqual(transparent.window.bind("<Return>"), "")
        transparent.close()

    def test_standard_style_is_an_explicit_validated_option(self):
        self.assertFalse(ReminderOptions().standard_window)
        with self.assertRaises(ValueError):
            ReminderOptions(standard_window=1)
        panel = ReminderPanel(self.root, ReminderOptions(), 25, 2, Mock(), Mock(), Mock(), Mock(), self.area)
        panel.standard.set(True)
        self.assertTrue(panel.values()[0].standard_window)

    def test_standard_window_includes_caption_and_border_when_clamping(self):
        self.root.geometry("192x208+10+0")
        self.root.update_idletasks()
        area = Rect(0, 0, 450, 350)
        prompt = ReminderWindow(self.root, Mock(), standard=True)
        prompt.show(("water", "toilet", "rest"), 1, area)
        self.root.update_idletasks()
        window = prompt.window
        border = max(0, window.winfo_rootx()-window.winfo_x())
        caption = max(0, window.winfo_rooty()-window.winfo_y())
        self.assertLessEqual(window.winfo_x()+window.winfo_width()+2*border, area.right)
        self.assertLessEqual(window.winfo_y()+window.winfo_height()+caption+border, area.bottom)
        geometry = window.geometry()
        prompt.show(("water", "toilet", "rest"), 1, area)
        self.root.update_idletasks()
        self.assertEqual(window.geometry(), geometry)
        prompt.close()
