"""User-controlled reminder overview and settings; no tracking or health history."""

from dataclasses import replace
import tkinter as tk
from tkinter import ttk

from lulu_pet.life_reminders import CALENDAR_KINDS, INTERVAL_KINDS
from lulu_pet.movement import Point
from lulu_pet.settings_page import FormButton, FormCheck, FormFrame, FormKeys, FormLabel, InputGrid, InputRow, form_fonts
from lulu_pet.window_styles import bind_escape, bind_form_repeats


def parse_time(value):
    value = value.strip().replace("：", ":")
    if len(value) in (3, 4) and value.isdecimal():
        value = value[:-2] + ":" + value[-2:]
    parts = value.split(":")
    if len(parts) != 2 or not all(part.isdecimal() for part in parts):
        raise ValueError("时间请填写为 HH:MM")
    hour, minute = map(int, parts)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("时间范围是 00:00–23:59")
    return hour*60 + minute


DISPLAY_SIZES = {"compact": "小号", "prominent": "中号", "large": "大号"}
DISPLAY_POSITIONS = {"top_center": "顶部居中", "top_right": "右上角", "pet": "跟随噜噜", "center": "屏幕中央"}
EXTRA_INTERVALS = {"look_far": "远眺", "move": "起来活动"}
FIXED_TIMES = {"meal": "吃饭", "work_end": "收工"}
TIME_LABELS = ("一", "二", "三", "四", "五", "六", "日")
DAY_PRESETS = (("每天", tuple(range(7))), ("周一至周五", tuple(range(5))), ("周末", (5, 6)))


def format_time(minute):
    return f"{minute//60:02d}:{minute%60:02d}"


class ReminderSpinbox(ttk.Spinbox):
    """Step the same clock or minute values accepted by the settings form."""

    def __init__(self, parent, variable, font, low=None, high=None):
        limits = {} if low is None else {"from_": low, "to": high}
        super().__init__(parent, textvariable=variable, font=font, width=7, **limits)
        self.variable = variable
        self.low, self.high = low, high
        self.icursor("end")
        # Tk sends these events for both the arrow keys and the two buttons.
        self.bind("<<Increment>>", lambda _: self._step(1))
        self.bind("<<Decrement>>", lambda _: self._step(-1))

    def _step(self, direction):
        if not self.instate(("!disabled", "!readonly")):
            return "break"
        # Tk's numeric spin binding can read a full-width value as zero
        # or stop at the first non-ASCII digit. Never replace an invalid draft.
        try:
            if self.low is None:
                self._step_time(direction)
            else:
                current = _minutes(self.variable, "间隔", self.low, self.high)
                self.set(str(max(self.low, min(self.high, current+direction))))
                self.selection_range(0, "end")
                self.icursor("end")
        except ValueError:
            pass
        return "break"

    def _step_time(self, direction):
        text = self.get().replace("：", ":")
        current = parse_time(text)
        boundary = text.index(":") if ":" in text else len(text.rstrip()) - 2
        # A whole-field selection starts with fine adjustments. Keep the
        # adjusted pair selected so pressing again changes the same unit.
        end = self.index("sel.last" if self.selection_present() else "insert")
        hours = end <= boundary
        self.set(format_time((current + direction * (60 if hours else 1)) % 1440))
        start = 0 if hours else 3
        self.selection_range(start, start+2)
        self.icursor(start+2)


class ReminderInputError(ValueError):
    def __init__(self, variable, message):
        super().__init__(message)
        self.variable = variable


def _minutes(variable, label, low=1, high=240):
    raw = variable.get().strip()
    try:
        value = int(raw) if raw.isdecimal() else None
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise ReminderInputError(variable, f"{label}需填 {low}–{high} 分钟的整数")
    return value


def _time(variable, label):
    try:
        return parse_time(variable.get())
    except ValueError:
        raise ReminderInputError(variable, f"{label}应在 00:00–23:59 之间") from None


class ReminderPanel:
    def __init__(self, root, options, rest_interval, rest_minutes, on_apply, on_done, on_mute, on_back, area,
                 parent=None, host=None, on_preview=None, work_mode=None, on_resume_rest=None, calendar_preview=None,
                 keys=None):
        self.body_font, self.emphasis_font = form_fonts(root)
        self.calendar_preview = calendar_preview
        self.embedded = parent is not None
        self.closed = False
        self.window = host if self.embedded else tk.Toplevel(root)
        if not self.embedded:
            self.window.transient(root)
            self.window.title("噜噜生活提醒")
            self.window.attributes("-topmost", True)
            self.window.resizable(False, False)
            bind_form_repeats(self.window)
        self.on_apply, self.options = on_apply, options
        self.water_enabled = tk.BooleanVar(self.window, options.water_enabled)
        self.toilet_enabled = tk.BooleanVar(self.window, options.toilet_enabled)
        self.water_minutes = tk.StringVar(self.window, str(options.water_minutes))
        self.toilet_minutes = tk.StringVar(self.window, str(options.toilet_minutes))
        self.schedule = tk.BooleanVar(self.window, options.schedule_enabled)
        self.weekdays = tk.BooleanVar(self.window, options.weekdays_only)
        self.private = tk.BooleanVar(self.window, options.private_toilet)
        self.standard = tk.BooleanVar(self.window, options.standard_window)
        self.display_size = tk.StringVar(self.window, DISPLAY_SIZES[options.display_size])
        self.display_position = tk.StringVar(self.window, DISPLAY_POSITIONS[options.display_position])
        self.start = tk.StringVar(self.window, f"{options.start_minute//60:02d}:{options.start_minute%60:02d}")
        self.end = tk.StringVar(self.window, f"{options.end_minute//60:02d}:{options.end_minute%60:02d}")
        self.rest_interval = tk.StringVar(self.window, str(rest_interval))
        self.rest_minutes = tk.StringVar(self.window, str(rest_minutes))
        self.extra_enabled = {
            kind: tk.BooleanVar(self.window, getattr(options, kind + "_enabled"))
            for kind in (*EXTRA_INTERVALS, *CALENDAR_KINDS)
        }
        self.extra_minutes = {
            kind: tk.StringVar(self.window, str(getattr(options, kind + "_minutes")))
            for kind in EXTRA_INTERVALS
        }
        self.calendar_times = {
            kind: tk.StringVar(self.window, format_time(getattr(options, kind + "_minute")))
            for kind in CALENDAR_KINDS
        }
        self.calendar_days = {
            kind: tuple(tk.BooleanVar(self.window, day in getattr(options, kind + "_days")) for day in range(7))
            for kind in CALENDAR_KINDS
        }
        self.error, self.status = tk.StringVar(self.window), tk.StringVar(self.window)
        self.inputs = {}
        self.narrow = False
        self.short = False
        self.stack_hours = False
        self.container = container = FormFrame(parent if self.embedded else self.window, padding=12)
        container.pack(fill="both", expand=True)
        sizes = FormFrame(container)
        sizes.pack(fill="x", pady=(0, 6))
        self.size_label = FormLabel(sizes, text="提醒样式")
        self.size_label.pack(side="left", padx=(0, 8))
        size_group = tk.Frame(sizes, background="#e6e8eb", padx=3, pady=3)
        size_group.pack(side="left")
        self.size_buttons = {}
        for key, text in DISPLAY_SIZES.items():
            choice = tk.Radiobutton(size_group, font=self.body_font, text=text, value=text, variable=self.display_size,
                                    command=on_preview, indicatoron=False, relief="flat", offrelief="flat",
                                    overrelief="flat", borderwidth=0, highlightthickness=1,
                                    highlightbackground="#e6e8eb", highlightcolor="#466583",
                                    background="#e6e8eb", activebackground="#f5f6f7",
                                    selectcolor="#ffffff", foreground="#23313d", activeforeground="#152b42",
                                    width=4, padx=4, pady=2, cursor="hand2", takefocus=True)
            choice.pack(side="left")
            self.size_buttons[key] = choice
        self.preview_button = FormButton(sizes, text="预览提醒", command=on_preview,
                                         state="normal" if on_preview else "disabled")
        self.preview_button.pack(side="right")
        self.preview_status = tk.StringVar(self.window)
        preview_message = FormLabel(container, textvariable=self.preview_status, wraplength=360, foreground="#8a4120")
        def show_preview_status(*_):
            if self.preview_status.get():
                preview_message.pack(after=sizes, fill="x", pady=(0, 4))
            else:
                preview_message.pack_forget()
        preview_trace = self.preview_status.trace_add("write", show_preview_status)
        def release_panel(_event):
            self.closed = True
            self.preview_status.trace_remove("write", preview_trace)

        container.bind("<Destroy>", release_panel)
        tabs = ttk.Notebook(container, style="LuluReminder.TNotebook")
        self.notebook = tabs
        tabs.pack(fill="both", expand=True)
        overview, settings = InputGrid(tabs, padding=10), FormFrame(tabs, padding=10)
        self.overview = overview
        tabs.add(overview, text="下一次提醒")
        tabs.add(settings, text="提醒设置")
        more = FormFrame(tabs, padding=10)
        self.edit_sections = (settings, more)
        tabs.add(more, text="更多提醒")
        wrap = self.body_font.metrics("linespace")*21
        preview_message.configure(wraplength=wrap)
        overview.columnconfigure(1, weight=1)
        settings.columnconfigure(0, weight=1)
        more.columnconfigure(0, weight=1)
        self.remaining = {kind: tk.StringVar(self.window) for kind in ("water", "toilet", "rest", *EXTRA_INTERVALS, *FIXED_TIMES)}
        self.remaining_labels = {}
        self.compact = False
        self.preview_message = preview_message
        self.done_buttons = {}
        self.undo_buttons = {}
        keys = keys or FormKeys(self.window)
        self.resume_rest_button = None
        self.rest_paused = False
        self.edit_buttons = {}
        self.edit_from = None
        self.edit_fields = {
            "water": (self.water_enabled, self.water_minutes),
            "toilet": (self.toilet_enabled, self.toilet_minutes),
            "rest": (work_mode, self.rest_interval),
            **{kind: (self.extra_enabled[kind], value)
               for kind, value in {**self.extra_minutes, **self.calendar_times}.items()},
        }
        overview_items = (
            ("water", "喝水", "刚喝过水"), ("toilet", "如厕 / 起身", "刚休息过"), ("rest", "工作休息", "已休息过"),
            ("look_far", "远眺", "刚远眺过"), ("move", "起来活动", "刚活动过"),
            ("meal", "吃饭", None), ("work_end", "收工", None),
        )
        self.edit_labels = {kind: label for kind, label, _ in overview_items}
        for row, (kind, label, done) in enumerate(overview_items):
            link = FormButton(overview, text=f"{label}  ›", command=lambda key=kind: self.edit_reminder(key),
                              style="Edit.LuluSettings.TButton", cursor="hand2", width=0)
            link.grid(row=row, column=0, sticky="ew", pady=1)
            keys.bind_button(link)
            self.edit_buttons[kind] = link
            countdown = FormLabel(overview, textvariable=self.remaining[kind], font=self.emphasis_font,
                                  width=20, anchor="center")
            countdown.grid(row=row, column=1, padx=10, sticky="ew")
            self.remaining_labels[kind] = countdown
            if done:
                button = FormButton(overview, text=done, command=lambda value=kind: on_done(value))
                button.grid(row=row, column=2, sticky="e")
                self.done_buttons[kind] = button
                undo = FormButton(overview, text="撤销记录", command=lambda value=kind: on_done(value, undo=True))
                undo.grid(row=row, column=2, sticky="e")
                undo.grid_remove()
                self.undo_buttons[kind] = undo
                if kind == "rest" and on_resume_rest is not None:
                    self.resume_rest_button = FormButton(overview, text="继续计时", command=on_resume_rest)
                    self.resume_rest_button.grid(row=row, column=2, sticky="e")
                    self.resume_rest_button.grid_remove()
        self._row_actions = self.done_buttons.copy()
        for action in (*self.done_buttons.values(), *self.undo_buttons.values(), self.resume_rest_button):
            if action is not None:
                keys.bind_button(action)
        bottom = len(overview_items)
        ttk.Separator(overview).grid(row=bottom, columnspan=3, sticky="ew", pady=8)
        FormLabel(overview, text="免打扰").grid(row=bottom+1, column=0, sticky="w")
        self.mute_buttons = {}
        for column, (value, label) in enumerate(((30, "30分钟"), (60, "1小时"), ("today", "今天"))):
            button = FormButton(overview, text=label, command=lambda item=value: on_mute(item))
            button.grid(row=bottom+2, column=column, padx=2, pady=6, sticky="ew")
            self.mute_buttons[value] = button
        self.unmute_button = FormButton(overview, text="结束免打扰", command=lambda: on_mute(None))
        self.unmute_button.grid(row=bottom+3, column=0, columnspan=2, sticky="w", pady=4)
        self.back_button = FormButton(overview, text="我回来啦", command=on_back)
        self.back_button.grid(row=bottom+3, column=2, sticky="e")
        self.status_label = FormLabel(overview, textvariable=self.status, wraplength=wrap)
        self.status_label.grid(row=bottom+4, columnspan=3, sticky="w", pady=5)

        for row, (label, enabled, minutes) in enumerate((("喝水提醒", self.water_enabled, self.water_minutes),
                                                       ("如厕提醒", self.toilet_enabled, self.toilet_minutes))):
            self._enable(settings, label, enabled).grid(row=row, column=0, sticky="w", pady=6)
            self._input(settings, minutes, settings, 1, 240).grid(row=row, column=1, sticky="e")
            FormLabel(settings, text="分钟").grid(row=row, column=2, padx=5)
        FormCheck(settings, text="限定间隔提醒时段", variable=self.schedule).grid(row=2, columnspan=3, sticky="w", pady=6)
        times = InputRow(settings)
        times.grid(row=3, columnspan=3, sticky="ew")
        times.columnconfigure(3, weight=1)
        self._input(times, self.start, settings).grid(row=0, column=0)
        FormLabel(times, text="至").grid(row=0, column=1, padx=3)
        self._input(times, self.end, settings).grid(row=0, column=2)
        self.hours_hint = FormLabel(times)
        self.hours_hint.grid(row=0, column=3, padx=(8, 0), sticky="w")
        self.interval_hint = self._interval_notice(times, columns=4)
        self.weekday_check = FormCheck(settings, text="仅周一至周五", variable=self.weekdays)
        self.weekday_check.grid(row=4, columnspan=3, sticky="w", pady=6)
        self.private_check = FormCheck(settings, text="用「起身休息」代替如厕", variable=self.private)
        self.private_check.grid(row=5, columnspan=3, sticky="w", pady=6)
        ttk.Separator(settings).grid(row=6, columnspan=3, sticky="ew", pady=8)
        self.interval_label = FormLabel(settings, text="工作休息间隔（0 关闭）")
        self.interval_label.grid(row=7, column=0, sticky="w", pady=6)
        self._input(settings, self.rest_interval, settings, 0, 180).grid(row=7, column=1, sticky="e")
        FormLabel(settings, text="休息时长").grid(row=8, column=0, sticky="w", pady=6)
        self._input(settings, self.rest_minutes, settings, 1, 30).grid(row=8, column=1, sticky="e")
        for row in (7, 8):
            FormLabel(settings, text="分钟").grid(row=row, column=2, padx=5)
        if work_mode is not None:
            self.work_button = self._enable(settings, "陪我工作", work_mode)
            self.work_button.grid(row=9, columnspan=3, sticky="w", pady=4)
            self.refresh_work_label()
        FormLabel(settings, text="提醒位置").grid(row=10, column=0, sticky="w", pady=6)
        self.position_box = ttk.Combobox(settings, textvariable=self.display_position, values=list(DISPLAY_POSITIONS.values()),
                                         font=self.body_font, state="readonly", width=12)
        self.position_box.grid(row=10, column=1, columnspan=2, sticky="w")
        FormCheck(settings, text="标准窗口提醒", variable=self.standard).grid(row=11, columnspan=3, sticky="w", pady=6)
        if not self.embedded:
            FormLabel(settings, textvariable=self.error, foreground="#a32828", wraplength=wrap).grid(
                row=12, columnspan=3, sticky="w", pady=5)
        self._build_extra_settings(more)
        for _, widget in self.inputs.values():
            keys.guard_field(widget)
        self.refresh_schedule()
        self.window.bind("<Alt-Left>", self._return_to_overview, add="+")
        if not self.embedded:
            controls = FormFrame(container)
            controls.pack(fill="x", pady=(10, 0))
            FormButton(controls, text="应用", command=self.apply).pack(side="left")
            FormButton(controls, text="关闭", command=self.close).pack(side="right")
            keys.bind_actions(container)
            self.window.protocol("WM_DELETE_WINDOW", self.close)
            bind_escape(root, self.window, lambda event: self.close())
        if not self.embedded:
            self.window.update_idletasks()
            width, height = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
            point = area.clamp(Point(root.winfo_x()-width//2, root.winfo_y()-height//2), width, height)
            self.window.geometry(f"+{point.x}+{point.y}")

    def adapt_width(self, width, *, narrow=False, slim=False, short=False):
        self.compact = width is not None
        self.narrow = narrow
        self.short = short
        # Below a full time row's width, preserve the text size and the
        # seven weekday controls by reclaiming padding and stacking hints.
        tight = self.stack_hours = slim or (narrow and width < self.body_font.measure("橘"*14) + 42)
        prefix = "Short." if short else "Narrow." if narrow else ""
        self.notebook.configure(style=prefix+"LuluReminder.TNotebook")
        self.notebook.tab(0, text="概览" if tight else "下一次提醒")
        self.notebook.tab(2, text="更多" if slim else "更多提醒")
        margin = 2 if slim else 5 if narrow else 12
        inset = 1 if slim else 3 if tight else 6 if narrow else 10
        self.container.configure(padding=(margin, 2 if short else 12))
        self.overview.configure(padding=(inset, 2 if short else 10))
        self.size_label.master.pack_configure(pady=(0, 2 if short else 6))
        for section in self.edit_sections:
            section.configure(padding=(2 if slim else 4, 10) if tight else 10)
        self.size_label.configure(text="样式" if narrow else "提醒样式")
        self.size_label.pack_configure(padx=(0, 3 if slim else 8))
        self.preview_button.configure(text="预览" if tight else "预览提醒")
        for choice in self.size_buttons.values():
            choice.configure(width=0 if narrow else 4, padx=1 if slim else 4, pady=0 if short else 2)
        self.private_check.configure(text="如厕改为「起身休息」" if slim else "用「起身休息」代替如厕")
        self.mute_buttons[30].configure(text="半小时" if slim else "30分钟")
        # The minute fields need three digits. Leave room for the unit
        # beside the field even when the native spin arrows are wide.
        for minutes in (self.water_minutes, self.toilet_minutes, self.rest_interval, self.rest_minutes,
                        *self.extra_minutes.values()):
            self.inputs[str(minutes)][1].configure(width=4 if slim else 7)
        for time_value in (self.start, self.end):
            self.inputs[str(time_value)][1].configure(width=6 if narrow else 7)
        self.hours_hint.grid_configure(row=1 if tight else 0, column=0 if tight else 3,
                                       columnspan=3 if tight else 1, padx=0 if tight else (8, 0))
        self.fixed_heading.configure(text="定点提醒\n按本地时间单独安排" if tight else "定点提醒 · 按本地时间单独安排")
        self._fit_calendar(tight, slim)
        labels = {"toilet": "如厕 /\n起身", "rest": "工作\n休息", "move": "起来\n活动"}
        for kind, button in self.edit_buttons.items():
            label = labels.get(kind, self.edit_labels[kind]) if narrow else self.edit_labels[kind]
            button.configure(text=f"{label} ›" if slim else f"{label}  ›")
            button.grid_configure(sticky="new" if short else "ew")
        for button in self._row_actions.values():
            button.grid_configure(sticky="ne" if short else "e")
        self.refresh_work_label()
        self.refresh_schedule()
        wrap = width-64 if self.compact else self.body_font.metrics("linespace")*21
        self.status_label.configure(wraplength=wrap)
        self.preview_message.configure(wraplength=wrap)
        interval = "休息间隔（0 关闭）" if self.compact else "工作休息间隔（0 关闭）"
        self.interval_label.configure(text="休息间隔\n0 可关闭" if narrow else interval)
        self.position_box.configure(width=8 if slim else 9 if self.compact else 12)
        actions = (self.preview_button, *self.done_buttons.values(), *self.undo_buttons.values(), *self.mute_buttons.values(),
                   self.back_button, self.unmute_button, self.resume_rest_button)
        for button in actions:
            if button is not None:
                button.configure(width=0 if self.compact else "",
                                 style="Compact.LuluSettings.TButton" if tight else "LuluSettings.TButton")
        # The wide form is measured at 20 characters on first open. Give
        # the middle column the remaining space when a new hint adds a row.
        chars = 5 if slim else (7 if tight else 9) if narrow else (10 if self.compact else 1)
        wrap = self.emphasis_font.measure("240:00")+1 if slim else self.emphasis_font.measure("0"*chars)
        for kind, label in self.remaining_labels.items():
            label.configure(width=chars, justify="center", wraplength=wrap if self.compact else 0)
            label.grid_configure(padx=(0 if tight else 3) if self.compact else 10,
                                 sticky="new" if short else "ew")
            value = self.remaining[kind].get()
            self.remaining[kind].set(value.replace(" · ", "\n") if self.compact else value.replace("\n", " · "))

    def _fit_calendar(self, tight, slim):
        for hint in self.date_hints.values():
            # Reserve a full line for "应用后 · 下周三" on narrow layouts.
            hint.grid_configure(row=int(tight), column=0 if tight else 1, columnspan=3 if tight else 1,
                                padx=0 if tight else 10)
        columns = 4 if slim else 7
        for days in self.calendar_days.values():
            for index, day in enumerate(days):
                button = self.inputs[str(day)][1]
                button.configure(style="Compact.LuluSettings.TCheckbutton" if tight else "LuluSettings.TCheckbutton")
                button.master.columnconfigure(index, weight=int(index < columns))
                row, column = divmod(index, columns)
                button.grid_configure(row=row, column=column)
        for (_, text), button in self.day_presets.items():
            caption = "周一至五" if slim and text == "周一至周五" else text
            button.configure(text=caption, width=0 if self.compact else 10)

    def countdown_space(self):
        lines = self.emphasis_font.metrics("linespace")*2+4
        extra = 0
        for kind, button in self.done_buttons.items():
            enabled, _ = self.edit_fields[kind]
            if enabled is not None and enabled.get():
                used = max(button.winfo_reqheight(), self.remaining_labels[kind].winfo_reqheight())
                extra += max(0, lines-used)
        return extra

    def _enable(self, tab, label, variable, *, parent=None):
        button = FormCheck(parent or tab, text=label, variable=variable)
        self.inputs[str(variable)] = tab, button
        return button

    def _input(self, parent, variable, tab, low=None, high=None):
        widget = ReminderSpinbox(parent, variable, self.body_font, low, high)
        self.inputs[str(variable)] = tab, widget
        return widget

    def select_section(self, *, edit_rest=False):
        self.edit_from = None
        if edit_rest:
            self.focus_input(self.rest_interval)
        else:
            self.notebook.select(0)
            self.notebook.focus_set()

    def edit_reminder(self, kind):
        if self.closed:
            return
        self.edit_from = kind
        enabled, value = self.edit_fields[kind]
        needs_interval = kind == "rest" and not self.work_interval()
        self.focus_input(value if needs_interval or enabled is None or enabled.get() else enabled)

    def work_interval(self):
        try:
            return _minutes(self.rest_interval, "工作休息间隔", 0, 180)
        except ReminderInputError:
            return None

    def schedule_hours(self):
        """Return the draft hours, () for all day, or None for incomplete times."""
        try:
            # Both values are saved even if the limit is off. An unfinished
            # time will still need correction before the draft can be applied.
            hours = _time(self.start, "开始"), _time(self.end, "结束")
        except ReminderInputError:
            return None
        return hours if self.schedule.get() else ()

    def work_interval_warning(self, minutes):
        if not minutes:
            return ""
        hours = self.schedule_hours()
        if hours is None:
            return "请检查提醒时段"
        if hours:
            span = (hours[1]-hours[0]) % 1440
            if span == 1:
                return "请延长提醒时段"
            if 0 < span <= minutes:
                return f"休息间隔需短于 {span} 分钟"
        return ""

    def refresh_work_label(self):
        enabled, _ = self.edit_fields["rest"]
        if enabled is None:
            return
        minutes = self.work_interval()
        if minutes is None:
            hint = "请填写 0–180 分钟"
        elif not minutes:
            hint = "间隔为 0 时不提醒"
        else:
            hint = self.work_interval_warning(minutes)
            if not hint:
                hint = f"每 {minutes} 分钟提醒" if enabled.get() else f"开启后每 {minutes} 分钟提醒"
        text = f"陪我工作\n{hint}" if self.narrow else f"陪我工作（{hint}）"
        if self.work_button.cget("text") != text:
            self.work_button.configure(text=text)

    def _return_to_overview(self, event):
        if (self.edit_from is None or self.notebook.index("current") == 0
                or not str(event.widget).startswith(str(self.notebook) + ".")):
            return
        link = self.edit_buttons[self.edit_from]
        self.edit_from = None
        self.notebook.select(0)
        self.window.update_idletasks()
        if self.closed:
            return "break"
        link.focus_set()
        link.event_generate("<<RevealInput>>")
        return "break"

    def focus_input(self, variable):
        tab, widget = self.inputs[str(variable)]
        self.notebook.select(tab)
        self.window.update_idletasks()
        if self.closed:
            return
        widget.focus_set()
        widget.event_generate("<<RevealInput>>")
        if isinstance(widget, ttk.Entry):
            widget.selection_range(0, "end")

    def _interval_notice(self, parent, *, columns):
        hint = FormLabel(parent, width=1, justify="left", anchor="w", foreground="#804515")
        hint.grid(row=2, columnspan=columns, sticky="ew", pady=(4, 0))
        hint.grid_remove()
        hint.bind("<Configure>", self._wrap_hint)
        return hint

    def _build_extra_settings(self, parent):
        intervals = InputRow(parent)
        intervals.grid(row=0, rowspan=2, columnspan=3, sticky="ew")
        intervals.columnconfigure(0, weight=1)
        for row, (kind, label) in enumerate(EXTRA_INTERVALS.items()):
            self._enable(parent, label, self.extra_enabled[kind], parent=intervals).grid(
                row=row, column=0, sticky="w", pady=6)
            self._input(intervals, self.extra_minutes[kind], parent, 1, 240).grid(row=row, column=1)
            FormLabel(intervals, text="分钟").grid(row=row, column=2, padx=5)
        self.extra_interval_hint = self._interval_notice(intervals, columns=3)
        ttk.Separator(parent).grid(row=2, columnspan=3, sticky="ew", pady=8)
        self.fixed_heading = FormLabel(parent, text="定点提醒 · 按本地时间单独安排")
        self.fixed_heading.grid(row=3, columnspan=3, sticky="w", pady=(0, 6))
        self.day_presets = {}
        self.date_hints = {}
        for index, (kind, label) in enumerate(FIXED_TIMES.items()):
            row = 4+3*index
            header = InputRow(parent)
            header.grid(row=row, columnspan=3, sticky="ew")
            header.columnconfigure(1, weight=1)
            self._enable(parent, label, self.extra_enabled[kind], parent=header).grid(row=0, column=0, sticky="w")
            self._input(header, self.calendar_times[kind], parent).grid(row=0, column=2, sticky="e")
            hint = self.date_hints[kind] = FormLabel(header, anchor="e", justify="right", width=1)
            hint.grid(row=0, column=1, sticky="ew", padx=10)
            hint.bind("<Configure>", self._wrap_hint)
            days = FormFrame(parent)
            days.grid(row=row+1, columnspan=3, sticky="ew", pady=(4, 5))
            for column, (weekday, variable) in enumerate(zip(TIME_LABELS, self.calendar_days[kind])):
                button = FormCheck(days, text=weekday, variable=variable)
                days.columnconfigure(column, weight=1)
                button.grid(row=0, column=column, sticky="ew")
                self.inputs[str(variable)] = parent, button
            presets = FormFrame(parent)
            presets.grid(row=row+2, columnspan=3, sticky="ew", pady=(0, 10))
            for text, selected in DAY_PRESETS:
                choice = FormButton(presets, text=text, width=10,
                                    command=lambda key=kind, days=selected: self._set_days(key, days))
                choice.pack(side="left", expand=True, fill="x", padx=2)
                self.day_presets[kind, text] = choice
        if not self.embedded:
            FormLabel(parent, textvariable=self.error, foreground="#a32828", wraplength=360).grid(
                row=10, columnspan=3, sticky="w", pady=5)

    def _set_days(self, kind, days):
        for index, variable in enumerate(self.calendar_days[kind]):
            if variable.get() != (index in days):
                variable.set(index in days)
        if not self.embedded:
            self.refresh_schedule()

    @staticmethod
    def _wrap_hint(event):
        if event.width > 10 and str(event.widget.cget("wraplength")) != str(event.width-4):
            event.widget.configure(wraplength=event.width-4)

    def _date_hint(self, kind, days):
        enabled = self.extra_enabled[kind].get()
        previous = getattr(self.options, kind+"_enabled")
        if not enabled:
            return ("应用后关闭", "#804515") if previous else ("未开启", "#525f6b")
        if not days:
            return "请至少选择一天", "#a32828"
        try:
            minute = _time(self.calendar_times[kind], FIXED_TIMES[kind])
        except ReminderInputError:
            return "请检查时间", "#a32828"
        draft = replace(self.options, **{kind+"_enabled": True, kind+"_minute": minute, kind+"_days": days})
        if self.calendar_preview is None:
            return f"每周 {len(days)} 天", "#185d56"
        when = self.calendar_preview(kind, draft)
        return (f"下次 · {when}", "#185d56") if draft == self.options else (f"应用后 · {when}", "#804515")

    def _refresh_interval_hints(self, span):
        # A normal cycle starts at opening and must finish strictly before
        # closing. This is guidance only: a live, shorter snooze can still fit.
        too_long = {}
        short_window = 0 < span <= 240
        if short_window:
            for kind in INTERVAL_KINDS:
                enabled, value = self.edit_fields[kind]
                if enabled is None or not enabled.get():
                    continue
                field = self.inputs[str(value)][1]
                try:
                    minutes = _minutes(value, self.edit_labels[kind], field.low, field.high)
                except ReminderInputError:
                    continue
                if minutes >= span:
                    name = self.edit_labels[kind]
                    if kind == "toilet":
                        name = "起身" if self.private.get() else "如厕"
                    too_long[kind] = name
        for label, kinds in ((self.interval_hint, INTERVAL_KINDS), (self.extra_interval_hint, EXTRA_INTERVALS)):
            names = "、".join(too_long[kind] for kind in kinds if kind in too_long)
            text = ""
            if names:
                text = (f"从时段开始计时，{names}的间隔需短于 {span} 分钟。" if span > 1 else
                        f"时段只有 1 分钟。要收到{names}提醒，请延长时段。")
            elif label is self.interval_hint and short_window and span > 1:
                # Keep the guidance in place when an arrow changes a valid
                # interval into one that no longer fits, or vice versa.
                text = f"每个时段重新计时，间隔需短于 {span} 分钟。"
            if label.cget("text") != text:
                label.configure(text=text, foreground="#804515" if names else "#525f6b")
                if text:
                    label.grid()
                else:
                    label.grid_remove()

    def refresh_schedule(self):
        overnight = False
        span = 0
        hint = "未限定"
        hours = self.schedule_hours()
        if hours is None:
            hint = "检查时间"
        elif hours:
            start, end = hours
            overnight = start > end
            span = (end-start) % 1440
            hint = "次日结束" if overnight else "全天" if start == end else "当天结束"
        weekday = "仅周一至周五"
        if overnight:
            weekday += "\n（按开始日）" if self.stack_hours else "（按开始日）"
        if self.weekday_check.cget("text") != weekday:
            self.weekday_check.configure(text=weekday)
        if self.hours_hint.cget("text") != hint:
            self.hours_hint.configure(text=hint, foreground="#a32828" if hint == "检查时间" else "#525f6b")
        self._refresh_interval_hints(span)
        for kind, label in self.date_hints.items():
            days = self._days(kind)
            text, color = self._date_hint(kind, days)
            if label.cget("text") != text:
                label.configure(text=text, foreground=color)
            for title, selected in DAY_PRESETS:
                button = self.day_presets[kind, title]
                style = "Selected.LuluSettings.TButton" if selected == days else "LuluSettings.TButton"
                if button.cget("style") != style:
                    button.configure(style=style)

    def draft_fields(self, options, interval, duration):
        """Pair each editable control with its last applied display value."""
        yield self.water_enabled, options.water_enabled
        yield self.toilet_enabled, options.toilet_enabled
        yield self.water_minutes, str(options.water_minutes)
        yield self.toilet_minutes, str(options.toilet_minutes)
        yield self.schedule, options.schedule_enabled
        yield self.weekdays, options.weekdays_only
        yield self.private, options.private_toilet
        yield self.standard, options.standard_window
        yield self.display_size, DISPLAY_SIZES[options.display_size]
        yield self.display_position, DISPLAY_POSITIONS[options.display_position]
        yield self.start, format_time(options.start_minute)
        yield self.end, format_time(options.end_minute)
        yield self.rest_interval, str(interval)
        yield self.rest_minutes, str(duration)
        for kind, variable in self.extra_enabled.items():
            yield variable, getattr(options, kind + "_enabled")
        for kind, variable in self.extra_minutes.items():
            yield variable, str(getattr(options, kind + "_minutes"))
        for kind, variable in self.calendar_times.items():
            yield variable, format_time(getattr(options, kind + "_minute"))
            days = getattr(options, kind + "_days")
            for day, checked in enumerate(self.calendar_days[kind]):
                yield checked, day in days

    def _display_values(self):
        return dict(display_size=next(k for k, label in DISPLAY_SIZES.items() if label == self.display_size.get()),
                    display_position=next(k for k, label in DISPLAY_POSITIONS.items() if label == self.display_position.get()),
                    private_toilet=self.private.get(),
                    **{kind+"_enabled": flag.get() for kind, flag in self.extra_enabled.items()})

    def _days(self, kind):
        return tuple(day for day, selected in enumerate(self.calendar_days[kind]) if selected.get())

    def preview_options(self):
        # A preview has no schedule. A disabled, saved entry can have zero days,
        # even while the user is in the middle of enabling it again.
        days = {kind+"_days": self._days(kind) or tuple(range(7)) for kind in CALENDAR_KINDS}
        return replace(self.options, **self._display_values(), **days)

    def values(self):
        water = _minutes(self.water_minutes, "喝水间隔")
        toilet = _minutes(self.toilet_minutes, "如厕间隔")
        start, end = _time(self.start, "开始时间"), _time(self.end, "结束时间")
        interval = _minutes(self.rest_interval, "工作休息间隔", 0, 180)
        minutes = _minutes(self.rest_minutes, "每次休息时长", 1, 30)
        extra = {kind+"_minutes": _minutes(value, EXTRA_INTERVALS[kind]+"间隔")
                 for kind, value in self.extra_minutes.items()}
        for kind, value in self.calendar_times.items():
            extra[kind+"_minute"] = _time(value, FIXED_TIMES[kind]+"时间")
            days = self._days(kind)
            if self.extra_enabled[kind].get() and not days:
                raise ReminderInputError(self.calendar_days[kind][0], f"{FIXED_TIMES[kind]}提醒的星期至少选一天")
            extra[kind+"_days"] = days
        options = replace(self.options, **self._display_values(),
                          water_enabled=self.water_enabled.get(), toilet_enabled=self.toilet_enabled.get(),
                          water_minutes=water, toilet_minutes=toilet,
                          schedule_enabled=self.schedule.get(), start_minute=start, end_minute=end,
                          weekdays_only=self.weekdays.get(), standard_window=self.standard.get(), **extra)
        return options, interval, minutes

    def apply(self):
        try:
            options, interval, minutes = self.values()
        except ReminderInputError as error:
            self.error.set(str(error))
            self.focus_input(error.variable)
            return
        except (ValueError, tk.TclError):
            self.error.set("请检查时间、间隔和星期。启用的定点提醒至少选择一天。")
            return
        self.on_apply(options, interval, minutes)
        self.options = options
        self.error.set("")

    def _show_row_action(self, kind, new):
        old = self._row_actions[kind]
        if new is old:
            return
        self._row_actions[kind] = new
        focused = str(old.tk.call("focus")) == str(old)
        old.state(["!pressed"])
        old.grid_remove()
        new.grid(sticky="ne" if self.short else "e")
        if focused:
            new.update_idletasks()
            if not self.closed:
                new.focus_set()
                new.event_generate("<<RevealInput>>")

    def update_status(self, status, remaining, away=False, *, muted=False, rest_paused=False, rest_resumed=False,
                      can_record=True, undo_kind=None, cooldown=None):
        if not self.window.winfo_exists():
            return
        self.refresh_schedule()
        if self.status.get() != status:
            self.status.set(status)
        for kind, value in remaining.items():
            if self.compact:
                value = value.replace(" · ", "\n")
            if self.remaining[kind].get() != value:
                self.remaining[kind].set(value)
            button = self.done_buttons.get(kind)
            if kind == "rest":
                text = "已恢复" if rest_resumed else "已休息过"
                if button.cget("text") != text:
                    button.configure(text=text)
            if button is None:
                continue
            if kind == "rest" and rest_paused and self.resume_rest_button is not None:
                action = self.resume_rest_button
            else:
                action = self.undo_buttons[kind] if undo_kind == kind else button
            disabled = (not can_record or muted or value == "关闭" or cooldown == kind
                        or (kind == "rest" and (rest_paused or rest_resumed)))
            state = "disabled" if disabled and action is not self.resume_rest_button else "normal"
            if str(action.cget("state")) != state:
                action.configure(state=state)
            self._show_row_action(kind, action)
            if self.closed:
                return
        self.rest_paused = rest_paused
        state = "normal" if muted else "disabled"
        if str(self.unmute_button.cget("state")) != state:
            self.unmute_button.configure(state=state)
        state = "normal" if away else "disabled"
        if str(self.back_button.cget("state")) != state:
            self.back_button.configure(state=state)

    def close(self):
        if not self.closed and self.window.winfo_exists():
            self.window.destroy()
