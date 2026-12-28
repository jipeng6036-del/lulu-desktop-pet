from dataclasses import replace
from pathlib import Path
import tkinter as tk
from unittest import TestCase
from unittest.mock import Mock

from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.reminder_panel import parse_time
from lulu_pet.settings_window import SettingsWindow


def region_for(*names, width=1280, height=680, scale=1.0):
    displays = []
    for i, name in enumerate(names):
        area = Rect(i*width, 0, width, height)
        displays.append(Display(name, area, area, scale, i == 0))
    return DesktopRegion(tuple(displays))


class ClockTextTests(TestCase):
    def test_compact_clock_digits_use_the_last_two_digits_as_minutes(self):
        for text, minutes in ((" 930 ", 570), ("０９３０", 570), ("1845", 1125), ("005", 5),
                              ("0000", 0), ("2359", 1439), ("８：０５", 485), ("9:5", 545)):
            with self.subTest(text=text):
                self.assertEqual(parse_time(text), minutes)
        for text in ("", "45", "2400", "560", "12345", "12.30", "12 30", "12:", "１２：６０"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_time(text)


class CompactSettingsTests(TestCase):
    def test_save_warning_and_monitor_changes_keep_size_presets_visible_and_restore_the_preview(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        scaling = root.tk.call("tk", "scaling")
        self.addCleanup(root.tk.call, "tk", "scaling", scaling)
        root.tk.call("tk", "scaling", 2*96/72)
        root.overrideredirect(True)
        root.geometry("192x208+120+180")
        root.update()
        small = region_for("main", width=450, height=535, scale=2)
        tall = region_for("main", width=450, height=1150, scale=2)
        large = region_for("main", width=2048, height=1400, scale=2)
        s = SettingsWindow(root, small, 100, "main", True, False, Mock(),
                           asset_root=Path(__file__).resolve().parents[1]/"assets/lulu")
        self.addCleanup(s.close)
        page = s.pages["appearance"]
        root.update()
        original = s.size_preview.winfo_height()

        def check():
            root.update()
            for widget in (s.size_preview, s.slider, *s.size_buttons.values()):
                y = widget.winfo_rooty()-page.canvas.winfo_rooty()
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(y+widget.winfo_height(), page.canvas.winfo_height())
            canvas = s.size_preview
            boxes = [canvas.bbox(k) for k in canvas.find_all()]
            self.assertGreaterEqual(boxes[0][0], 0)
            self.assertLessEqual(boxes[0][2], min(box[0] for box in boxes[1:]))
            self.assertLessEqual(boxes[1][3], boxes[2][1])
            self.assertLessEqual(boxes[2][3], canvas.winfo_height())
            self.assertFalse(page.horizontal.winfo_ismapped())

        s.set_save_pending(True, protected=True)
        s.size_var.set(140)
        check()
        restricted = s.size_preview.winfo_height()
        s.update_displays(large, "main")
        check()
        self.assertEqual(s.size_preview.winfo_height(), s.line*7)
        s.update_displays(small, "main")
        check()
        self.assertEqual(s.size_preview.winfo_height(), restricted)
        s.set_save_pending(False)
        check()
        self.assertEqual(s.size_preview.winfo_height(), original)
        s.update_displays(tall, "main")
        check()
        self.assertEqual(s.size_text.get(), "140%")
        s.update_displays(region_for("main", width=450, height=920, scale=2), "main")
        s.revert()
        s.feedback_var.set("")
        root.update()
        width = s.slider.winfo_width()
        s.set_save_pending(True)
        check()
        self.assertEqual(s.slider.winfo_width(), width)
        s.set_save_pending(False)
        s.size_buttons[80].invoke()
        check()
        self.assertEqual(s.slider.winfo_width(), width)

    def test_preview_uses_the_fitted_size_without_replacing_the_requested_percentage(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        scaling = root.tk.call("tk", "scaling")
        self.addCleanup(root.tk.call, "tk", "scaling", scaling)
        root.tk.call("tk", "scaling", 2*96/72)
        root.overrideredirect(True)
        root.geometry("192x208+120+180")
        root.update()
        small = region_for("main", width=450, height=535, scale=2)
        s = SettingsWindow(root, small, 100, "main", True, False, Mock(),
                           asset_root=Path(__file__).resolve().parents[1]/"assets/lulu")
        self.addCleanup(s.close)
        root.update()
        sizes = []
        for percent in (120, 140):
            s.size_buttons[percent].invoke()
            root.update()
            self.assertEqual(s._preview_key[3:5], (434, 470))
            sizes.append(s.preview_image.height())
            canvas = s.size_preview
            lines = [item for item in canvas.find_all() if canvas.type(item) == "text"]
            caption = canvas.itemcget(lines[0], "text")
            self.assertIn(f"{percent}%", caption)
            self.assertIn("113%", caption)
            self.assertLessEqual(canvas.bbox(lines[0])[2], canvas.winfo_width())
        self.assertEqual(*sizes)
        s.update_displays(region_for("main", width=2048, height=1400, scale=2), "main")
        root.update()
        self.assertEqual(s.size_text.get(), "140%")
        self.assertEqual(s._preview_key[3:5], (538, 582))
        self.assertGreater(s.preview_image.height(), sizes[-1])
        self.assertTrue(s.dirty)

    def test_short_appearance_page_keeps_preview_slider_and_all_presets_visible_during_edits(self):
        for scale, width, height in ((2, 450, 535), (1.25, 820, 415), (1, 520, 410)):
            with self.subTest(width=width, scale=scale):
                root = tk.Tk()
                base = root.tk.call("tk", "scaling")
                s = None
                try:
                    root.tk.call("tk", "scaling", scale*96/72)
                    root.overrideredirect(True)
                    root.geometry("192x208+120+180")
                    root.update()
                    area = region_for("main", width=width, height=height, scale=scale)
                    s = SettingsWindow(root, area, 100, "main", True, False, Mock(),
                                       asset_root=Path(__file__).resolve().parents[1]/"assets/lulu")
                    root.update()
                    page = s.pages["appearance"]
                    slider_y = s.slider.winfo_rooty()
                    sizes = []
                    for percent in (100, 60, 140, 80):
                        s.size_buttons[percent].invoke()
                        root.update()
                        self.assertEqual(s.slider.winfo_rooty(), slider_y)
                        self.assertFalse(page.horizontal.winfo_ismapped())
                        for widget in (s.size_preview, s.slider, *s.size_buttons.values()):
                            top = widget.winfo_rooty()-page.canvas.winfo_rooty()
                            self.assertGreaterEqual(top, 0)
                            self.assertLessEqual(top+widget.winfo_height(), page.canvas.winfo_height())
                        preview = s.size_preview
                        lines = [preview.bbox(k) for k in preview.find_all() if preview.type(k) == "text"]
                        self.assertLessEqual(lines[0][3], lines[1][1])
                        self.assertGreaterEqual(lines[0][1], 0)
                        self.assertLessEqual(lines[1][3], preview.winfo_height())
                        sizes.append(s.preview_image.height())
                    self.assertLess(sizes[1], sizes[3])
                    self.assertLess(sizes[3], sizes[0])
                    self.assertLess(sizes[0], sizes[2])
                    s.update_displays(region_for("main", width=2048, height=1400, scale=scale), "main")
                    root.update()
                    self.assertEqual(s.size_preview.winfo_height(), s.line*7)
                    self.assertEqual(s.size_var.get(), 80)
                finally:
                    if s:
                        s.close()
                    root.tk.call("tk", "scaling", base)
                    root.destroy()

    def test_overview_action_reveals_the_whole_name_and_countdown_on_a_short_screen(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        scaling = root.tk.call("tk", "scaling")
        self.addCleanup(root.tk.call, "tk", "scaling", scaling)
        root.tk.call("tk", "scaling", 2*96/72)
        root.overrideredirect(True)
        root.geometry("192x208+200+250")
        root.update()
        region = region_for("main", width=450, height=535, scale=2)
        settings = SettingsWindow(root, region, 100, "main", True, False, Mock(), initial_page="reminders",
                                  on_reminders=Mock(), on_resume_rest=Mock())
        self.addCleanup(settings.close)
        panel = settings.reminders
        page = settings.pages["reminders"]
        remaining = {kind: "49:59 · 约 11:35" for kind in panel.done_buttons}
        panel.update_status("已记录工作休息", remaining)
        root.update()
        self.assertTrue(page.vertical.winfo_ismapped())
        for kind, kwargs in (("rest", {}), ("rest", {"undo_kind": "rest"}), ("rest", {"rest_paused": True}),
                             ("move", {}), ("water", {})):
            with self.subTest(kind=kind, options=kwargs):
                panel.update_status("已记录工作休息", remaining, **kwargs)
                root.update()
                action = panel._row_actions[kind]
                page.canvas.yview_moveto(1 if kind == "water" else 0)
                action.focus_force()
                action.event_generate("<<RevealInput>>")
                root.update()
                self.assertIs(root.focus_get(), action)
                for widget in (action, panel.edit_buttons[kind], panel.remaining_labels[kind]):
                    top = widget.winfo_rooty() - page.canvas.winfo_rooty()
                    self.assertGreaterEqual(top, 0)
                    self.assertLessEqual(top+widget.winfo_height(), page.canvas.winfo_height())

    def test_short_window_reveals_the_wrapped_date_beside_the_focused_time(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        scaling = root.tk.call("tk", "scaling")
        self.addCleanup(root.tk.call, "tk", "scaling", scaling)
        root.tk.call("tk", "scaling", 2*96/72)
        root.overrideredirect(True)
        root.geometry("192x208+200+250")
        root.update()
        region = region_for("main", width=540, height=560, scale=2)
        s = SettingsWindow(root, region, 100, "main", True, False, Mock(), initial_page="reminders",
                           on_reminders=Mock(), calendar_preview=lambda kind, draft: "下周六")
        self.addCleanup(s.close)
        s.window.focus_force()
        p = s.reminders
        canvas = s.pages["reminders"].canvas
        for kind in ("meal", "work_end"):
            p.extra_enabled[kind].set(True)
            p.notebook.select(2)
            root.update()
            canvas.yview_moveto(0)
            p.focus_input(p.calendar_times[kind])
            root.update()
            entry = p.inputs[str(p.calendar_times[kind])][1]
            self.assertIs(s.window.focus_get(), entry)
            self.assertIn("下周六", p.date_hints[kind].cget("text"))
            for widget in (p.date_hints[kind], entry):
                y = widget.winfo_rooty() - canvas.winfo_rooty()
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(y + widget.winfo_height(), canvas.winfo_height())
                self.assertLessEqual(widget.winfo_reqheight(), widget.winfo_height())

    def test_first_visible_window_is_already_sized_and_positioned(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        if root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 can measure the caption while the window is hidden")
        root.overrideredirect(True)
        root.geometry("192x208+910+650")
        root.update()

        def geometry(window):
            return window.winfo_x(), window.winfo_y(), window.winfo_width(), window.winfo_height()

        visible = []
        root.bind_class("Toplevel", "<Map>", lambda event: visible.append(geometry(event.widget)))
        for name, height in (("appearance", 1040), ("reminders", 440)):
            with self.subTest(page=name):
                visible.clear()
                region = region_for("main", width=1280, height=height)
                s = SettingsWindow(root, region, 100, "main", True, False, Mock(), initial_page=name)
                try:
                    root.update()
                    self.assertTrue(visible)
                    self.assertGreater(s.window.winfo_x(), 0)
                    self.assertEqual(visible[0], geometry(s.window))
                    self.assertLessEqual(s.close_button.winfo_rooty()+s.close_button.winfo_height(), height)
                finally:
                    s.close()
                    root.update()

    def test_portrait_and_high_scale_layouts_keep_fields_and_errors_in_view(self):
        for scale, width, height in ((1.5, 520, 780), (2, 450, 535), (2, 520, 660), (2, 640, 490),
                                     (2, 768, 1280), (2, 920, 1100)):
            with self.subTest(scale=scale, width=width):
                root = tk.Tk()
                base = root.tk.call("tk", "scaling")
                try:
                    root.tk.call("tk", "scaling", scale*96/72)
                    root.overrideredirect(True)
                    root.geometry("192x208+300+300")
                    root.update()
                    compact = region_for("main", width=width, height=height, scale=scale)
                    s = SettingsWindow(root, compact, 100, "main", True, False, Mock(), on_modes=Mock(),
                                       modes=dict(chase=True, quiet=False, work=False, paused=False, observation=False),
                                       on_reminders=Mock(), on_preview=Mock(), on_story=Mock(),
                                       asset_root=Path(__file__).resolve().parents[1] / "assets" / "lulu")
                    p = s.reminders
                    s.window.focus_force()
                    p.update_status("设置已打开，计时继续，到期后暂缓展示", {
                        "water": "240:00 · 明天 03:15", "meal": "下周一 12:00", "move": "当前操作结束后提醒",
                    })
                    for name in ("appearance", "companion", "reminders"):
                        s.select_page(name)
                        root.update()
                        page = s.pages[name]
                        self.assertFalse(page.horizontal.winfo_ismapped(), (name, page.body.winfo_reqwidth(),
                                                                          page.canvas.winfo_width()))
                        if name == "appearance":
                            for percent, button in s.size_buttons.items():
                                button.invoke()
                                root.update()
                                self.assertEqual(s.size_text.get(), f"{percent}%")
                                self.assertLessEqual(button.winfo_reqwidth(), button.winfo_width())
                                self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
                                canvas = s.size_preview
                                for item in canvas.find_all():
                                    if canvas.type(item) == "text":
                                        left, _, right, _ = canvas.bbox(item)
                                        self.assertGreaterEqual(left, 0)
                                        self.assertLessEqual(right, canvas.winfo_width())
                            s.revert()
                            root.update()
                            self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
                        if name == "companion":
                            for key in ("work", "quiet", "paused", "observation"):
                                s.mode_vars[key].set(True)
                                root.update()
                                self.assertLessEqual(s.mode_card.winfo_reqwidth(), s.mode_card.winfo_width())
                                self.assertFalse(page.horizontal.winfo_ismapped())
                            s.revert()
                    for kind in ("water", "meal", "move"):
                        label = p.remaining_labels[kind]
                        self.assertLessEqual(label.winfo_reqheight(), label.winfo_height())
                    p.schedule.set(True)
                    p.start.set("22:00")
                    p.end.set("07:30")
                    p.focus_input(p.end)
                    root.update()
                    self.assertEqual(p.hours_hint.cget("text"), "次日结束")
                    self.assertFalse(page.horizontal.winfo_ismapped())
                    self.assertGreaterEqual(p.hours_hint.winfo_rooty(), page.canvas.winfo_rooty())
                    self.assertLessEqual(p.hours_hint.winfo_rooty()+p.hours_hint.winfo_height(),
                                         page.canvas.winfo_rooty()+page.canvas.winfo_height())
                    s.size_var.set(120)
                    p.calendar_times["meal"].set("45:09")
                    s.apply()
                    root.update()
                    self.assertIn("吃饭", s.error_var.get())
                    self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
                    field = p.inputs[str(p.calendar_times["meal"])][1]
                    self.assertIs(s.window.focus_get(), field)
                    self.assertLessEqual(field.winfo_rootx()+field.winfo_width(), width)
                    self.assertLessEqual(s.apply_button.winfo_rooty()+s.apply_button.winfo_height(), height)
                    for layout in (region_for("main", width=1920, height=1300, scale=scale), compact):
                        s.update_displays(layout, "main")
                        root.update()
                        self.assertIs(s.window.focus_get(), field)
                        self.assertEqual(s.size_var.get(), 120)
                        self.assertEqual(p.calendar_times["meal"].get(), "45:09")
                        self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
                    self.assertFalse(page.horizontal.winfo_ismapped())
                    for index in (0, 1, 2):
                        p.notebook.select(index)
                        root.update()
                        self.assertFalse(page.horizontal.winfo_ismapped())
                    self.assertEqual(s.body_font.actual("size"), 11)
                    s.close()
                finally:
                    root.tk.call("tk", "scaling", base)
                    root.destroy()


class SettingsInteractionTests(TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        scaling = self.root.tk.call("tk", "scaling")
        self.addCleanup(self.root.tk.call, "tk", "scaling", scaling)
        self.root.tk.call("tk", "scaling", 96/72)
        self.root.overrideredirect(True)
        self.root.geometry("192x208+1080+450")
        self.root.update()
        self.apply_desktop, self.apply_reminders = Mock(), Mock()
        self.settings = SettingsWindow(
            self.root, region_for("main", "left"), 100, "main", True, False,
            self.apply_desktop, on_reminders=self.apply_reminders, on_behavior=Mock(),
            on_modes=Mock(return_value=None), on_frequency=Mock(),
        )
        self.panel = self.settings.reminders
        self.settings.window.focus_force()
        self.root.update()

    def test_apply_shortcut_wins_over_overview_buttons_and_waits_for_key_up(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        self.root.update()
        s.apply = Mock()
        for kind, target, undo in (("water", p.edit_buttons["water"], None),
                                   ("toilet", p.done_buttons["toilet"], None),
                                   ("water", p.undo_buttons["water"], "water"),
                                   ("meal", p.edit_buttons["meal"], None)):
            with self.subTest(kind=kind, action=target):
                p.update_status("已开启", dict.fromkeys(p.remaining, "05:00"), undo_kind=undo)
                self.root.update()
                inner = Mock()
                target.configure(command=inner)
                target.focus_force()
                self.root.update()
                s.apply.reset_mock()
                target.event_generate("<Control-Return>")
                target.event_generate("<Control-Return>")
                target.event_generate("<Return>")
                target.event_generate("<KeyRelease-Return>")
                self.root.update()
                s.apply.assert_called_once()
                inner.assert_not_called()
                target.event_generate("<Return>")
                target.event_generate("<KeyRelease-Return>")
                inner.assert_called_once()

    def test_losing_return_release_to_the_pet_does_not_disable_keyboard_input(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        self.root.update()
        button = p.done_buttons["water"]
        activate = Mock()
        button.configure(command=activate)
        button.focus_force()
        self.root.update()
        button.event_generate("<Return>")
        self.root.focus_force()
        self.root.update()
        self.root.event_generate("<KeyRelease-Return>")
        button.focus_force()
        self.root.update()
        button.event_generate("<KeyPress-space>")
        button.event_generate("<KeyRelease-space>")
        button.event_generate("<Return>")
        button.event_generate("<KeyRelease-Return>")
        self.assertEqual(activate.call_count, 3)

    def test_holding_space_on_an_edit_link_neither_types_into_a_draft_nor_enables_it(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        for enabled in (True, False):
            for kind in p.edit_buttons:
                with self.subTest(kind=kind, enabled=enabled):
                    p.notebook.select(0)
                    flag, value = p.edit_fields[kind]
                    flag.set(enabled)
                    text = "17:37" if kind in ("meal", "work_end") else "37"
                    value.set(text)
                    self.root.update()
                    link = p.edit_buttons[kind]
                    link.focus_force()
                    self.root.update()
                    link.event_generate("<KeyPress-space>")
                    self.root.update()
                    target = p.inputs[str(value if enabled else flag)][1]
                    self.assertIs(s.window.focus_get(), target)
                    for _ in range(3):
                        target.event_generate("<KeyPress-space>")
                    target.event_generate("<KeyRelease-space>")
                    self.root.update()
                    self.assertEqual(value.get(), text)
                    self.assertEqual(flag.get(), enabled)
                    if not enabled:
                        target.event_generate("<KeyPress-space>")
                        target.event_generate("<KeyRelease-space>")
                        self.root.update()
                        self.assertTrue(flag.get())

    def test_clock_arrows_step_the_selected_unit_and_preserve_a_draft_until_apply(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        p.schedule.set(True)
        for variable in (p.start, p.end, *p.calendar_times.values()):
            with self.subTest(field=str(variable)):
                variable.set("２３：５９")
                p.focus_input(variable)
                self.root.update()
                field = p.inputs[str(variable)][1]
                self.assertIs(field.focus_get(), field)
                field.event_generate("<Up>")
                self.assertEqual(variable.get(), "00:00")
                self.assertEqual((field.index("sel.first"), field.index("sel.last")), (3, 5))
                field.event_generate("<Down>")
                self.assertEqual(variable.get(), "23:59")
                field.selection_clear()
                field.icursor(1)
                field.event_generate("<<Increment>>")
                self.assertEqual(variable.get(), "00:59")
                self.assertEqual((field.index("sel.first"), field.index("sel.last")), (0, 2))
                field.event_generate("<<Increment>>")
                self.assertEqual(variable.get(), "01:59")
                field.event_generate("<MouseWheel>", delta=-120)
                self.assertEqual(variable.get(), "01:59")
        self.apply_reminders.assert_not_called()
        self.assertEqual(p.hours_hint.cget("text"), "全天")
        p.start.set("2130")
        p.end.set("７３０")
        self.assertEqual(p.hours_hint.cget("text"), "次日结束")
        s.apply()
        self.assertEqual(p.start.get(), "21:30")
        self.assertEqual(p.end.get(), "07:30")
        options = self.apply_reminders.call_args.args[0]
        self.assertEqual((options.start_minute, options.end_minute), (1290, 450))
        self.assertFalse(s.dirty)

    def test_adjusting_an_incomplete_time_never_fills_in_a_different_time(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        p.extra_enabled["meal"].set(True)
        value = p.calendar_times["meal"]
        value.set("12:")
        p.focus_input(value)
        self.root.update()
        field = p.inputs[str(value)][1]
        for event in ("<Up>", "<<Decrement>>"):
            field.event_generate(event)
            self.assertEqual(value.get(), "12:")
        s.apply()
        self.apply_reminders.assert_not_called()
        self.assertIn("吃饭", s.error_var.get())
        self.assertIs(s.window.focus_get(), field)
        value.set("１２３０")
        s.apply()
        self.assertEqual(self.apply_reminders.call_args.args[0].meal_minute, 750)
        self.assertEqual(value.get(), "12:30")

    def test_interval_arrows_use_the_same_decimal_values_and_limits_as_apply(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        for variable, low, high in ((p.water_minutes, 1, 240), (p.toilet_minutes, 1, 240),
                                    (p.rest_interval, 0, 180), (p.rest_minutes, 1, 30),
                                    (p.extra_minutes["look_far"], 1, 240), (p.extra_minutes["move"], 1, 240)):
            with self.subTest(field=str(variable)):
                p.focus_input(variable)
                self.root.update()
                field = p.inputs[str(variable)][1]
                for text in ("１２", "1２", " １2 "):
                    variable.set(text)
                    field.event_generate("<Up>")
                    self.assertEqual(variable.get(), "13")
                    field.event_generate("<<Decrement>>")
                    self.assertEqual(variable.get(), "12")
                for text, event in ((str(low), "<Down>"), (str(high), "<Up>"),
                                    ("", "<Up>"), ("１２a", "<Down>"), (str(high+1), "<Up>")):
                    variable.set(text)
                    field.event_generate(event)
                    self.assertEqual(variable.get(), text)
                variable.set("12")
        p.rest_interval.set("５０")
        p.focus_input(p.rest_interval)
        self.root.update()
        s.window.focus_get().event_generate("<Up>")
        self.apply_reminders.assert_not_called()
        s.apply()
        self.assertEqual(self.apply_reminders.call_args.args[1:], (51, 12))
        self.assertEqual(p.rest_interval.get(), "51")
        self.assertFalse(s.dirty)

    def test_an_interval_warning_does_not_move_the_arrow_being_used(self):
        self.settings.close()
        self.root.tk.call("tk", "scaling", 1.25*96/72)
        s = SettingsWindow(self.root, region_for("main", width=1280, height=830, scale=1.25),
                           100, "main", True, False, self.apply_desktop, on_reminders=self.apply_reminders,
                           on_modes=Mock(), on_preview=Mock(), initial_page="reminders")
        s.window.focus_force()
        p = s.reminders
        p.toilet_enabled.set(False)
        p.water_minutes.set("59")
        p.schedule.set(True)
        p.start.set("09:00")
        p.end.set("10:00")
        p.focus_input(p.water_minutes)
        self.root.update()
        page = s.pages["reminders"]
        field = p.inputs[str(p.water_minutes)][1]
        initial = field.winfo_rootx(), field.winfo_rooty(), field.winfo_width()
        geometry = s.window.geometry()
        for delta, expected in (("Up", 60), ("Up", 61), ("Down", 60), ("Down", 59)):
            field.event_generate(f"<{delta}>")
            self.root.update()
            self.assertEqual(p.water_minutes.get(), str(expected))
            self.assertTrue(p.interval_hint.winfo_viewable())
            self.assertEqual("喝水" in p.interval_hint.cget("text"), expected >= 60)
            self.assertEqual(initial, (field.winfo_rootx(), field.winfo_rooty(), field.winfo_width()))
            self.assertIs(s.window.focus_get(), field)
            self.assertEqual(s.window.geometry(), geometry)
            self.assertFalse(page.horizontal.winfo_ismapped())
        self.apply_reminders.assert_not_called()

    def repeat_jobs(self):
        return [job for job in self.root.tk.call("after", "info")
                if "ttk::Repeat" in str(self.root.tk.call("after", "info", job)[0])]

    def hold_arrow(self, variable):
        if not self.root.tk.call("info", "commands", "::ttk::CancelRepeat"):
            self.skipTest("Tk theme has no shared repeat timer")
        self.settings.select_page("reminders")
        self.panel.focus_input(variable)
        self.root.update()
        field = self.panel.inputs[str(variable)][1]
        y = field.winfo_height()//4
        arrow = [x for x in range(field.winfo_width())
                 if field.identify(x, y).endswith(("uparrow", "spinbutton"))]
        if not arrow:
            self.skipTest("This theme has no visible spin arrow")
        field.event_generate("<ButtonPress-1>", x=arrow[len(arrow)//2], y=y)
        self.assertTrue(self.repeat_jobs())
        return field

    def test_closing_an_editor_with_a_held_arrow_cancels_its_timer(self):
        p = self.panel
        self.hold_arrow(p.water_minutes)
        self.assertEqual(p.water_minutes.get(), "61")
        self.settings.close()
        self.assertFalse(self.repeat_jobs())
        self.apply_reminders.assert_not_called()

    def test_a_held_time_control_stops_on_page_change_or_focus_loss(self):
        s, p = self.settings, self.panel
        self.hold_arrow(p.start)
        self.assertEqual(p.start.get(), "09:01")
        s.select_page("appearance")
        self.root.update()
        self.assertFalse(self.repeat_jobs())
        self.hold_arrow(p.end)
        self.root.focus_force()
        self.root.update()
        self.assertFalse(self.repeat_jobs())
        self.assertEqual(p.end.get(), "18:01")
        self.apply_reminders.assert_not_called()

    def test_slider_repeat_survives_unrelated_unmap_and_stops_on_release(self):
        s = self.settings
        if not self.root.tk.call("info", "commands", "::ttk::CancelRepeat"):
            self.skipTest("Tk theme has no shared repeat timer")
        x, y = s.slider.winfo_width()-30, s.slider.winfo_height()//2
        s.slider.event_generate("<ButtonPress-1>", x=x, y=y)
        self.assertTrue(self.repeat_jobs())
        before = s.size_var.get()
        self.assertGreater(before, 100)
        s.size_buttons[60].grid_remove()
        self.root.update()
        self.assertTrue(self.repeat_jobs())
        s.slider.event_generate("<ButtonRelease-1>", x=x, y=y)
        self.assertFalse(self.repeat_jobs())
        s.slider.event_generate("<ButtonPress-1>", x=x, y=y)
        self.assertTrue(self.repeat_jobs())
        s.close()
        self.assertFalse(self.repeat_jobs())

    def test_overview_edit_links_preserve_all_seven_drafts_and_back_focus(self):
        s, p = self.settings, self.panel
        s.size_var.set(120)
        p.water_minutes.set("48")
        p.calendar_times["work_end"].set("18:45")
        s.select_page("reminders")
        self.root.update()
        before = p.values()
        for kind, field, tab in (
            ("water", p.water_minutes, 1),
            ("toilet", p.toilet_minutes, 1),
            ("rest", s.mode_vars["work"], 1),
            ("look_far", p.extra_enabled["look_far"], 2),
            ("move", p.extra_enabled["move"], 2),
            ("meal", p.extra_enabled["meal"], 2),
            ("work_end", p.extra_enabled["work_end"], 2),
        ):
            with self.subTest(kind=kind):
                link = p.edit_buttons[kind]
                link.focus_set()
                self.root.update()
                link.event_generate("<Return>")
                self.root.focus_get().event_generate("<KeyRelease-Return>")
                self.root.update()
                self.assertEqual(p.notebook.index("current"), tab)
                target = p.inputs[str(field)][1]
                self.assertIs(s.window.focus_get(), target)
                self.assertTrue(target.winfo_viewable())
                target.event_generate("<Alt-Left>")
                self.root.update()
                self.assertEqual(p.notebook.index("current"), 0)
                self.assertIs(s.window.focus_get(), link)
                self.assertEqual(p.values(), before)
                self.assertEqual(s.size_var.get(), 120)
        self.apply_desktop.assert_not_called()
        self.apply_reminders.assert_not_called()

    def test_enabled_overview_links_select_the_drafted_value_without_toggling(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        self.root.update()
        for kind, switch, value in (
            ("water", p.water_enabled, p.water_minutes),
            ("rest", s.mode_vars["work"], p.rest_interval),
            ("look_far", p.extra_enabled["look_far"], p.extra_minutes["look_far"]),
            ("move", p.extra_enabled["move"], p.extra_minutes["move"]),
            ("meal", p.extra_enabled["meal"], p.calendar_times["meal"]),
            ("work_end", p.extra_enabled["work_end"], p.calendar_times["work_end"]),
        ):
            with self.subTest(kind=kind):
                p.select_section()
                switch.set(True)
                p.edit_buttons[kind].invoke()
                self.root.update()
                target = p.inputs[str(value)][1]
                self.assertTrue(switch.get())
                self.assertIs(s.window.focus_get(), target)
                self.assertTrue(target.selection_present())
        s.select_page("appearance")
        other = s.size_buttons[120]
        other.focus_set()
        self.root.update()
        other.event_generate("<Alt-Left>")
        self.root.update()
        self.assertEqual(s.notebook.index("current"), 0)
        self.assertIs(s.window.focus_get(), other)

    def test_zero_rest_interval_takes_priority_over_the_work_switch(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        p.rest_interval.set("0")
        self.root.update()
        p.edit_buttons["rest"].invoke()
        self.root.update()
        self.assertIs(s.window.focus_get(), p.inputs[str(p.rest_interval)][1])
        self.assertIn("不提醒", p.work_button.cget("text"))
        self.assertFalse(s.mode_vars["work"].get())
        p.rest_interval.set("35")
        self.assertIn("35 分钟", p.work_button.cget("text"))
        p.work_button.invoke()
        self.assertIn("每 35 分钟", p.work_button.cget("text"))
        self.apply_reminders.assert_not_called()
        s.revert()
        self.assertNotIn("35 分钟", p.work_button.cget("text"))

    def test_canvas_resizes_do_not_register_additional_layout_commands(self):
        s = self.settings
        s.select_page("reminders")
        self.root.update()
        page = s.pages["reminders"]
        self.assertTrue(page.bind("<Map>"))
        def commands():
            return set(self.root.tk.splitlist(self.root.tk.call("info", "commands", "*_layout")))
        before = commands()
        for _ in range(30):
            page.canvas.event_generate("<Configure>")
        self.assertEqual(commands(), before)

    def test_invalid_draft_reveals_field_without_applying_other_pages(self):
        s, p = self.settings, self.panel
        s.size_var.set(120)
        for variable, invalid, tab, label in (
            (p.water_minutes, "241", 1, "喝水"),
            (p.toilet_minutes, "", 1, "如厕"),
            (p.start, "24:00", 1, "开始"),
            (p.end, "18:60", 1, "结束"),
            (p.rest_interval, "-1", 1, "工作"),
            (p.rest_minutes, "31", 1, "休息"),
            (p.extra_minutes["move"], "1.5", 2, "活动"),
            (p.calendar_times["meal"], "8:99", 2, "吃饭"),
        ):
            with self.subTest(label=label):
                original = variable.get()
                variable.set(invalid)
                s.select_page("appearance")
                s.apply()
                self.root.update()
                self.assertEqual(s.notebook.select(), str(s.pages["reminders"]))
                self.assertEqual(p.notebook.index("current"), tab)
                self.assertIn(label, s.error_var.get())
                focus = s.window.focus_get()
                self.assertEqual(str(focus.cget("textvariable")), str(variable))
                self.assertTrue(focus.winfo_viewable())
                self.apply_desktop.assert_not_called()
                self.apply_reminders.assert_not_called()
                variable.set(original)
                self.assertFalse(s.error_var.get())
        s.apply()
        self.apply_desktop.assert_called_once_with(120, "main", True, False)

    def test_empty_weekdays_can_be_saved_disabled_and_enabled_again(self):
        s, p = self.settings, self.panel
        for day in p.calendar_days["meal"]:
            day.set(False)
        s.apply()
        self.assertEqual(self.apply_reminders.call_args.args[0].meal_days, ())
        p.extra_enabled["meal"].set(True)
        self.assertTrue(p.preview_options().meal_enabled)
        s.apply()
        self.root.update()
        self.assertIn("吃饭", s.error_var.get())
        self.assertIn("星期", s.error_var.get())
        self.assertEqual(p.notebook.index("current"), 2)
        self.assertEqual(str(s.window.focus_get().cget("variable")), str(p.calendar_days["meal"][0]))
        p.calendar_days["meal"][4].set(True)
        s.apply()
        self.assertFalse(s.error_var.get())
        self.assertEqual(self.apply_reminders.call_count, 2)
        self.assertEqual(self.apply_reminders.call_args.args[0], replace(ReminderOptions(), meal_days=(4,), meal_enabled=True))

    def test_preference_conflict_reveals_companion_and_corrects_cleanly(self):
        s = self.settings
        s.preferred_var.set("整理小物")
        s.less_var.set("整理小物")
        s.select_page("reminders")
        s.apply()
        self.root.update()
        self.assertEqual(s.notebook.select(), str(s.pages["companion"]))
        self.assertIn("整理小物", s.error_var.get())
        self.assertEqual(str(s.window.focus_get().cget("textvariable")), str(s.less_var))
        s.less_var.set("不限制")
        s.apply()
        self.assertFalse(s.error_var.get())
        s.on_behavior.assert_called_once()

    def test_removing_a_monitor_closes_the_previous_display_list_before_reusing_an_index(self):
        s, box = self.settings, self.settings.display_box
        if self.root.tk.call("tk", "windowingsystem") != "win32":
            self.skipTest("Win32 Tk display drop-down and grab")
        s.update_displays(region_for("main", "left", "right"), "main")
        s.size_var.set(120)
        box.focus_force()
        self.root.update()
        box.event_generate("<Down>")
        self.root.update()
        popup = str(box.tk.call("ttk::combobox::PopdownWindow", box))
        self.assertTrue(box.tk.call("winfo", "ismapped", popup))
        old_list = str(box.tk.call("focus"))
        self.assertTrue(old_list.startswith(popup+"."))
        box.tk.call("event", "generate", old_list, "<Down>")
        self.root.update()
        self.assertEqual(box.tk.call(old_list, "curselection"), (1,))
        s.update_displays(region_for("main", "right"), "main")
        self.root.update()
        self.assertFalse(box.tk.call("winfo", "ismapped", popup))
        self.assertFalse(box.tk.call("grab", "current"))
        self.assertIs(box.focus_get(), box)
        self.assertEqual(s.ids[box.current()], "main")
        self.assertEqual(s.size_var.get(), 120)
        self.assertTrue(s.dirty)

    def test_monitor_refresh_preserves_draft_by_identifier_and_rebases_removed_display(self):
        s = self.settings
        s.display_box.current(1)
        s.update_displays(region_for("left", "main", "new"), "main")
        self.assertEqual(s.ids[s.display_box.current()], "left")
        s.apply()
        self.apply_desktop.assert_called_once_with(100, "left", True, False)
        s.update_displays(region_for("new", "main"), "new")
        s.apply()
        self.assertEqual(s.ids[s.display_box.current()], "new")
        self.apply_desktop.assert_called_once()

    def test_revert_uses_latest_live_values_and_never_applies_or_resets_timers(self):
        s, p = self.settings, self.panel
        self.assertFalse(s.dirty)
        s.size_buttons[140].invoke()
        self.assertEqual(s.size_text.get(), "140%")
        p.water_minutes.set("bad")
        p.extra_enabled["meal"].set(True)
        p.calendar_days["meal"][0].set(False)
        s.frequency_box.current(2)
        s.apply()
        self.assertTrue(s.error_var.get())
        s.sync_live(ReminderOptions(water_minutes=75), 25, 5, "quiet",
                    {"quiet": True, "work": False}, s.behavior)
        self.assertEqual(p.water_minutes.get(), "bad")
        self.assertTrue(s.dirty)
        s.revert_button.invoke()
        self.assertEqual(p.water_minutes.get(), "75")
        self.assertEqual(p.rest_interval.get(), "25")
        self.assertEqual(p.rest_minutes.get(), "5")
        self.assertFalse(p.extra_enabled["meal"].get())
        self.assertTrue(p.calendar_days["meal"][0].get())
        self.assertEqual(s.size_text.get(), "100%")
        self.assertEqual(s.frequency_box.get(), "安静")
        self.assertFalse(s.dirty)
        self.assertFalse(s.error_var.get())
        s.apply()
        self.apply_desktop.assert_not_called()
        self.apply_reminders.assert_not_called()
        s.on_frequency.assert_not_called()
        s.on_modes.assert_not_called()

    def test_live_changes_do_not_rewrite_equivalent_formatted_values_after_apply(self):
        s, p = self.settings, self.panel
        p.water_minutes.set("045")
        p.start.set("9：00")
        s.apply()
        self.assertFalse(s.dirty)
        self.assertEqual(p.start.get(), "09:00")
        self.assertEqual(p.water_minutes.get(), "45")
        self.apply_reminders.assert_called_once()
        s.sync_live(ReminderOptions(water_minutes=65), 50, 2, s.frequency_value, s.current_modes, s.behavior)
        self.assertEqual(p.water_minutes.get(), "65")
        self.assertFalse(s.dirty)

    def test_small_work_area_keeps_footer_and_real_tab_focus_visible(self):
        s, p = self.settings, self.panel
        s.update_displays(region_for("main", width=820, height=415), "main")
        s.select_page("reminders")
        p.notebook.select(1)
        self.root.update()
        page = s.pages["reminders"]
        self.assertTrue(page.vertical.winfo_ismapped())
        self.assertFalse(page.horizontal.winfo_ismapped())
        field = p.inputs[str(p.water_minutes)][1]
        field.focus_force()
        self.root.update()
        field.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertEqual(p.water_minutes.get(), "60")
        self.assertGreater(page.canvas.yview()[0], 0)
        reached = False
        for _ in range(18):
            s.window.focus_get().event_generate("<Tab>")
            self.root.update()
            focus = s.window.focus_get()
            self.assertGreaterEqual(focus.winfo_rooty(), page.canvas.winfo_rooty())
            self.assertLessEqual(focus.winfo_rooty()+focus.winfo_height(),
                                 page.canvas.winfo_rooty()+page.canvas.winfo_height())
            if focus is p.inputs[str(p.rest_minutes)][1]:
                reached = True
                break
        self.assertTrue(reached)
        p.rest_minutes.set("32")
        focus.event_generate("<Control-Return>")
        self.root.focus_get().event_generate("<KeyRelease-Return>")
        self.root.update()
        self.assertIn("休息", s.error_var.get())
        self.assertIs(s.window.focus_get(), focus)
        for btn in (s.apply_button, s.close_button, s.revert_button):
            self.assertTrue(btn.winfo_viewable())
            self.assertLessEqual(btn.winfo_rooty()+btn.winfo_height(), 415)
        self.assertLessEqual(s.message.winfo_reqheight(), s.message.winfo_height())
        p.rest_minutes.set("10")
        focus.event_generate("<Control-Return>")
        self.root.focus_get().event_generate("<KeyRelease-Return>")
        self.root.update()
        self.apply_reminders.assert_called_once()
        self.assertFalse(s.dirty)

    def test_shortcuts_and_wheel_do_not_cross_page_or_change_combobox(self):
        s = self.settings
        s.slider.focus_force()
        self.root.update()
        s.slider.event_generate("<End>")
        self.root.update()
        self.assertEqual(s.size_text.get(), "140%")
        self.assertTrue(s.dirty)
        s.select_page("companion")
        self.root.update()
        s.frequency_box.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertEqual(s.frequency_box.get(), "偶尔")
        s.revert_button.invoke()
        self.assertFalse(s.dirty)

    def test_rejected_observation_mode_is_not_reported_as_success(self):
        self.settings.close()
        s = SettingsWindow(self.root, region_for("main"), 100, "main", True, False, self.apply_desktop,
                           modes={"observation": False}, on_modes=lambda _: {"observation": False})
        s.mode_vars["observation"].set(True)
        s.apply()
        self.assertIn("纯观赏", s.error_var.get())
        self.assertFalse(s.feedback_var.get())
        self.assertFalse(s.mode_vars["observation"].get())
        self.assertFalse(s.dirty)

    def test_already_focused_invalid_input_is_revealed_after_wheel_scroll(self):
        s, p = self.settings, self.panel
        s.update_displays(region_for("main", width=820, height=370), "main")
        s.select_page("reminders")
        p.notebook.select(1)
        self.root.update()
        field = p.inputs[str(p.rest_minutes)][1]
        field.focus_force()
        p.rest_minutes.set("32")
        self.root.update()
        page = s.pages["reminders"]
        page.canvas.yview_moveto(0)
        self.root.update()
        self.assertGreater(field.winfo_rooty()+field.winfo_height(),
                           page.canvas.winfo_rooty()+page.canvas.winfo_height())
        field.event_generate("<Control-Return>")
        self.root.update()
        self.assertIs(s.window.focus_get(), field)
        self.assertLessEqual(field.winfo_rooty()+field.winfo_height(),
                             page.canvas.winfo_rooty()+page.canvas.winfo_height())

    def test_monitor_resize_preserves_both_status_and_uncommitted_selection(self):
        s = self.settings
        s.display_box.current(1)
        s.rest_var.set("55")
        s.apply()
        error = s.error_var.get()
        self.assertTrue(error)
        s.update_displays(region_for("left", "main", height=560), "main")
        self.assertEqual(s.error_var.get(), error)
        self.assertEqual(s.ids[s.display_box.current()], "left")

    def test_invalid_field_is_visible_when_returning_after_display_shrink(self):
        s, p = self.settings, self.panel
        s.select_page("reminders")
        p.notebook.select(1)
        self.root.update()
        p.rest_minutes.set("99")
        s.select_page("appearance")
        self.root.update()
        s.update_displays(region_for("main", width=800, height=345), "main")
        s.apply()
        self.root.update()
        field = p.inputs[str(p.rest_minutes)][1]
        page = s.pages["reminders"]
        self.assertTrue(page.vertical.winfo_ismapped())
        self.assertIs(s.window.focus_get(), field)
        self.assertLessEqual(field.winfo_rooty()+field.winfo_height(),
                             page.canvas.winfo_rooty()+page.canvas.winfo_height())
