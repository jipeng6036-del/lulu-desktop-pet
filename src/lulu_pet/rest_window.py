"""Nonactivating controls for a rest session on the pet's current display."""

import os
import tkinter as tk

from lulu_pet.movement import Point
from lulu_pet.reminder_surface import PAPER, SHELL, RoundedSurface, round_window
from lulu_pet.settings_page import FormButton, form_fonts
from lulu_pet.window_styles import forward_overlay_close, own_overlay_window, set_noactivate, set_tool_window


class RestWindow:
    def __init__(self, root, on_choice):
        self.root, self.on_choice = root, on_choice
        body, emphasis = form_fonts(root)
        self.line = body.metrics("linespace")
        self.header_width = emphasis.measure("休息已暂停") + 6*emphasis.measure("0") + 12
        self.window = tk.Toplevel(root)
        try:
            self._build(emphasis)
        except (OSError, tk.TclError):
            self.window.destroy()
            raise

    def _build(self, emphasis):
        forward_overlay_close(self.window, self.root)
        self.window.withdraw()
        self.window.title("噜噜休息陪伴")
        self.window.overrideredirect(True)
        self.window.wm_attributes("-topmost", True)
        self.window.configure(background=SHELL)
        set_tool_window(self.window)
        self.radius = max(14, round(self.line*.78))
        self.shell = RoundedSurface(self.window, self.radius)
        self.shell.pack(fill="both", expand=True)
        self.frame = tk.Frame(self.shell, background=PAPER, padx=self.radius-5, pady=round(self.line*.55)-5)
        self.frame.pack(fill="both", expand=True, padx=5, pady=5)
        self.frame.columnconfigure(0, weight=1)
        self.text = tk.StringVar(master=self.window)
        self.countdown = tk.StringVar(master=self.window)
        self.heading = tk.Label(self.frame, textvariable=self.text, font=emphasis, bg=PAPER, anchor="w")
        self.heading.grid(row=0, column=0, sticky="ew")
        self.clock = tk.Label(self.frame, textvariable=self.countdown, font=emphasis, bg=PAPER, anchor="e", width=6)
        self.progress = tk.Canvas(self.frame, width=1, height=max(4, self.line//5),
                                  bg="#dfe8e4", highlightthickness=0, takefocus=False)
        self.fill = self.progress.create_rectangle(0, 0, 0, 0, outline="")
        self.progress.bind("<Configure>", self._paint_remaining)
        self.controls = tk.Frame(self.frame, bg=PAPER)
        self.controls.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(self.line//3, 0))
        self.buttons = [
            FormButton(self.controls, width=0, takefocus=False, command=lambda i=i: self._choose(i))
            for i in range(3)
        ]
        self._pressed = self._clicked = None
        for button in self.buttons:
            button.bind("<ButtonPress-1>", self._press)
            button.bind("<Double-ButtonPress-1>", self._repeat_press)
            button.bind("<ButtonRelease-1>", self._release)
        self.options = ()
        self.fraction = 1.0
        self._region_size = None
        self.visible = self.closed = False
        self.mode = self.geometry = self._layout_key = None
        self.width = self.height = 1

    def _choose(self, index):
        if self.visible and not self.closed and index < len(self.options):
            self.on_choice(self.options[index][1])

    def _press(self, event):
        self._pressed = event.widget
        self._clicked = None

    def _repeat_press(self, event):
        # A double click on Start must not press Pause in the same spot.
        # A drag off the button, however, did not activate the first click.
        if event.widget is self._clicked:
            return "break"
        self._press(event)

    def _release(self, event):
        button = event.widget
        if button is not self._pressed:
            button.state(["!pressed"])
            return "break"
        self._pressed = None
        if button.instate(["pressed", "!disabled"]):
            self._clicked = button

    def _cancel_press(self):
        if self._pressed is not None:
            self._pressed.state(["!pressed"])
            self._pressed = None

    def _paint_remaining(self, _event=None):
        width = self.progress.winfo_width()
        self.progress.coords(self.fill, 0, 0, round(width*self.fraction), self.progress.winfo_height())

    def _layout(self, mode, suspended, area):
        # Tray commands can relabel a button before its mouse-up arrives.
        self._cancel_press()
        accent = "#8b4c27" if suspended else "#185d56"
        usable = max(1, area.width - 2*self.radius)
        compact = self.header_width > usable
        self.heading.configure(foreground=accent, wraplength=max(1, usable-4))
        self.heading.grid_configure(columnspan=2 if compact or mode == "offer" else 1)
        self.clock.configure(foreground=accent)
        self.progress.itemconfigure(self.fill, fill="#d18c4d" if suspended else "#459985")
        if mode == "offer":
            self.options = (("一起休息", "start"), ("10 分钟后", "later"), ("这次跳过", "skip"))
            self.clock.grid_remove()
            self.progress.grid_remove()
        else:
            self.options = (("继续", "resume") if suspended else ("暂停", "pause"), ("结束休息", "end"))
            self.clock.grid(row=1 if compact else 0, column=0 if compact else 1,
                            columnspan=2 if compact else 1, sticky="w" if compact else "e")
            self.progress.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(self.line//4, 0))
        for index, button in enumerate(self.buttons):
            button.grid_remove()
            self.controls.columnconfigure(index, weight=0, uniform="")
            if index < len(self.options):
                button.configure(text=self.options[index][0],
                                 style="Apply.LuluSettings.TButton" if index == 0 else "LuluSettings.TButton")
        required = max(b.winfo_reqwidth() for b in self.buttons[:len(self.options)])+6
        stacked = required*len(self.options) > usable
        for i, button in enumerate(self.buttons[:len(self.options)]):
            column = 0 if stacked else i
            self.controls.columnconfigure(column, weight=1, uniform="action")
            button.grid(row=i if stacked else 0, column=column, sticky="ew", padx=2, pady=2)
        self.window.update_idletasks()
        self.width = min(area.width, max(round(self.line*10.5), self.window.winfo_reqwidth()))
        self.height = min(area.height, self.window.winfo_reqheight())
        self.mode = mode, suspended
        self._layout_key = mode, suspended, area

    def show(self, mode, text, area, suspended=False, *, seconds=0, fraction=1.0):
        if self.closed:
            return
        if self.text.get() != text:
            self.text.set(text)
        stamp = f"{seconds//60:02d}:{seconds%60:02d}"
        if self.countdown.get() != stamp:
            self.countdown.set(stamp)
        if fraction != self.fraction:
            self.fraction = max(0.0, min(1.0, fraction))
            self._paint_remaining()
        if (mode, suspended, area) != self._layout_key:
            self._layout(mode, suspended, area)
        x = self.root.winfo_x() + (self.root.winfo_width() - self.width) // 2
        y = self.root.winfo_y() - self.height - 8
        if y < area.y:
            y = self.root.winfo_y() + self.root.winfo_height() + 8
        position = area.clamp(Point(x, y), self.width, self.height)
        geometry = f"{self.width}x{self.height}+{position.x}+{position.y}"
        if geometry != self.geometry:
            self.window.geometry(geometry)
            self.geometry = geometry
        if not self.visible:
            own_overlay_window(self.window, self.root)
            set_noactivate(self.window)
            self.window.deiconify()
            self.visible = True
        if os.name == "nt" and (self.width, self.height) != self._region_size:
            round_window(self.window, self.width, self.height, self.radius)
            self._region_size = self.width, self.height

    def hide(self):
        if not self.closed and self.visible:
            self._cancel_press()
            self._clicked = None
            self.window.withdraw()
            self.visible = False

    def close(self):
        if not self.closed:
            self.closed = True
            self.visible = False
            self.window.destroy()
