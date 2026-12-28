"""One settings window; drafts are validated before any application callback."""

from contextlib import nullcontext
import tkinter as tk
from tkinter import ttk

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

from lulu_pet.behavior_options import ACTIVITY_LABELS, BehaviorOptions
from lulu_pet.interaction_frequency import LABELS
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.movement import Point
from lulu_pet.preferences import PreferencesError
from lulu_pet.reminder_panel import ReminderInputError, ReminderPanel
from lulu_pet.reminder_surface import SUBTLE
from lulu_pet.settings_page import FormButton, FormCheck, FormFrame, FormKeys, FormLabel, SettingsPage, form_fonts
from lulu_pet.window_styles import MACOS, bind_escape, bind_form_repeats


SAVE_WARNING = "本次生效但未保存，点应用重试"
PROFILE_WARNING = "未能读取设置文件\n本次不保存，请检查后重启"
DRAFT_HINT = "有未应用的修改"
REVERTED_HINT = "已撤销未应用的修改"


class SettingsWindow:
    def __init__(self, root, region, percent, display_id, confined, throwable, on_apply,
                 frequency="occasional", on_frequency=None, quiet=False, work=False,
                 break_minutes=50, rest_minutes=2, on_rest_settings=None,
                 reminder_options=None, on_reminders=None, on_done=None, on_mute=None, on_back=None,
                 on_preview=None, behavior=None, on_behavior=None, modes=None, on_modes=None,
                 bond_label="", on_close=None, on_story=None, asset_root=None, on_cancel_preview=None,
                 apply_scope=nullcontext, initial_page="appearance", story_blocker=None, on_resume_rest=None,
                 calendar_preview=None):
        self.body_font, self.emphasis_font = form_fonts(root)
        self.line = self.body_font.metrics("linespace")
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.transient(root)
        self.window.title("噜噜设置")
        self.window.attributes("-topmost", True)
        self.window.resizable(False, False)
        bind_form_repeats(self.window)
        self.on_apply, self.on_frequency = on_apply, on_frequency
        self.on_rest_settings, self.on_reminders = on_rest_settings, on_reminders
        self.on_behavior, self.on_modes, self.on_close = on_behavior, on_modes, on_close
        self.on_cancel_preview = on_cancel_preview
        self.story_blocker = story_blocker
        self._story_state = None
        self.apply_scope = apply_scope
        self.unsaved = self.closed = False
        self.profile_protected = False
        self._traces = []
        self.current_desktop = (percent, display_id, confined, throwable)
        self.current_rest = (break_minutes, rest_minutes)
        self.frequency_value = frequency
        self.behavior = behavior or BehaviorOptions()
        self.current_modes = dict(modes or {"quiet": quiet, "work": work})
        self.current_reminders = (reminder_options or ReminderOptions(), break_minutes, rest_minutes)
        self.ids = [display.id for display in region.displays]
        self.error_var = tk.StringVar(self.window)
        self.feedback_var = tk.StringVar(self.window)
        self.size_var = tk.DoubleVar(self.window, percent)
        self._preview_key = None
        self._preview_job = None
        self._wide_width = None
        self._compact_width = None
        self._message_rows = 0
        self.size_text = tk.StringVar(self.window, f"{percent}%")
        self.display_var = tk.StringVar(self.window)
        self.confine_var = tk.BooleanVar(self.window, confined)
        self.throw_var = tk.BooleanVar(self.window, throwable)
        self.syncing = False
        self.region = region
        self.frame = frame = FormFrame(self.window, padding=10)
        frame.pack(fill="both", expand=True)
        frame.bind("<Destroy>", self._release_traces)
        self.notebook = ttk.Notebook(frame, width=1, height=1, style="LuluSettings.TNotebook")
        self.notebook.pack(fill="both", expand=True)
        self.pages = {}
        for name, title in (("appearance", "外观与屏幕"), ("companion", "陪伴"), ("reminders", "提醒")):
            page = SettingsPage(self.notebook, padding=14 if name != "reminders" else 0,
                                reserve_scrollbar=name == "reminders")
            self.pages[name] = page
            self.notebook.add(page, text=title)
        self._build_appearance(asset_root)
        self.update_displays(region, display_id)
        self._build_companion(frequency, bond_label, self._while_open(on_story))
        noop = lambda *args: None
        self.reminders = ReminderPanel(root, self.current_reminders[0], break_minutes, rest_minutes,
                                       on_reminders or noop, self._while_open(on_done or noop),
                                       self._while_open(on_mute or noop), self._while_open(on_back or noop),
                                       region.display(display_id).work, parent=self.pages["reminders"].body, host=self.window,
                                       on_preview=self._while_open(on_preview),
                                       work_mode=self.mode_vars.get("work") if on_modes else None,
                                       on_resume_rest=self._while_open(on_resume_rest), calendar_preview=calendar_preview,
                                       keys=FormKeys(self.window, lambda: self.apply()))
        self.break_var, self.rest_var = self.reminders.rest_interval, self.reminders.rest_minutes
        self._build_footer(frame)
        self._watch_drafts()
        self._refresh_mode_summary()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        bind_escape(root, self.window, lambda event: self.close(escape=True))
        modifier = "Command" if MACOS else "Control"
        for number, name in enumerate(self.pages, 1):
            self.window.bind(f"<{modifier}-Key-{number}>",
                             lambda event, page=name: self._page_key(page))
        for page in self.pages.values():
            page.bind_controls()
        self._preview_layout = None
        self.pages["appearance"].canvas.bind("<Configure>", self._appearance_resized, add="+")
        self.select_page(initial_page)
        self._fit(region.display(display_id).work, root)

    def _while_open(self, callback):
        # An Escape close retires the editor before Tk drains the remaining
        # events for its controls. Never forward those to the live pet.
        if callback is None:
            return None

        def run(*args, **kwargs):
            if not self.closed:
                return callback(*args, **kwargs)
        return run

    def _build_appearance(self, asset_root):
        appearance = self.pages["appearance"].body
        appearance.columnconfigure(0, weight=1)
        self.preview_sprite = None
        if asset_root is not None and Image is not None:
            try:
                with Image.open(asset_root / "idle/frame_001.png") as source:
                    self.preview_sprite = source.convert("RGBA")
            except OSError:
                pass
        self.size_preview = tk.Canvas(appearance, height=self.line*7, width=1, highlightthickness=0,
                                      background="#fff3df", takefocus=False)
        self.size_preview.grid(row=0, columnspan=2, sticky="ew", pady=(0, 12))
        self.size_preview.bind("<Configure>", self._draw_size)
        self.size_heading = (FormLabel(appearance, text="噜噜大小"),
                             FormLabel(appearance, textvariable=self.size_text, width=6, anchor="e"))
        self.size_heading[0].grid(row=1, column=0, sticky="w")
        self.size_heading[1].grid(row=1, column=1, sticky="e")
        self.slider = ttk.Scale(appearance, from_=60, to=140, variable=self.size_var, length=240)
        self.slider.grid(row=2, columnspan=2, pady=6, sticky="ew")
        self.slider.bind("<Home>", lambda event: self._set_size(60))
        self.slider.bind("<End>", lambda event: self._set_size(140))
        self._watch(self.size_var, self._size_changed)
        presets = FormFrame(appearance)
        presets.grid(row=3, columnspan=2, sticky="ew", pady=(0, 12))
        self.size_buttons = {}
        for col, percent in enumerate((60, 80, 100, 120, 140)):
            presets.columnconfigure(col, weight=1, uniform="preset")
            button = FormButton(presets, text=f"{percent}%", width=5,
                                command=lambda value=percent: self._set_size(value))
            button.grid(row=0, column=col, sticky="ew", padx=2)
            self.size_buttons[percent] = button
        FormLabel(appearance, text="所在屏幕").grid(row=4, column=0, sticky="w")
        self.display_box = ttk.Combobox(appearance, textvariable=self.display_var, font=self.body_font, state="readonly", width=28)
        self.display_box.grid(row=5, columnspan=2, pady=(6, 12), sticky="ew")
        self.display_box.bind("<<ComboboxSelected>>", self._draw_size)
        FormCheck(appearance, text="只待在所选屏幕", variable=self.confine_var).grid(
            row=6, columnspan=2, sticky="w", pady=4)
        FormCheck(appearance, text="允许抛掷噜噜", variable=self.throw_var).grid(
            row=7, columnspan=2, sticky="w", pady=4)

    def _set_size(self, percent):
        self.size_var.set(percent)
        return "break"

    def _size_changed(self, *_):
        text = f"{round(self.size_var.get())}%"
        if text == self.size_text.get():
            return
        self.size_text.set(text)
        # Only the latest value can be displayed when several pointer
        # messages reach Tk before its next paint. Keep the draft synchronous.
        if self._preview_job is None:
            self._preview_job = self.window.after_idle(self._paint_pending_size)

    def _paint_pending_size(self):
        self._preview_job = None
        self._draw_size()

    def _appearance_resized(self, event):
        if not self.closed and event.height > 1:
            self._fit_size_preview(event.height)

    def _fit_size_preview(self, height):
        # Reserve the longer one-line hint so editing or reverting doesn't
        # shift the slider. A warning can occupy more of the actual viewport.
        if not self._message_rows and self._wraps_footer(REVERTED_HINT):
            height -= self.line+4
        presets = self.size_buttons[60].master
        # Top padding, preview gap, slider padding and a small bottom inset.
        room = height - (14+12+12+4) - self.slider.winfo_reqheight() - presets.winfo_reqheight()
        heading = max(label.winfo_reqheight() for label in self.size_heading)
        # The preview itself already includes the percentage.
        show_heading = room-heading >= 3*self.line
        if show_heading:
            room -= heading
        desired = max(self.line*2+12, min(self.line*7, room))
        if self._preview_layout == (show_heading, desired):
            return
        self._preview_layout = show_heading, desired
        for label in self.size_heading:
            if show_heading:
                label.grid()
            else:
                label.grid_remove()
        self.size_preview.configure(height=desired)

    def _draw_size(self, _event=None):
        if self.closed:
            return
        canvas = self.size_preview
        width, height = canvas.winfo_width(), canvas.winfo_height()
        index = self.display_box.current()
        if width < 2 or index < 0:
            return
        percent = round(self.size_var.get())
        display = self.region.display(self.ids[index])
        w, h = display.sprite_size(percent)
        # A small work area can constrain several presets to the same
        # window. Keep the draft for larger displays and preview the fit.
        fitted = display.render_scale(percent) / display.scale
        upper = display.render_scale(140) / display.scale
        key = width, height, percent, w, h, fitted, upper
        if self._preview_key == key:
            return
        previous = self._preview_key[2] if self._preview_key else None
        self._preview_key = key
        if previous != percent:
            if previous in self.size_buttons:
                self.size_buttons[previous].configure(style="LuluSettings.TButton")
            if percent in self.size_buttons:
                self.size_buttons[percent].configure(style="Selected.LuluSettings.TButton")
        canvas.delete("all")
        top, bottom = height*.38, height*.63
        if bottom-top < self.line+4:
            top, bottom = (height-self.line-4)/2, (height+self.line+4)/2
        if Image is None:
            canvas.create_text(width//2, top, text="基础模式 · 192 × 208 像素",
                               font=self.emphasis_font, fill="#713e22")
            canvas.create_text(width//2, bottom, text=f"安装 Pillow 后使用 {percent}%",
                               font=self.body_font, fill="#775437")
            return
        x = width*.44 if self.preview_sprite else width//2
        anchor = "w" if self.preview_sprite else "center"
        if self.preview_sprite:
            sprite = self.preview_sprite
            # Bound the whole preview scale by the largest available size.
            # A tall, narrow panel still needs room for the pixel readout.
            base = min(height*.66, (x-12)*sprite.height/(sprite.width*upper))
            size = max(1, round(base*fitted))
            scaled = sprite.resize((round(size*sprite.width/sprite.height), size), Image.Resampling.LANCZOS)
            self.preview_image = ImageTk.PhotoImage(scaled, master=canvas)
            canvas.create_image(width*.22, height*.94, image=self.preview_image, anchor="s")
        compact = self.preview_sprite is not None and width < self.line * 14
        caption = f"预览 {percent}%" if compact else f"大小预览  ·  {percent}%"
        actual = round(fitted*100)
        if actual < percent:
            caption = f"{percent}% → {actual}%"
            if compact and self.emphasis_font.measure(caption)+10 > width-x:
                caption = f"{percent}%→{actual}%"
        pixels = f"{w} × {h} 像素" if compact else f"窗口 {w} × {h} 像素"
        if compact and self.body_font.measure(pixels) + 10 > width-x:
            pixels = f"{w}×{h} 像素"
        canvas.create_text(x, top, text=caption, anchor=anchor,
                           font=self.emphasis_font, fill="#713e22")
        canvas.create_text(x, bottom, text=pixels, anchor=anchor,
                           font=self.body_font, fill="#775437")

    def _build_companion(self, frequency, bond_label, on_story):
        companion = self.pages["companion"].body
        companion.columnconfigure((0, 1), weight=1, uniform="companion")
        FormLabel(companion, text="自主互动频率").grid(row=0, column=0, sticky="w", pady=5)
        self.frequency_keys = list(LABELS)
        self.frequency_var = tk.StringVar(self.window)
        self.frequency_box = ttk.Combobox(companion, textvariable=self.frequency_var, values=list(LABELS.values()),
                                          font=self.body_font, state="readonly", width=14)
        self.frequency_box.current(self.frequency_keys.index(frequency))
        self.frequency_box.grid(row=0, column=1, sticky="e")
        self.preferred_labels = {"auto": "自然选择", **ACTIVITY_LABELS}
        self.less_labels = {"none": "不限制", **ACTIVITY_LABELS}
        self.preferred_var = tk.StringVar(self.window, self.preferred_labels[self.behavior.preferred])
        self.less_var = tk.StringVar(self.window, self.less_labels[self.behavior.less])
        for row, label, var, choices in ((1, "更喜欢", self.preferred_var, self.preferred_labels),
                                         (2, "少出现", self.less_var, self.less_labels)):
            FormLabel(companion, text=label).grid(row=row, column=0, sticky="w", pady=5)
            box = ttk.Combobox(companion, textvariable=var, values=list(choices.values()), font=self.body_font, state="readonly", width=14)
            box.grid(row=row, column=1, sticky="e")
            if var is self.preferred_var:
                self.preferred_box = box
            else:
                self.less_box = box
        self.reduced_var = tk.BooleanVar(self.window, self.behavior.reduced_motion)
        FormCheck(companion, text="减少动效", variable=self.reduced_var).grid(row=3, column=0, sticky="w", pady=(8, 10))
        self.speech_var = tk.BooleanVar(self.window, self.behavior.speech_enabled)
        FormCheck(companion, text="互动短气泡", variable=self.speech_var).grid(row=3, column=1, sticky="w", pady=(8, 10))
        ttk.Separator(companion).grid(row=5, columnspan=2, sticky="ew", pady=5)
        self.mode_vars = {name: tk.BooleanVar(self.window, value) for name, value in self.current_modes.items()}
        mode_labels = {"chase": "允许追鼠标", "quiet": "安静模式", "work": "陪我工作",
                       "paused": "暂停动作", "observation": "纯观赏"}
        for index, (name, var) in enumerate(self.mode_vars.items()):
            FormCheck(companion, text=mode_labels[name], variable=var,
                            state="normal" if self.on_modes else "disabled").grid(
                                row=6+index//2, column=index%2, sticky="w", pady=4)
        self.mode_summary = tk.StringVar(self.window)
        self.mode_card = FormLabel(companion, textvariable=self.mode_summary, wraplength=self.line*21,
                                   padding=(8, 6), anchor="w", justify="left")
        self.mode_card.grid(row=9, columnspan=2, sticky="ew", pady=(6, 8))
        self.story_hint = FormLabel(companion, foreground=SUBTLE, wraplength=self.line*21)
        self.story_hint.grid(row=10, columnspan=2, sticky="w", pady=2)
        self.story_buttons = {}
        for column, (key, label) in enumerate((("cup", "扶稳小杯子"), ("gift", "给你小橘子"))):
            button = FormButton(companion, text=label, command=lambda name=key: on_story(name),
                                state="normal" if on_story else "disabled")
            button.grid(row=11, column=column, sticky="ew", padx=2, pady=(8, 2))
            self.story_buttons[key] = button
        self.refresh_stories()
        self.mode_status = tk.StringVar(self.window)
        self.companion_notes = (
            self.story_hint,
            FormLabel(companion, textvariable=self.mode_status, wraplength=self.line*21),
            FormLabel(companion, text=bond_label, wraplength=self.line*21),
        )
        for row, note in enumerate(self.companion_notes[1:], 12):
            note.grid(row=row, columnspan=2, sticky="w", pady=6 if row == 12 else 5)
        self.pages["companion"].canvas.bind("<Configure>", self._wrap_companion_notes, add="+")

    def _wrap_companion_notes(self, event):
        # The window can be smaller than the monitor, and a vertical
        # scrollbar can appear as the explanation grows to two lines.
        if event.width < 2:
            return
        width = max(180, min(self.line*21, event.width-36))
        for note in self.companion_notes:
            note.configure(wraplength=width)
        self.mode_card.configure(wraplength=width-20)

    def refresh_stories(self):
        reasons = {key: self.story_blocker(key) if self.story_blocker else "" for key in self.story_buttons}
        if self._story_state == reasons:
            return
        self._story_state = reasons
        hint = "立即互动会关闭设置，请先应用要保留的修改"
        if self.story_blocker:
            for key, button in self.story_buttons.items():
                button.configure(state="disabled" if reasons[key] else "normal")
            if all(reasons.values()):
                hint = reasons["cup"]
        self.story_hint.configure(text=hint)

    def _build_footer(self, frame):
        controls = FormFrame(frame)
        controls.pack(side="bottom", fill="x", pady=(8, 0), before=self.notebook)
        self.revert_button = FormButton(controls, text="撤销修改", width=8, command=self.revert, state="disabled")
        self.apply_button = FormButton(controls, text="应用", width=6, command=self.apply,
                                       style="Apply.LuluSettings.TButton", default="active")
        self.close_button = FormButton(controls, text="关闭", width=6, command=self.close)
        self.close_button.pack(side="right")
        self.apply_button.pack(side="right", padx=6)
        self.revert_button.pack(side="right")
        slot = self.message_slot = FormFrame(controls, height=self.line*2+4)
        slot.pack(side="left", fill="both", expand=True)
        slot.pack_propagate(False)
        self.message = FormLabel(slot, foreground="#176144", anchor="w", width=1)
        self.message.pack(fill="both", expand=True)
        slot.bind("<Configure>", lambda event: self.message.configure(wraplength=max(1, event.width-4)))
        self._watch(self.error_var, self._show_message)
        self._watch(self.feedback_var, self._show_message)

    def _show_message(self, *_):
        error = self.error_var.get()
        feedback = self.feedback_var.get()
        hint = DRAFT_HINT if self.dirty else ""
        if self.unsaved:
            if not error:
                error = PROFILE_WARNING if self.profile_protected else "当前设置未保存，点应用重试"
            elif error not in (SAVE_WARNING, PROFILE_WARNING):
                warning = PROFILE_WARNING if self.profile_protected else "未保存，修正后点应用"
                error = f"{error}\n{warning}"
        text = error or feedback or hint
        color = "#a32828" if error else "#176144" if feedback else SUBTLE
        if self.message.cget("text") != text or str(self.message.cget("foreground")) != color:
            self.message.configure(text=text, foreground=color)
            self._place_message()

    def set_save_pending(self, pending, *, protected=False):
        """Reflect writes outside Apply without replacing the user's draft or its validation error."""
        if self.closed or (self.unsaved, self.profile_protected) == (pending, protected):
            return
        self.unsaved = pending
        self.profile_protected = protected
        if pending and self.feedback_var.get():
            self.feedback_var.set("")
        if self.error_var.get() in (SAVE_WARNING, PROFILE_WARNING):
            self.error_var.set("")
        self._show_message()

    def _wraps_footer(self, text):
        if self._compact_width is None or not text:
            return False
        buttons = (self.close_button, self.apply_button, self.revert_button)
        room = self._compact_width - sum(button.winfo_reqwidth() for button in buttons) - 16
        return self.body_font.measure(text) > room

    def _place_message(self):
        compact = self._compact_width is not None
        # A short hint shares the button row when there is enough room.
        rows = 2 if compact and (self.error_var.get() or self.unsaved) else 0
        if self.unsaved and self.error_var.get() not in ("", SAVE_WARNING, PROFILE_WARNING):
            # Keep both the field error and the failed save visible.
            rows = 4 if self.profile_protected else 3
        if not rows and self._wraps_footer(self.message.cget("text")):
            rows = 1
        if self._message_rows == rows:
            return
        self._message_rows = rows
        self.message_slot.pack_forget()
        if rows:
            self.message_slot.pack(side="top", fill="x", before=self.close_button)
        else:
            self.message_slot.pack(side="left", fill="both", expand=True)
        self.message_slot.configure(height=self.line*max(1 if compact else 2, rows)+4)

    def _page_key(self, name):
        if not self.closed:
            self.select_page(name)
            self.notebook.focus_set()
        return "break"

    def _adapt_width(self, area):
        initial = self._wide_width is None
        if initial:
            self._wide_width = max(page.body.winfo_reqwidth() for page in self.pages.values())
        # Reserve room for the frame, native borders and a vertical scrollbar.
        # Measure the original pages once so a narrower arrangement cannot
        # change the decision when the same screen is reported again.
        available = area.width - 50 - self.pages["appearance"].vertical.winfo_reqwidth()
        width = max(260, available) if available < self._wide_width else None
        if not initial and width == self._compact_width:
            return
        self._compact_width = width
        # A draft or save warning can make the vertical bar appear while
        # the pointer is over a preset or still dragging the slider.
        self.pages["appearance"].reserve_vertical_space(width is not None)
        narrow = width is not None and width < self.body_font.measure("橘"*18) + 42
        for name in ("appearance", "companion"):
            self.pages[name].body.configure(padding=(8, 14) if narrow else 14)
        for button, normal in ((self.close_button, 6), (self.apply_button, 6), (self.revert_button, 8)):
            button.configure(width=0 if width else normal)
        self._message_rows = None
        self._place_message()
        for note in self.companion_notes:
            note.configure(wraplength=width-36 if width is not None else self.line*21)
        self.mode_card.configure(wraplength=width-56 if width is not None else self.line*21)
        self.display_box.configure(width=20 if width else 28)
        for box in (self.frequency_box, self.preferred_box, self.less_box):
            box.configure(width=9 if narrow else 14)
        for button in self.story_buttons.values():
            button.configure(width=0 if narrow else "")
        presets = self.size_buttons[60].master
        presets.columnconfigure(5, weight=int(narrow), uniform="preset" if narrow else "")
        for index, button in enumerate(self.size_buttons.values()):
            button.configure(width=0 if width else 5)
            # Use three equal columns above two equal columns when five
            # percentage buttons would push the slider off the page.
            row, col = divmod(index, 3) if narrow else (0, index)
            span = (3 if row else 2) if narrow else 1
            button.grid_configure(row=row, column=col*span, columnspan=span, pady=2 if narrow else 0)
        self.reminders.adapt_width(width, narrow=narrow)
        self.window.update_idletasks()

    def _fit(self, area, root=None):
        window = self.window
        window.update_idletasks()
        self._adapt_width(area)
        natural_w = max(page.body.winfo_reqwidth() for page in self.pages.values())
        if self._compact_width is None:
            # Keep the initial width even though the overview's middle
            # column can now give up its extra space to a scrollbar.
            natural_w = max(self._wide_width, natural_w)
        natural_h = max(page.body.winfo_reqheight() for page in self.pages.values())
        if self._compact_width is not None:
            # The live countdown and its estimated time occupy two lines.
            # On first open the controller has not supplied those values yet.
            natural_h += self.reminders.countdown_space()
        # Measure the native tab strip with the window still hidden. The
        # requested size includes the notebook frame but not the OS caption.
        self.notebook.configure(width=natural_w, height=natural_h)
        window.update_idletasks()
        chrome_w = window.winfo_reqwidth()-natural_w
        chrome_h = window.winfo_reqheight()-natural_h
        # Win32 supplies the non-client insets even while withdrawn. Mapping
        # now would briefly show the unbounded layout at the desktop origin.
        show_after_fit = root is not None and window.tk.call("tk", "windowingsystem") == "win32"
        if root is not None and not show_after_fit:
            window.deiconify()
            window.update_idletasks()
        border = max(0, window.winfo_rootx()-window.winfo_x())
        caption = max(0, window.winfo_rooty()-window.winfo_y())
        max_width = area.width-2*border-chrome_w
        max_height = area.height-caption-border-chrome_h
        # Mode explanations and live reminders can add rows after mapping.
        # Reserve the bar in narrow layouts so a vertical scroll never hides
        # the right edge of a previously fitting control.
        if natural_h > max_height or self._compact_width is not None:
            natural_w += self.pages["appearance"].vertical.winfo_reqwidth()
        fitted_w, fitted_h = max(1, min(natural_w, max_width)), max(1, min(natural_h, max_height))
        self._fit_size_preview(fitted_h)
        if (fitted_w+chrome_w, fitted_h+chrome_h) != (window.winfo_reqwidth(), window.winfo_reqheight()):
            self.notebook.configure(width=fitted_w, height=fitted_h)
            window.update_idletasks()
        width, height = window.winfo_reqwidth()+2*border, window.winfo_reqheight()+caption+border
        origin = (Point(root.winfo_x()-width//2, root.winfo_y()-height//2) if root is not None
                  else Point(window.winfo_x(), window.winfo_y()))
        point = area.clamp(origin, width, height)
        # Keep the buttons still as validation takes a row from the viewport.
        window.geometry(f"{width-2*border}x{height-caption-border}+{point.x}+{point.y}")
        if show_after_fit:
            window.update_idletasks()
            window.deiconify()

    def _live_fields(self):
        yield self.frequency_var, LABELS[self.frequency_value]
        yield self.preferred_var, self.preferred_labels[self.behavior.preferred]
        yield self.less_var, self.less_labels[self.behavior.less]
        yield self.reduced_var, self.behavior.reduced_motion
        yield self.speech_var, self.behavior.speech_enabled
        for name, variable in self.mode_vars.items():
            yield variable, self.current_modes.get(name, False)
        yield from self.reminders.draft_fields(*self.current_reminders)

    def _watch_drafts(self):
        self.dirty = False
        variables = [self.size_var, self.display_var, self.confine_var, self.throw_var]
        self._desktop_fields = {str(variable) for variable in variables}
        variables.extend(variable for variable, _ in self._live_fields())
        for variable in variables:
            self._watch(variable, self._draft_changed)

    def _watch(self, variable, callback):
        self._traces.append((variable, variable.trace_add("write", callback)))

    def _release_traces(self, _event=None):
        if self._preview_job is not None:
            self.window.after_cancel(self._preview_job)
            self._preview_job = None
        # Tcl variable traces belong to the interpreter, not the Toplevel.
        # Bound callbacks otherwise retain the entire editor until Lulu exits.
        for variable, token in self._traces:
            variable.trace_remove("write", token)
        self._traces.clear()

    def _desktop_values(self):
        index = self.display_box.current()
        if index < 0:
            raise ValueError("No monitor selected")
        return (max(60, min(140, round(self.size_var.get()))), self.ids[index],
                self.confine_var.get(), self.throw_var.get())

    def _draft_changed(self, name, *_):
        if self.syncing:
            return
        if self.feedback_var.get():
            self.feedback_var.set("")
        if self.error_var.get():
            self.error_var.set("")
        self._refresh_dirty(desktop_only=name in self._desktop_fields)

    def _refresh_dirty(self, *, desktop_only=False):
        if not desktop_only:
            self.reminders.refresh_work_label()
            self.reminders.refresh_schedule()
            self._refresh_mode_summary()
        dirty = (self.display_box.current() < 0 or self._desktop_values() != self.current_desktop
                 or any(var.get() != applied for var, applied in self._live_fields()))
        if self.dirty != dirty:
            self.dirty = dirty
            self.revert_button.configure(state="normal" if dirty else "disabled")
        self._show_message()

    def revert(self):
        if self.closed:
            return
        if self.on_cancel_preview:
            self.on_cancel_preview()
        if self.closed:
            return
        self._restore_applied()
        self.reminders.preview_status.set("")
        self.error_var.set("")
        self.feedback_var.set(REVERTED_HINT)

    def _restore_applied(self):
        percent, display_id, confined, throwable = self.current_desktop
        display_id = self.region.display(display_id).id
        self.current_desktop = percent, display_id, confined, throwable
        self.syncing = True
        try:
            if self.display_box.current() != self.ids.index(display_id):
                self.display_box.current(self.ids.index(display_id))
                self._draw_size()
            if self.size_var.get() != percent:
                self.size_var.set(percent)
            if self.confine_var.get() != confined:
                self.confine_var.set(confined)
            if self.throw_var.get() != throwable:
                self.throw_var.set(throwable)
            for variable, applied in self._live_fields():
                if variable.get() != applied:
                    variable.set(applied)
        finally:
            self.syncing = False
        self._refresh_dirty()

    def _refresh_mode_summary(self):
        modes = {**self.current_modes, **{key: var.get() for key, var in self.mode_vars.items()}}
        frequency = self.frequency_var.get()
        reduced = self.reduced_var.get()
        interval = self.reminders.work_interval() if modes.get("work") else None
        pending = (modes != self.current_modes or frequency != LABELS[self.frequency_value]
                   or reduced != self.behavior.reduced_motion
                   or (modes.get("work") and interval != self.current_rest[0]))
        active = [label for name, label in (("quiet", "安静"), ("work", "工作"),
                                            ("paused", "暂停"), ("observation", "纯观赏"))
                  if modes.get(name)]
        details = []
        if reduced:
            details.append("减少动效")
        if modes.get("chase") is False:
            details.append("不追鼠标")
        elif active or reduced:
            details.append("暂不追鼠标")
        if modes.get("paused") or modes.get("quiet"):
            details.append("间隔提醒暂停")
        elif modes.get("work"):
            details.append("请检查休息间隔" if interval is None else
                           f"休息间隔 {interval} 分钟" if interval else "未开启休息提醒")
        if modes.get("observation"):
            details.append("从菜单栏恢复互动" if MACOS else "从托盘恢复互动")
        title = "应用后" if pending else "当前"
        text = " · ".join((title, "＋".join(active) if active else "日常陪伴", frequency + "频率"))
        if details:
            text += "\n" + " · ".join(details)
        if self.mode_summary.get() != text:
            self.mode_summary.set(text)
            self.mode_card.configure(background="#fff3df" if pending else "#e5f2ed",
                                     foreground="#804515" if pending else "#155c4c")

    def select_page(self, name):
        self.notebook.select(self.pages[name])

    def update_displays(self, region, display_id, *, fit=True):
        # The native drop-down retains a copy of the old list and commits
        # by index. Close it before an old index can select a different screen.
        box = self.display_box
        if box.instate(("pressed",)) and box.tk.call("info", "commands", "::ttk::combobox::Unpost"):
            popup_focused = str(box.tk.call("focus")).startswith(str(box) + ".")
            box.tk.call("::ttk::combobox::Unpost", box)
            if popup_focused:
                box.focus_set()
        self.region = region
        index = self.display_box.current()
        selected = self.ids[index] if 0 <= index < len(self.ids) else None
        percent, previous, confined, throwable = self.current_desktop
        actual = region.display(display_id).id
        self.ids = [display.id for display in region.displays]
        names = [f"{index+1}  {display.work.width} x {display.work.height}" + ("  主屏" if display.primary else "")
                 for index, display in enumerate(region.displays)]
        target = selected if selected != previous and selected in self.ids else actual
        self.syncing = True
        try:
            self.display_box.configure(values=names)
            self.display_box.current(self.ids.index(target))
        finally:
            self.syncing = False
        self.current_desktop = percent, actual, confined, throwable
        if hasattr(self, "reminders"):
            self._draw_size()
            if fit:
                self._fit(region.display(actual).work)
            self._refresh_dirty()

    def sync_live(self, options, interval, minutes, frequency, modes, behavior):
        self.refresh_stories()
        current = (options, interval, minutes)
        if (current == self.current_reminders and frequency == self.frequency_value
                and self.current_modes == modes and behavior == self.behavior):
            return
        # Menu changes must not overwrite fields the user is still editing.
        previous = {str(variable): value for variable, value in self._live_fields()}
        self.frequency_value = frequency
        self.current_modes = dict(modes)
        self.behavior = behavior
        self.current_reminders = current
        self.current_rest = interval, minutes
        self.reminders.options = options
        self.syncing = True
        try:
            for variable, value in self._live_fields():
                old = previous[str(variable)]
                if old != value and variable.get() == old:
                    variable.set(value)
        finally:
            self.syncing = False
        self._refresh_dirty()

    def apply(self):
        if self.closed:
            return
        try:
            reminders = self.reminders.values()
            if self.preferred_var.get() == self.less_var.get():
                self.feedback_var.set("")
                self.error_var.set(f"「{self.less_var.get()}」不能同时选为更喜欢和少出现")
                self.select_page("companion")
                self.window.update_idletasks()
                if self.closed:
                    return
                self.less_box.focus_set()
                self.less_box.event_generate("<<RevealInput>>")
                return
            desktop = self._desktop_values()
            frequency = self.frequency_keys[self.frequency_box.current()]
            behavior = BehaviorOptions(next(key for key, label in self.preferred_labels.items() if label == self.preferred_var.get()),
                                       next(key for key, label in self.less_labels.items() if label == self.less_var.get()),
                                       self.reduced_var.get(), self.speech_var.get())
            modes = {name: var.get() for name, var in self.mode_vars.items()}
        except ReminderInputError as error:
            self.feedback_var.set("")
            self.error_var.set(str(error))
            self.select_page("reminders")
            self.reminders.focus_input(error.variable)
            return
        except (ValueError, tk.TclError, IndexError, StopIteration):
            self.feedback_var.set("")
            self.error_var.set("请检查时间和整数间隔；更喜欢与少出现不能选择同一项。")
            return
        self.error_var.set("")
        if self.on_cancel_preview:
            self.on_cancel_preview()
        if self.closed:
            return
        has_changes = (desktop != self.current_desktop or frequency != self.frequency_value
                       or behavior != self.behavior or modes != self.current_modes
                       or reminders != self.current_reminders)
        retry = self.unsaved
        rejected = False
        try:
            with self.apply_scope():
                rejected = self._apply_changes(desktop, frequency, behavior, modes, reminders)
        except PreferencesError:
            self.unsaved = True
        else:
            self.unsaved = False
        if self.closed:
            return
        self.refresh_stories()
        self._restore_applied()
        if self.unsaved:
            self.feedback_var.set("")
            self.error_var.set(PROFILE_WARNING if self.profile_protected else SAVE_WARNING)
        elif rejected:
            self.feedback_var.set("")
            self.error_var.set("未能切换纯观赏，请检查菜单栏" if MACOS else "未能切换纯观赏，请检查系统托盘")
        elif retry:
            self.feedback_var.set("设置已保存")
        else:
            self.feedback_var.set("设置已应用" if has_changes else "没有待应用的修改")

    def _apply_changes(self, desktop, frequency, behavior, modes, reminders):
        if desktop != self.current_desktop:
            applied = self.on_apply(*desktop)
            if self.closed:
                return
            percent, requested, confined, throwable = desktop
            display_id = applied if isinstance(applied, str) else requested
            self.current_desktop = percent, self.region.display(display_id).id, confined, throwable
        if frequency != self.frequency_value and self.on_frequency:
            self.on_frequency(frequency)
            if self.closed:
                return
            self.frequency_value = frequency
        if behavior != self.behavior and self.on_behavior:
            self.on_behavior(behavior)
            if self.closed:
                return
            self.behavior = behavior
        rejected = False
        if modes != self.current_modes and self.on_modes:
            changed = {name: value for name, value in modes.items() if value != self.current_modes[name]}
            actual = self.on_modes(changed)
            if self.closed:
                return
            self.current_modes = actual if isinstance(actual, dict) else modes
            rejected = self.current_modes.get("observation") != modes.get("observation")
            for name, value in self.current_modes.items():
                if name in self.mode_vars:
                    self.mode_vars[name].set(value)
        if reminders != self.current_reminders:
            if self.on_reminders:
                self.on_reminders(*reminders)
            elif reminders[1:] != self.current_rest and self.on_rest_settings:
                self.on_rest_settings(*reminders[1:])
            self.current_reminders = reminders
            self.current_rest = reminders[1:]
            self.reminders.options = reminders[0]
        return rejected

    def close(self, *, escape=False):
        if not self.closed and self.window.winfo_exists():
            self.closed = True
            self.reminders.closed = True
            self._release_traces()
            if self.on_close:
                self.on_close()
            if escape:
                # Return focus before tearing down all the form controls.
                # Give a queued Escape release its normal event-loop turn.
                owner = self.window.master
                if owner.winfo_viewable() and not self.current_modes.get("observation"):
                    owner.focus_set()
                self.window.withdraw()
                owner.after_idle(self.window.destroy)
            else:
                self.window.destroy()
