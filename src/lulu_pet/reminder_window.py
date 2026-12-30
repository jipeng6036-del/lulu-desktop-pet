"""Nonmodal life reminders with independently actionable rows."""

from dataclasses import dataclass
import logging
import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from lulu_pet.displays import Rect, beside_pet
from lulu_pet.movement import Point
from lulu_pet.reminder_surface import (
    INK, PAPER, SHELL, ImageTk, PillButton, RoundedSurface, RowClicks, illustration, round_window,
)
from lulu_pet.window_styles import (
    MACOS, UI_FONT, bind_escape, bind_form_repeats, own_overlay_window, set_noactivate, set_tool_window,
)

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PromptLayout:
    width: int
    card_width: int
    title: int
    message: int
    action: int
    padding: int
    art: int
    height_fraction: float


LAYOUTS = {
    "compact": PromptLayout(370, 370, 15, 10, 10, 13, 64, .39),
    "prominent": PromptLayout(612, 612, 20, 12, 11, 17, 94, .42),
    "large": PromptLayout(1040, 1040, 27, 15, 12, 27, 138, .54),
}
SNOOZE_ACTIONS = (("5 分钟", "later5"), ("10 分钟", "later"), ("15 分钟", "later15"))
# Optional phrase boundaries for narrow cards. Wide cards use one line.
KIND_CONTENT = {
    "water": ("喝水时间", "#bdeee3", "#166259", "喝过了", "rest-cup-hold",
              ("噜噜陪你\n喝一小口水吧", "水杯准备好啦，\n喝一点吧", "喝口水\n再继续呀")),
    "toilet": ("起身一下", "#ffddb3", "#8b4c27", "去一下", "rest-stretch",
               ("要不要去趟\n洗手间？", "去洗手间\n歇一小会儿？", "起来走两步，\n回来再继续")),
    "rest": ("工作休息", "#e3d8fb", "#634797", "一起休息", "nest-doze",
             ("先歇一下，\n噜噜在这里等你", "一起伸个\n懒腰吧", "休息一下\n再继续呀")),
    "look_far": ("远眺一下", "#c7e5ff", "#265d91", "看过了", "look-far",
                 ("抬起眼睛，\n看看远处吧", "让眼睛去远处\n歇一会儿", "看看远处，\n再回来继续呀")),
    "move": ("起来活动", "#fbd8d3", "#8b4350", "现在活动", "rest-stretch",
             ("起来\n伸伸腰吧", "一起活动一下\n肩膀吧", "起来走两步\n再继续呀")),
    "meal": ("吃饭时间", "#ffe8af", "#79561c", "知道啦", None,
             ("到你设定的\n吃饭时间啦",)),
    "work_end": ("收工时间", "#d3e1ff", "#485589", "知道啦", None,
                 ("到你设定的\n收工时间啦",)),
}
PRIVATE_TOILET_TEXT = ("起身\n休息一下？", "起来走两步，\n回来再继续", "噜噜陪你\n活动一下")


def reminder_label(kind, private=False, variant=0, *, font=None, width=None):
    choices = PRIVATE_TOILET_TEXT if kind == "toilet" and private else KIND_CONTENT[kind][5]
    phrases = choices[variant % len(choices)]
    text = phrases.replace("\n", "")
    if font is not None and width is not None and font.measure(text) > width:
        if all(font.measure(line) <= width for line in phrases.splitlines()):
            return phrases
    return text


class ReminderWindow:
    def __init__(self, root, on_response, standard=False, title="噜噜生活提醒",
                 display_size="prominent", display_position="top_center", asset_root=None, on_dismiss=None):
        self.root, self.on_response = root, on_response
        self.on_dismiss = on_dismiss
        self.standard = standard
        self.display_size = display_size
        self.display_position = display_position
        self.banner = display_position == "top_center" and display_size == "large"
        self.clips = None
        if asset_root and ImageTk is not None:
            from lulu_pet.clip_library import ClipLibrary

            self.clips = ClipLibrary(asset_root/"clips")
        self.illustrations, self.illustration_widgets = {}, {}
        self.window = tk.Toplevel(root)
        try:
            self._build(title)
        except (OSError, tk.TclError):
            self.window.destroy()
            if self.clips is not None:
                self.clips.close()
            raise

    def _build(self, title):
        self.window.withdraw()
        self.window.title(title)
        self.window.overrideredirect(not self.standard)
        self.window.attributes("-topmost", True)
        set_tool_window(self.window, not self.standard)
        self.window.resizable(False, False)
        self.rim = 2
        self.shell = RoundedSurface(self.window, 23, fill=SHELL)
        self.shell.pack(fill="both", expand=True)
        host = tk.Frame(self.shell, background=SHELL)
        host.pack(fill="both", expand=True, padx=self.rim, pady=self.rim)
        self.canvas = tk.Canvas(host, background=SHELL, highlightthickness=0, borderwidth=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(host, orient="vertical", command=self.canvas.yview, takefocus=False)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.frame = tk.Frame(self.canvas, background=SHELL)
        self.content = self.canvas.create_window(0, 0, window=self.frame, anchor="nw")
        self.window.bind("<MouseWheel>", self._scroll)
        self.text_font = tkfont.Font(self.window, family=UI_FONT)
        self.button_font = tkfont.Font(self.window, family=UI_FONT)
        self.done_font = tkfont.Font(self.window, family=UI_FONT, weight="bold")
        self.title_font = tkfont.Font(self.window, family=UI_FONT, weight="bold")
        self.buttons, self.labels, self.titles, self.cards = {}, {}, {}, {}
        self.snooze_buttons, self.snooze_rows = {}, {}
        self.open_snooze = self.leave_job = None
        self.key = None
        self._pair_height = None
        self._return_held = False
        self.visible = self.closed = False
        self.geometry = None
        self.follow_anchor = None
        self.region = self.measurement = None
        self.region_job = None
        self.region_retry_ms = 250
        self.frame_padding = (0, 0)
        self.window.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.window.bind("<Configure>", self._round_borderless)
        self.window.bind("<Map>", self._round_borderless)
        self.window.bind("<Leave>", self._mouse_leave)
        self.window.bind("<Enter>", self._mouse_enter)
        self.window.bind("<ButtonPress-1>", lambda event: self._mouse_press(event.widget))
        bind_form_repeats(self.window)
        if self.standard:
            bind_escape(self.root, self.window, self.escape)
            self.window.bind("<Return>", self._accept_primary)
            self.window.bind("<KP_Enter>", self._accept_primary)
            self.window.bind("<KeyRelease-Return>", self._release_return)
            self.window.bind("<KeyRelease-KP_Enter>", self._release_return)
            self.window.bind("<KeyRelease-space>", self._release_space)
            self.window.bind("<FocusOut>", self._focus_out, add="+")
            self.window.bind("<Prior>", lambda event: self._scroll_pages(-1))
            self.window.bind("<Next>", lambda event: self._scroll_pages(1))

    def _accept_primary(self, event):
        if self.visible and self.key:
            if self._return_held:
                return "break"
            self._return_held = True
            command = event.widget if isinstance(event.widget, PillButton) else self.buttons[self.key[0][0], "done"]
            command.invoke()
            return "break"

    def _release_return(self, _event):
        self._return_held = False

    def _release_space(self, _event):
        if self.key is not None:
            self._clicks.space_owner = None

    def _focus_out(self, event):
        # A row being replaced also generates FocusOut. Only disarm when
        # the user leaves the window and key-up could go to another app.
        if event.widget is self.window:
            focus = str(self.window.tk.call("focus"))
            if focus != str(self.window) and not focus.startswith(str(self.window)+"."):
                self._return_held = False
                self._release_space(event)

    def escape(self, _event=None):
        """Collapse the time choices before skipping the outstanding rows."""
        if self.open_snooze:
            self._close_snooze(restore_focus=True)
        else:
            self.dismiss()
        return "break"

    def dismiss(self):
        if self.closed or not self.visible or self.key is None:
            return
        kinds, token, *_ = self.key
        if self.on_dismiss:
            self.on_dismiss(kinds, token)
            return
        for kind in kinds:
            if self.closed:
                return
            self.on_response(kind, "skip", token)
        self.hide()

    def _illustration(self, kind, size, tint, accent):
        if ImageTk is None:
            return None
        clip_name = KIND_CONTENT[kind][4]
        frame = self.clips.frame(clip_name, 0) if self.clips and clip_name else None
        if frame is None and kind == "look_far" and self.clips:
            frame = self.clips.frame("rest-look", 0)
        if frame is None and clip_name:
            return None
        image = illustration(size, kind, frame, tint, accent)
        self.illustrations[kind] = ImageTk.PhotoImage(image, master=self.window)
        return self.illustrations[kind]

    def _scroll(self, event):
        if self.scrollbar.winfo_ismapped() and event.delta:
            steps = max(1, abs(event.delta) if MACOS else abs(event.delta)//120)
            self.canvas.yview_scroll(-steps if event.delta > 0 else steps, "units")

    def _scroll_pages(self, direction):
        if self.scrollbar.winfo_ismapped():
            self.canvas.yview_scroll(direction, "pages")
        return "break"

    def _control_focused(self, kind, widget):
        if self.open_snooze and self.open_snooze != kind:
            self._close_snooze()
            self.window.update_idletasks()
        self._reveal(widget)

    def _reveal(self, widget):
        if not self.scrollbar.winfo_ismapped():
            return
        top = self.canvas.canvasy(0)
        height = self.canvas.winfo_height()
        y = top + widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = y + widget.winfo_height()
        if y < top:
            self.canvas.yview_moveto(max(0, y-2)/self.frame.winfo_height())
        elif bottom > top+height:
            self.canvas.yview_moveto((bottom-height+2)/self.frame.winfo_height())

    def _action(self, parent, kind, token, text, response, accent, tint, px):
        role = "primary" if response == "done" else "skip" if response == "skip" else "secondary"
        font = self.done_font if role == "primary" else self.button_font
        command = (lambda: self._toggle_snooze(kind)) if response == "expand" else (
            lambda: self._respond(kind, response, token))
        button = PillButton(parent, text, font, role, accent, tint, px, self.standard, command,
                            kind=kind, response=response, clicks=self._clicks)
        button.bind("<FocusIn>", lambda event: self._control_focused(kind, event.widget), add=True)
        if response == "expand":
            self.snooze_buttons[kind] = button
        else:
            self.buttons[kind, response] = button
        return button

    def _respond(self, kind, response, token):
        if self.visible and self.key and self.key[1] == token and kind in self.key[0]:
            self._close_snooze(restore_focus=True)
            return self.on_response(kind, response, token)

    def _toggle_snooze(self, kind):
        if not self.visible:
            return
        if self.open_snooze == kind:
            self._close_snooze()
            return
        self._close_snooze(relayout=False)
        self._expand_snooze(kind)
        self._measure()
        self.window.update_idletasks()
        if self.key[0][0] == kind and self.canvas.yview()[0] > 0:
            self.canvas.yview_moveto(0)
            self.window.update_idletasks()
        # Even the first card can exceed a short work area once expanded.
        self._reveal(self.snooze_rows[kind][0])

    def _expand_snooze(self, kind):
        self.open_snooze = kind
        row, gap = self.snooze_rows[kind]
        row.pack(anchor="w", pady=(gap, 0))
        self.snooze_buttons[kind].configure(text="稍后 ▴")

    def _close_snooze(self, *, relayout=True, restore_focus=False):
        self._mouse_enter(None)
        kind = self.open_snooze
        if kind is None:
            return
        self.open_snooze = None
        row, _ = self.snooze_rows[kind]
        if restore_focus and self.window.focus_get() in row.winfo_children():
            self.snooze_buttons[kind].focus_set()
        for button in row.winfo_children():
            button.cancel()
        row.pack_forget()
        self.snooze_buttons[kind].configure(text="稍后 ▾")
        if relayout:
            self._measure()
            if self.key[0][0] == kind:
                self.canvas.yview_moveto(0)
            self.window.update_idletasks()
            self._reveal(self.snooze_buttons[kind])

    def _mouse_press(self, widget):
        if self.open_snooze and widget is not self.snooze_buttons[self.open_snooze]:
            self._close_snooze()

    def _mouse_enter(self, _event):
        if self.leave_job is not None:
            self.window.after_cancel(self.leave_job)
            self.leave_job = None

    def _mouse_leave(self, event):
        if self.open_snooze and not (
            self.window.winfo_rootx() <= event.x_root < self.window.winfo_rootx()+self.window.winfo_width()
            and self.window.winfo_rooty() <= event.y_root < self.window.winfo_rooty()+self.window.winfo_height()
        ):
            self._mouse_enter(None)

            def close():
                self.leave_job = None
                if self.standard and self.open_snooze:
                    row, _ = self.snooze_rows[self.open_snooze]
                    if self.window.focus_get() in row.winfo_children():
                        # Moving the pointer away must not dismiss the
                        # duration a keyboard user is still choosing.
                        return
                self._close_snooze(restore_focus=True)

            self.leave_job = self.window.after(160, close)

    def _round_borderless(self, event=None):
        if (self.standard or os.name != "nt" or self.key is None or self.closed
                or self.region_job is not None or event is not None and event.widget is not self.window):
            return
        width, height = self.window.winfo_width(), self.window.winfo_height()
        radius = min(round(23*self.key[-1]), width//2, height//2)
        region = width, height, radius
        if radius and region != self.region:
            self.region = region
            try:
                round_window(self.window, *region)
            except (OSError, tk.TclError) as error:
                # Configure runs outside show(). A stale region can clip all
                # new rows, so retry even when Windows sends no more resizes.
                self.region = None
                self.region_job = self.window.after(self.region_retry_ms, self._retry_region)
                self.region_retry_ms = min(2000, 2*self.region_retry_ms)
                LOGGER.warning("Will retry the reminder's window region: %s", error)
            else:
                self.region_retry_ms = 250

    def _retry_region(self):
        self.region_job = None
        if self.visible:
            self._round_borderless()

    def _cancel_region_retry(self):
        if self.region_job is not None:
            self.window.after_cancel(self.region_job)
            self.region_job = None
        self.region_retry_ms = 250

    def _build_row(self, kind, token, private, snooze, layout, width, scale):
        def px(value):
            return round(value*scale)

        logical_width = width/scale
        dense = logical_width < 290
        inline = logical_width >= (760 if self.display_size == "large" else 540)
        padding = px(7 if dense else layout.padding if inline else min(layout.padding, 14))
        gap = px(2 if dense else 6)
        art_size = px(42 if dense else layout.art if inline else min(layout.art, 78))
        title, tint, accent, done, _, _ = KIND_CONTENT[kind]
        shell_inset = px(4 if dense else 7 if self.display_size != "large" else 13)
        card_inset = shell_inset if self.banner else max(shell_inset, (width-px(layout.card_width))//2)
        card_width = width-2*card_inset
        card = RoundedSurface(self.frame, px(16 if dense else 21))
        card.pack(fill="x", padx=card_inset, pady=(shell_inset, 0))
        self.cards[kind] = card

        body = tk.Frame(card, background=PAPER)
        body.pack(fill="x", padx=padding, pady=padding)
        body.columnconfigure(1, weight=1)
        image = self._illustration(kind, art_size, tint, accent)
        art_gap = px(6 if dense else 12)
        if image is not None:
            art = tk.Label(body, image=image, background=PAPER, borderwidth=0, padx=0, pady=0)
            art.grid(row=0, column=0, sticky="w", padx=(0, art_gap))
            self.illustration_widgets[kind] = art

        copy = tk.Frame(body, background=PAPER)
        copy.grid(row=0, column=1, sticky="ew")
        header = tk.Label(copy, text=title, font=self.title_font, background=PAPER, foreground=accent,
                          padx=0, pady=0, borderwidth=0)
        header.pack(anchor="w", pady=(0, px(2)))
        self.titles[kind] = header

        actions = tk.Frame(body, background=PAPER)
        main = tk.Frame(actions, background=PAPER)
        # An expanded list of times can be wider than the original buttons.
        # Anchor both to the same edge so it never slides "skip" under a click.
        main.pack(anchor="e" if inline else "w")
        main_buttons = [self._action(main, kind, token, done, "done", accent, tint, px)]
        if snooze:
            main_buttons.append(self._action(main, kind, token, "稍后 ▾", "expand", accent, tint, px))
        main_buttons.append(self._action(main, kind, token, "跳过", "skip", accent, tint, px))
        for index, button in enumerate(main_buttons):
            button.pack(side="left", padx=(gap if index else 0, 0))
        actions_width = sum(button.width for button in main_buttons)+gap*(len(main_buttons)-1)
        if snooze:
            # The rectangular button backdrops must stay inside the rounded
            # fill, including at the two ends of a dense high-DPI strip.
            inset = px(5) if dense else gap
            options = RoundedSurface(actions, px(9 if dense else 14), outside=PAPER, fill="#f1f3f5")
            choices = [self._action(options, kind, token, text, response, accent, tint, px)
                       for text, response in snooze]
            for index, button in enumerate(choices):
                button.pack(side="left", padx=(gap if index else inset, inset if index == len(choices)-1 else 0),
                            pady=inset)
            options_width = sum(button.width for button in choices)+(len(choices)-1)*gap+2*inset
            actions_width = max(actions_width, options_width)
            self.snooze_rows[kind] = options, gap

        art_width = art_size+art_gap if image is not None else 0
        available = card_width-2*padding-art_width
        wraplength = max(px(35), available-(actions_width+2*gap if inline else 0))
        message = reminder_label(kind, private, token-1, font=self.text_font, width=wraplength)
        label = tk.Label(copy, text=message, wraplength=wraplength,
                         font=self.text_font, background=PAPER, foreground=INK,
                         anchor="w", justify="left", padx=0, pady=0, borderwidth=0)
        label.pack(anchor="w")
        self.labels[kind] = label
        if inline:
            actions.grid(row=0, column=2, sticky="e", padx=(2*gap, 0))
            self._inline_actions.append((actions, 2*gap))
            return body, copy, main
        elif available >= actions_width and image is not None:
            art.grid_configure(rowspan=2)
            actions.grid(row=1, column=1, sticky="w", pady=(gap, 0))
        else:
            actions.grid(row=1, column=0, columnspan=2, sticky="w", pady=(gap, 0))

    def _fit_pair(self, rows, height, scale):
        """Shrink only art and vertical padding when both complete rows can fit."""
        if len(self.illustration_widgets) != 2 or not all(rows):
            return
        self.window.update_idletasks()
        natural = self.frame.winfo_reqheight()
        if natural <= height:
            return
        gutters = natural - sum(card.winfo_reqheight() for card in self.cards.values())
        room = (height-gutters)//2
        content = max(widget.winfo_reqheight() for _, copy, main in rows for widget in (copy, main))
        minimum = round(7*scale)
        if room < content+2*minimum:
            return
        # Keep both pictures at least as tall as the text. A small deficit
        # can be made up entirely from the original vertical margins.
        art = next(iter(self.illustrations.values())).height()
        padding = min((room-content)//2, max(minimum, round(room*.11), (room-art)//2))
        size = min(art, room-2*padding)
        for (kind, widget), (body, _, _) in zip(self.illustration_widgets.items(), rows):
            body.pack_configure(pady=padding)
            if size < art:
                tint, accent = KIND_CONTENT[kind][1:3]
                widget.configure(image=self._illustration(kind, size, tint, accent))

    def show(self, kinds, token, area, private=False, *, no_snooze=(), snooze_choices=None):
        if self.closed:
            return
        if not kinds:
            self.hide()
            return
        if not self.visible:
            own_overlay_window(self.window, self.root)
            if not self.standard:
                set_noactivate(self.window)

        allowed = snooze_choices or {}
        actions = tuple(() if kind in no_snooze else tuple(
            item for item in SNOOZE_ACTIONS if kind not in allowed or item[1] in allowed[kind]
        ) for kind in kinds)
        self._layout(kinds, token, area, private, actions)
        if not self.visible:
            self.canvas.yview_moveto(0)
            self.window.deiconify()
            self.visible = True
            if self.standard:
                # A withdrawn Tk window can report its initial screen offset
                # as hundreds of pixels of chrome. Measure only once mapped.
                self.window.update_idletasks()
                if self._read_frame_padding():
                    self._layout(kinds, token, area, private, actions)

    def _read_frame_padding(self):
        padding = (max(0, self.window.winfo_rootx()-self.window.winfo_x()),
                   max(0, self.window.winfo_rooty()-self.window.winfo_y()))
        changed = padding != self.frame_padding
        self.frame_padding = padding
        return changed

    def _next_focus(self, kinds):
        if not self.standard or not self.visible:
            return None
        current = self.window.focus_get()
        if not isinstance(current, PillButton) or current.winfo_toplevel() is not self.window:
            return None
        if current.kind in kinds and tuple(kinds) != self.key[0]:
            # An external change to other rows starts at the new first item.
            # Only hand off an action when its own row was just answered.
            return None
        index = self.key[0].index(current.kind)
        kind = current.kind if current.kind in kinds else kinds[min(index, len(kinds)-1)]
        return kind, current.response, current.key_down

    def _layout(self, kinds, token, area, private, actions, *, side_width=None):
        layout = LAYOUTS[self.display_size]
        scale = max(1.0, float(self.window.tk.call("tk", "scaling"))/(96/72))
        border, caption = self.frame_padding
        available_width = max(1, area.width-2*border)
        side_margin = min(24, max(0, (available_width-round(230*scale))//2))
        width = available_width if self.banner else min(available_width-2*side_margin, round(layout.width*scale))
        if side_width is not None:
            width = min(width, side_width)
        elif (self.display_position == "pet" and self.measurement and self.measurement[0] == area
              and self.measurement[3:] == self.frame_padding and self.key[1] == token and self.key[-1] == scale):
            # Keep the current offer stable while Lulu moves. A new offer or
            # a different work area starts at the requested size again.
            width = min(width, self.measurement[1])
        scroll_width = self.scrollbar.winfo_reqwidth()
        client_width = max(1, width-2*self.rim)
        row_width = max(1, client_width-(scroll_width if len(kinds) > 1 else 0))
        key = tuple(kinds), token, private, actions, row_width, scale
        pair_height = (round(area.height*layout.height_fraction)-caption-border-2*self.rim
                       if len(kinds) == 2 else None)
        changed = key != self.key or pair_height != self._pair_height
        if changed:
            if self.key is None or self.key[1] != token or not self.visible:
                self.follow_anchor = None
                self._clicks = RowClicks()
                focus = None
            else:
                focus = self._next_focus(kinds)
            # A delay may stop fitting before midnight during this prompt.
            # Keep the other choices open without extending the offer.
            expanded = self.open_snooze if self.key and self.key[:3] == key[:3] else None
            self.shell.radius = round(23*scale)
            self._close_snooze(relayout=False)
            for widget in self.frame.winfo_children():
                widget.destroy()
            self.buttons, self.labels, self.titles, self.cards = {}, {}, {}, {}
            self.snooze_buttons, self.snooze_rows = {}, {}
            self.illustrations, self.illustration_widgets = {}, {}
            self._inline_actions = []
            logical_width = row_width/scale
            dense = logical_width < 290
            narrow = logical_width < 540
            self.title_font.configure(size=min(layout.title, 12 if dense else 17) if narrow else layout.title)
            self.text_font.configure(size=min(layout.message, 10 if dense else 12) if narrow else layout.message)
            self.button_font.configure(size=min(layout.action, 9 if dense else 11) if narrow else layout.action)
            self.done_font.configure(size=self.button_font.cget("size"))
            rows = [self._build_row(kind, token, private, choices, layout, row_width, scale)
                    for kind, choices in zip(kinds, actions)]
            tk.Frame(self.frame, height=round((4 if dense else 7 if not self.banner else 13)*scale),
                     background=SHELL).pack(fill="x")
            self._pair_height = pair_height
            if pair_height is not None:
                self._fit_pair(rows, pair_height, scale)
            if expanded in self.snooze_rows:
                self._expand_snooze(expanded)
            self.key = key
        measurement = area, width, row_width, border, caption
        if changed or measurement != self.measurement:
            self.measurement = measurement
            self._measure()
        elif self.visible and self.display_position == "pet":
            self._place(area, width, self.window.winfo_height())
        if changed:
            self.canvas.yview_moveto(0)
            if focus is not None:
                kind, response, space_down = focus
                available = kind == self.open_snooze or response in ("done", "skip")
                button = self.buttons.get((kind, response)) if available else None
                if button is None:
                    button = self.snooze_buttons.get(kind, self.buttons[kind, "skip"])
                self.window.update_idletasks()
                button.focus_set()
                # Only the original row and action can receive a held Space.
                # A replacement under focus must ignore repeats until key-up.
                if space_down:
                    button.restore_space_press()
                self._reveal(self.cards[kind])
                self._reveal(button)
            elif self.open_snooze:
                self._reveal(self.snooze_rows[self.open_snooze][0])

    def _measure(self):
        area, width, row_width, border, caption = self.measurement
        self.window.update_idletasks()
        height = self.frame.winfo_reqheight()
        layout = LAYOUTS[self.display_size]
        first_card = self.cards[self.key[0][0]]
        first = first_card.winfo_reqheight() + 2*int(first_card.pack_info()["pady"][0])
        chrome = caption+border+2*self.rim
        max_height = max(1, min(area.height-chrome,
                                max(first, round(area.height*layout.height_fraction)-chrome)))
        visible_height = min(height, max_height)
        if height > visible_height:
            self.scrollbar.pack(side="right", fill="y")
            canvas_width = row_width
        else:
            self.scrollbar.pack_forget()
            canvas_width = width-2*self.rim
        # Keep the space budgeted for the scrollbar when it is hidden.
        # The paper can grow without the buttons jumping on expansion.
        for actions, gap in self._inline_actions:
            actions.grid_configure(padx=(gap, max(0, canvas_width-row_width)))
        self.canvas.configure(width=canvas_width, height=visible_height,
                              scrollregion=(0, 0, canvas_width, height))
        self.canvas.itemconfigure(self.content, width=canvas_width, height=height)
        self._place(area, width, visible_height+2*self.rim)

    def _place(self, area, width, height):
        border, caption = self.frame_padding
        outer_width, outer_height = width+2*border, height+caption+border
        if self.banner:
            x, y = area.x, area.y
        elif self.display_position == "pet":
            actor = Rect(self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width(), self.root.winfo_height())
            anchor = beside_pet(area, actor, outer_width, outer_height, previous=self.follow_anchor)
            if actor.overlap(Rect(anchor.x, anchor.y, outer_width, outer_height)):
                # Only reflow when even the best full-size placement covers
                # Lulu. Allow for the window frame and a vertical scrollbar.
                kinds, token, private, actions, _, scale = self.key
                room = max(actor.x-area.x, area.right-actor.right)-8-2*border
                minimum = round(230*scale)+2*self.rim
                if len(kinds) > 1 or self.scrollbar.winfo_manager():
                    minimum += self.scrollbar.winfo_reqwidth()
                if minimum <= room < width:
                    # A width that also fits beside a centered pet stays
                    # usable as the pet moves from one side to the other.
                    centered = (area.width-actor.width)//2-8-2*border
                    return self._layout(kinds, token, area, private, actions,
                                        side_width=min(room, max(minimum, centered)))
            x, y = anchor.x, anchor.y
            self.follow_anchor = Rect(x, y, outer_width, outer_height)
        else:
            y = (area.y+(area.height-outer_height)//2 if self.display_position == "center"
                 else area.y+max(16, area.height//20))
            x = (area.right-outer_width-24 if self.display_position == "top_right"
                 else area.x+(area.width-outer_width)//2)
        position = area.clamp(Point(x, y), outer_width, outer_height)
        geometry = f"{width}x{height}+{position.x}+{position.y}"
        if geometry != self.geometry:
            self.window.geometry(geometry)
            self.geometry = geometry

    def hide(self):
        if not self.closed:
            self._cancel_region_retry()
            self._return_held = False
            if self.key is not None:
                self._clicks.last = None
            self._close_snooze(relayout=False)
            for button in (*self.buttons.values(), *self.snooze_buttons.values()):
                button.cancel()
            self.measurement = None
            self.follow_anchor = None
            self.window.withdraw()
            self.visible = False

    def close(self, *, defer_destroy=False):
        if not self.closed:
            self._cancel_region_retry()
            self._mouse_enter(None)
            self.closed = True
            self.visible = False
            # A preview owns this window and supplies its bound response
            # method. Break that cycle before releasing the window's images.
            self.on_response = self.on_dismiss = None
            if defer_destroy:
                self.window.withdraw()
                self.root.after_idle(self.window.destroy)
            else:
                self.window.destroy()
            if self.clips is not None:
                self.clips.close()
