"""A click-through hoop and the compact, nonactivating game controls."""

import tkinter as tk
from tkinter import font as tkfont

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = ImageDraw = ImageTk = None

from lulu_pet.displays import Rect
from lulu_pet.minigames import Hoop
from lulu_pet.movement import Point
from lulu_pet.window_styles import (
    MACOS, UI_FONT, forward_overlay_close, overlay_background, own_overlay_window, repaint_overlay, set_noactivate,
    set_passthrough, sprite_label,
)


PANEL = "#24313b"
TEXT = "#fff4e5"
MUTED = "#d9e4eb"
ACCENT = "#ffd292"
TRACK = "#506371"
COMPLETE = "#83e1c2"
MISSED = "#f19c91"
ARROW_STEPS = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}


class GameKeys:
    """Keyboard input belongs to the focused pet, never the nonactivating cards."""

    def __init__(self, root, label, command, refresh):
        self.root, self.label, self.command = root, label, command
        self.refresh = refresh
        self.held = set()
        for key in ("space", *ARROW_STEPS, "Return", "KP_Enter"):
            root.bind(f"<KeyPress-{key}>", self._press, add="+")
            root.bind(f"<KeyRelease-{key}>", self._release, add="+")
        root.bind("<FocusIn>", self._focus_changed, add="+")
        root.bind("<FocusOut>", self._focus_changed, add="+")

    def focused(self):
        return str(self.root.tk.call("focus")) in (str(self.root), str(self.label))

    def _press(self, event):
        # Leave modified shortcuts (including Ctrl+Space) to the host.
        modifiers = 0x05 | (0x18 if MACOS else 0x20000)
        if event.state & modifiers or not self.focused():
            return
        key = "Return" if event.keysym == "KP_Enter" else event.keysym
        if key in self.held:
            return "break"
        if self.command(key):
            if key in {"space", "Return"}:
                self.held.add(key)
            return "break"

    def _release(self, event):
        self.held.discard("Return" if event.keysym == "KP_Enter" else event.keysym)

    def _focus_changed(self, _event):
        if not self.focused():
            self.held.clear()
        self.refresh()


class HoopWindow:
    def __init__(self, root: tk.Tk, hoop: Hoop, color: str):
        self.window = tk.Toplevel(root)
        try:
            self._build(root, hoop, color)
        except (ImportError, OSError, tk.TclError):
            self.window.destroy()
            raise

    def _build(self, root, hoop, color):
        forward_overlay_close(self.window, root)
        self.window.withdraw()
        self.window.title("噜噜的篮筐")
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        background = overlay_background(self.window, color)
        rim, padding = max(2, round(hoop.width * 0.055)), max(4, round(hoop.width * 0.06))
        width = hoop.width + 2 * padding
        height = max(22, round(hoop.width * 0.55))
        rim_y = padding + rim
        left, right = padding, padding + hoop.width
        if Image is None:
            canvas = tk.Canvas(self.window, width=width, height=height, background=background,
                               borderwidth=0, highlightthickness=0, takefocus=False)
            line = canvas.create_line
        else:
            image = Image.new("RGBA", (width, height)) if MACOS else Image.new("RGB", (width, height), color)
            draw = ImageDraw.Draw(image)
            line = draw.line
        net_left, net_right, net_y = round(width * 0.29), round(width * 0.71), height - padding
        for step in range(0, 6):
            dash = step / 5
            line((left + dash * (right - left), rim_y, net_left + dash * (net_right - net_left), net_y),
                 fill="#ead6b7", width=max(1, rim // 3))
        for step in range(1, 4):
            progress = step / 4
            y = round(rim_y + progress * (net_y - rim_y))
            line((left + (net_left - left) * progress, y, right + (net_right - right) * progress, y),
                 fill="#cfb597", width=max(1, rim // 3))
        line((net_left, net_y, net_right, net_y), fill="#ead6b7", width=max(1, rim // 3))
        if Image is None:
            line(left, rim_y, right, rim_y, capstyle="round", fill="#824222", width=2*rim)
            line(left, rim_y, right, rim_y, capstyle="round", fill="#f9a455", width=2*rim-2)
            canvas.pack()
        else:
            draw.rounded_rectangle((left - rim, rim_y - rim, right + rim, rim_y + rim),
                                   radius=rim, fill="#f9a455", outline="#824222", width=max(1, rim // 3))
            self.photo = ImageTk.PhotoImage(image, master=root)
            sprite_label(self.window, image=self.photo, background=background, borderwidth=0, highlightthickness=0).pack()
        self.window.geometry(f"{width}x{height}+{hoop.x-width//2}+{hoop.y-rim_y}")
        own_overlay_window(self.window, root)
        set_passthrough(self.window, True)
        if root.state() != "withdrawn":
            self.window.deiconify()

    def close(self) -> None:
        self.window.destroy()


def _overlap(a, b):
    dx = min(a.right, b.right) - max(a.x, b.x)
    dy = min(a.bottom, b.bottom) - max(a.y, b.y)
    return max(0, dx) * max(0, dy)


def game_card_position(work: Rect, actor: Rect, width: int, height: int, targets=()) -> Point:
    """Prefer the familiar position above Lulu, keeping playable points clear."""
    middle = actor.x + (actor.width - width) // 2
    center = actor.y + (actor.height - height) // 2
    top, bottom = actor.y - height - 10, actor.bottom + 10
    left, right = actor.x - width - 10, actor.right + 10
    choices = ((middle, top), (middle, bottom), (left, center), (right, center),
               (left, top), (right, top), (left, bottom), (right, bottom),
               (work.x, work.y), (work.right - width, work.y),
               (work.x, work.bottom - height), (work.right - width, work.bottom - height))

    def penalty(point):
        card = Rect(point.x, point.y, width, height)
        blocked = sum(card.contains(Point(t.x + t.width // 2, t.y + t.height // 2)) for t in targets)
        return blocked, sum(_overlap(card, zone) for zone in targets), _overlap(card, actor)

    return min((work.clamp(Point(x, y), width, height) for x, y in choices), key=penalty)


class GameCard:
    def __init__(self, root: tk.Tk, work: Rect, actor: Rect, *, stable_layout: bool = False):
        self.root, self.work, self.actor = root, work, actor
        self.stable_layout = stable_layout
        self.targets = ()
        self.compact = False
        self.window = tk.Toplevel(root)
        try:
            self._build(root, work, stable_layout)
        except (OSError, tk.TclError):
            self.window.destroy()
            raise

    def _build(self, root, work, stable_layout):
        forward_overlay_close(self.window, root)
        self.window.withdraw()
        self.window.title("噜噜的游戏提示")
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.configure(background=PANEL)
        self.title_font = tkfont.Font(root, family=UI_FONT, size=11, weight="bold")
        self.body_font = tkfont.Font(root, family=UI_FONT, size=10)
        self.wrap = min(max(50, work.width - 24), self.body_font.measure("橘"*16))
        self.narrow = self.wrap + 24 < self.body_font.measure("橘"*14) + 42
        # Leave room for the native label's internal padding independently
        # of the meter, whose width is the full content area.
        self.text_width = self.wrap - 4
        self.heading = tk.Label(self.window, bg=PANEL, fg=ACCENT,
                                font=self.title_font, anchor="w", justify="left", wraplength=self.text_width)
        self.heading.pack(fill="x", padx=10, pady=(8, 2))
        self.meter_key = None
        if stable_layout:
            self.meter = tk.Canvas(self.window, background=PANEL, highlightthickness=0, borderwidth=0,
                                   width=self.wrap, height=max(6, self.body_font.metrics("linespace")//3))
            self.meter.pack(fill="x", padx=12, pady=(3, 5))
            self.meter.bind("<Configure>", self._paint_meter)
        self.detail = tk.Label(self.window, bg=PANEL, fg=MUTED, font=self.body_font,
                               anchor="w", justify="left", wraplength=self.text_width)
        if stable_layout:
            # Reserve the wrapped lines before the first shot. The buttons
            # and target must stay put when the score or instructions change.
            self.detail.configure(height=4 if self.body_font.measure("橘"*12) > self.text_width else 2)
        self.detail.pack(fill="x", padx=10, pady=(0, 6))
        self.controls = tk.Frame(self.window, background=PANEL)
        self.controls.pack(fill="x", padx=7)
        self.key = None
        self.passthrough = None

    def progress(self, total, results, current=None):
        self._meter(("progress", total, results, current))

    def power(self, fraction, minimum):
        self._meter(("power", fraction, minimum))

    @property
    def replay_action(self):
        # The first button is a replay only when there is also an End button.
        buttons = self.key[2] if self.key else ()
        return buttons[0][1] if len(buttons) > 1 else None

    def _meter(self, key):
        if self.stable_layout and self.meter_key != key:
            self.meter_key = key
            self._paint_meter()

    def _paint_meter(self, _event=None):
        if self.meter_key is None:
            return
        canvas = self.meter
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1:
            return
        canvas.delete("all")

        def bar(left, right, color):
            canvas.create_rectangle(left, 0, right, height, fill=color, outline="")

        if self.meter_key[0] == "power":
            _, fraction, minimum = self.meter_key
            bar(0, width, TRACK)
            bar(0, round(width*fraction), ACCENT if fraction >= minimum else MISSED)
            mark = round(width*minimum)
            bar(mark-1, mark+1, TEXT)
        else:
            _, total, results, current = self.meter_key
            gap = max(3, height//2)
            unit = (width+gap)/total
            for i in range(total):
                left, right = round(unit*i), round(unit*(i+1))-gap
                if i < len(results):
                    bar(left, right, COMPLETE if results[i] else MISSED)
                    if not results[i]:
                        mid = (left+right)//2
                        bar(mid-2, mid+2, PANEL)
                else:
                    bar(left, right, ACCENT if i == current else TRACK)

    def _compact_layout(self, title, detail):
        """Use the same fonts, but spend fewer rows on a crowded play area."""
        self.compact = True
        # Keep the End button beside the two lines. The replay button will
        # use the space vacated by the longer instructions at the end.
        for widget in (self.heading, self.detail, self.meter, self.controls):
            widget.pack_forget()
        self.window.columnconfigure(0, weight=1)
        self.heading.configure(text=title, height=1, width=1, pady=0, borderwidth=0)
        self.detail.configure(text=detail, width=1, height=1, pady=0, borderwidth=0)
        self.meter.configure(width=1)
        self.heading.grid(row=0, column=0, sticky="ew", padx=7)
        self.meter.grid(row=1, column=0, sticky="ew", padx=10)
        self.detail.grid(row=2, column=0, sticky="ew", padx=7)
        self.controls.grid(row=0, rowspan=3, column=1, sticky="e", padx=4)

    def show(self, title: str, detail: str, buttons: tuple = (), *, compact=None) -> None:
        if self.compact and compact:
            title, detail = compact
        key = (title, detail, buttons)
        if self.key == key:
            return
        resize = self.key is None or not self.stable_layout
        if self.title_font.measure(title) > self.text_width:
            title = title.replace(" · ", "\n", 1)
            if self.stable_layout and self.key is None:
                # Keep the meter and End button at their original height
                # when the later result heading fits on one line.
                self.heading.configure(height=2)
        self.heading.configure(text=title)
        self.detail.configure(text=detail)
        if self.key is None or self.key[2] != buttons:
            for child in self.controls.winfo_children():
                child.destroy()
            for index, (text, action) in enumerate(buttons):
                primary = len(buttons) > 1 and index == 0
                if primary and self.compact and self.narrow:
                    text = "再来"
                tk.Button(self.controls, text=text, command=action, takefocus=False, cursor="hand2",
                          font=self.body_font, bg=ACCENT if primary else "#394956", fg=PANEL if primary else TEXT,
                          activebackground="#ffe3b7" if primary else TRACK, activeforeground=PANEL if primary else TEXT,
                          relief="flat", padx=11, pady=4).pack(side="left" if primary else "right", padx=3, pady=(0, 8))
        self.key = key
        if resize:
            self.window.update_idletasks()
            width, height = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
            point = game_card_position(self.work, self.actor, width, height, self.targets)
            box = Rect(point.x, point.y, width, height)
            if compact and any(_overlap(box, target) for target in self.targets):
                self._compact_layout(*compact)
                self.key = (*compact, buttons)
                self.window.update_idletasks()
                height = self.window.winfo_reqheight()
                point = game_card_position(self.work, self.actor, width, height, self.targets)
            self.window.geometry(f"{width}x{height}+{point.x}+{point.y}")
        passthrough = not buttons
        if self.passthrough != passthrough:
            # Commit the new controls before changing the wrapper's hit testing.
            repaint_overlay(self.window)
            own_overlay_window(self.window, self.root)
            set_noactivate(self.window)
            set_passthrough(self.window, passthrough, stable_layer=self.stable_layout)
            self.passthrough = passthrough
        if self.root.state() != "withdrawn" and self.window.state() == "withdrawn":
            self.window.deiconify()
        repaint_overlay(self.window)

    def close(self) -> None:
        self.window.destroy()


class RollTargetWindow:
    """A narrow, click-through U marking both edges of the scoring zone."""

    def __init__(self, root: tk.Tk, color: str):
        self.root, self.color = root, color
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        forward_overlay_close(self.window, root)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        background = overlay_background(self.window, color)
        if Image is None:
            self.label = tk.Canvas(self.window, bg=background, borderwidth=0, highlightthickness=0,
                                   width=1, height=1, takefocus=False)
        else:
            self.label = sprite_label(self.window, bg=background, borderwidth=0, highlightthickness=0)
        self.label.pack()
        self.key = None
        try:
            set_noactivate(self.window)
            set_passthrough(self.window, True)
        except (OSError, tk.TclError):
            self.window.destroy()
            raise

    def show(self, center: float, half: float, y: int, radius: float, hit: bool) -> None:
        key = center, half, y, radius, hit
        if self.key == key:
            return
        self.key = key
        left, right = round(center - half), round(center + half)
        pad = max(4, round(radius * .20))
        base = round(radius * 1.2)
        width, height = right - left + 2 * pad, base + 2 * pad
        x1, x2, bottom = pad, width - pad, base + pad
        line = ((x1, pad), (x1, bottom), (x2, bottom), (x2, pad))
        accent = "#8ae39b" if hit else "#97e4f0"
        if Image is None:
            self.label.configure(width=width, height=height)
            self.label.delete("all")
            self.label.create_line(line, fill="#233039", width=pad + 2, joinstyle="round")
            self.label.create_line(line, fill=accent, width=pad - 1, joinstyle="round")
        else:
            image = Image.new("RGBA", (width, height)) if MACOS else Image.new("RGB", (width, height), self.color)
            draw = ImageDraw.Draw(image)
            draw.line(line, fill="#233039", width=pad + 2, joint="curve")
            draw.line(line, fill=accent, width=pad - 1, joint="curve")
            self.photo = ImageTk.PhotoImage(image, master=self.root)
            self.label.configure(image=self.photo)
        self.window.geometry(f"{width}x{height}+{left-pad}+{round(y+radius)-bottom}")
        if self.window.state() == "withdrawn":
            self.window.deiconify()

    def close(self) -> None:
        self.window.destroy()
