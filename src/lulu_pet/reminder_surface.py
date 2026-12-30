"""Paint the opaque reminder material and its interactive controls."""

import ctypes
from ctypes import wintypes
from functools import lru_cache
import logging
import tkinter as tk

try:
    from PIL import Image, ImageColor, ImageDraw, ImageTk
except ImportError:
    Image = ImageColor = ImageDraw = ImageTk = None

from lulu_pet.window_styles import _native


PAPER = "#fafaf8"
SHELL = "#eef1f3"
INK = "#202934"
SUBTLE = "#525f6b"
LOGGER = logging.getLogger(__name__)


def mix(first, second, amount):
    start = ImageColor.getrgb(first) if isinstance(first, str) else first
    end = ImageColor.getrgb(second) if isinstance(second, str) else second
    return tuple(round(a + (b-a)*amount) for a, b in zip(start, end))


def rounded_fill(pixels, bounds, radius, top, bottom):
    left, upper, right, lower = bounds
    width, height = right-left, lower-upper
    strip = Image.new("RGB", (1, height))
    strip.putdata([mix(top, bottom, y/max(1, height-1)) for y in range(height)])
    mask = Image.new("L", (width, height))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width-1, height-1), radius, fill=255)
    pixels.paste(strip.resize((width, height)), (left, upper), mask)


@lru_cache(maxsize=1)
def _region_api():
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    make = gdi.CreateRoundRectRgn
    make.argtypes = [ctypes.c_int]*6
    make.restype = wintypes.HANDLE
    delete = gdi.DeleteObject
    delete.argtypes = [wintypes.HANDLE]
    delete.restype = wintypes.BOOL
    return make, delete


def round_window(window, width, height, radius):
    """Clip this process's borderless HWND, including its click region."""
    user, hwnd, _, _ = _native(window, flush=False)
    set_region = user.SetWindowRgn
    set_region.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
    set_region.restype = ctypes.c_int
    try:
        make, delete = _region_api()
        region = make(0, 0, width+1, height+1, radius*2, radius*2)
        if not region:
            raise ctypes.WinError(ctypes.get_last_error())
        if not set_region(hwnd, region, True):
            error = ctypes.WinError(ctypes.get_last_error())
            delete(region)
            raise error
    except OSError as error:
        # An old, smaller hit region would hide buttons after a resize.
        # A rectangular window is fully usable if Windows accepts the reset.
        if not set_region(hwnd, None, True):
            raise
        LOGGER.warning("Using square corners for this reminder: %s", error)


class RoundedSurface(tk.Canvas):
    def __init__(self, parent, radius, *, outside=SHELL, fill=PAPER):
        super().__init__(parent, background=outside, borderwidth=0, highlightthickness=0)
        self.radius = radius
        self.outside, self.fill = outside, fill
        if Image is None:
            self.configure(background=fill)
            return
        self.backdrop = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._paint)

    def _paint(self, event):
        width, height = event.width, event.height
        if min(width, height) <= 4:
            return
        pixels = Image.new("RGB", (width*2, height*2), self.outside)
        radius = self.radius*2
        rounded_fill(pixels, (0, 0, width*2, height*2), radius, "#e0e5e9", "#bfcbd4")
        rounded_fill(pixels, (2, 2, width*2-2, height*2-2), radius-2, "#ffffff", "#edf0f1")
        rounded_fill(pixels, (4, 4, width*2-4, height*2-4), radius-4, self.fill, self.fill)
        self.photo = ImageTk.PhotoImage(pixels.resize((width, height), Image.Resampling.LANCZOS), master=self)
        self.itemconfigure(self.backdrop, image=self.photo)


def illustration(size, kind, frame, tint, accent):
    """Reuse the character art in a circular wash with room for its silhouette."""
    diameter = size*3
    pixels = Image.new("RGB", (diameter, diameter), PAPER)
    margin = diameter//16
    bounds = (margin, margin, diameter-margin, diameter-margin)
    rounded_fill(pixels, bounds, diameter, "#ffffff", tint)
    draw = ImageDraw.Draw(pixels)
    draw.ellipse(bounds, outline=mix(tint, "#ffffff", .45), width=max(2, diameter//75))
    draw.arc((margin*2, margin*2, diameter-margin*2, diameter-margin*2), 195, 295,
             fill="#ffffff", width=max(2, diameter//48))
    if frame is not None:
        sprite = frame.crop(frame.getbbox())
        # The clip tiles are small. Scale them to the medallion's supersampled bounds.
        ratio = min(diameter*.67/sprite.width, diameter*.76/sprite.height)
        sprite = sprite.resize((round(sprite.width*ratio), round(sprite.height*ratio)), Image.Resampling.LANCZOS)
        pixels.paste(sprite, ((diameter-sprite.width)//2, (diameter-sprite.height)//2), sprite)
    elif kind in {"meal", "work_end"}:
        unit = diameter/24

        def box(*coords):
            return tuple(round(value*unit) for value in coords)

        stroke = max(2, round(unit*1.25))
        if kind == "work_end":
            draw.rounded_rectangle(box(6, 8, 18, 17), radius=round(unit*1.6), outline=accent, width=stroke)
            draw.arc(box(9, 5, 15, 11), 185, 355, fill=accent, width=stroke)
            draw.line(box(6, 12, 18, 12), fill=accent, width=stroke)
        else:
            draw.arc(box(6, 6, 18, 17), 180, 360, fill=accent, width=stroke)
            draw.line(box(6, 12, 18, 12), fill=accent, width=stroke)
            draw.line(box(8, 16, 16, 16), fill=accent, width=stroke)
    return pixels.resize((size, size), Image.Resampling.LANCZOS)


class RowClicks:
    """Do not let a double click answer another row or a newly exposed choice."""

    def __init__(self):
        self.last = None
        self.space_owner = None

    def repeated(self, action, event):
        if self.last is None:
            return False
        previous, timestamp, x, y = self.last
        return (previous != action and (event.time-timestamp) % (1 << 32) < 500
                and abs(event.x_root-x) <= 5 and abs(event.y_root-y) <= 5)

    def remember(self, action, event):
        self.last = action, event.time, event.x_root, event.y_root


class PillButton(tk.Button):
    """A Tk button with native traversal and a painted fill and focus ring."""

    def __init__(self, parent, text, font, role, accent, tint, px, keyboard, command, *, kind, response, clicks):
        self.kind, self.response, self.clicks = kind, response, clicks
        self.keyboard, self.role = keyboard, role
        self.accent, self.tint = accent, tint
        self.base = getattr(parent, "fill", PAPER)
        self.ring = max(1, px(2))
        self.width = font.measure(text) + px(24 if role == "primary" else 15 if role != "skip" else 8)
        self.height = max(font.metrics("linespace")+px(9), px(34 if role == "primary" else 30))
        self.hover = self.pressed = self.focused = self.key_down = False
        self.photos = {}
        foreground = "#ffffff" if role == "primary" else SUBTLE if role == "skip" else accent
        super().__init__(parent, text=text, font=font, compound="center", command=command,
                         background=self.base, activebackground=self.base, foreground=foreground,
                         activeforeground=foreground, borderwidth=0, highlightthickness=0,
                         relief="flat", padx=0, pady=0, takefocus=keyboard, cursor="hand2")
        self._paint()
        self.bind("<Enter>", self._move)
        self.bind("<Motion>", self._move)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", lambda event: self._focus(True))
        self.bind("<FocusOut>", lambda event: self._focus(False))
        self.bind("<KeyPress-space>", self._space_press)
        self.bind("<KeyRelease-space>", self._space_release)

    def _paint(self):
        active = self.hover or self.key_down
        pressed = (self.hover and self.pressed) or self.key_down
        state = active, pressed, self.focused
        if state not in self.photos and Image is None:
            # Preserve pixel-sized hit areas and keyboard feedback in the
            # basic Tk runtime, even when the decorated artwork is absent.
            fill = self.accent if self.role == "primary" else self.tint if active else self.base
            if pressed:
                fill = "#24313b" if self.role == "primary" else "#d5e3e0"
            photo = tk.PhotoImage(master=self, width=self.width, height=self.height)
            if self.focused:
                photo.put(INK, to=(0, 0, self.width, self.height))
            inset = self.ring if self.focused else 0
            photo.put(fill, to=(inset, inset, self.width-inset, self.height-inset))
            self.photos[state] = photo
        if state not in self.photos:
            width, height = self.width*3, self.height*3
            pixels = Image.new("RGB", (width, height), self.base)
            inset = self.ring*3
            if self.focused:
                rounded_fill(pixels, (0, 0, width, height), height//2, self.accent, self.accent)
                rounded_fill(pixels, (inset, inset, width-inset, height-inset),
                             height//2-inset, self.base, self.base)
            if self.role == "primary":
                top, bottom = (("#26323f", "#15202c") if pressed else
                               ("#46566a", "#263546") if active else ("#364658", "#253446"))
                colors = mix(top, self.accent, .30), mix(bottom, self.accent, .19)
            elif active:
                colors = (self.tint, self.tint)
                if not pressed:
                    colors = ("#ffffff", self.tint)
            elif self.role == "skip":
                colors = (self.base, self.base)
            else:
                colors = ("#ffffff", "#e9edf1")
            inset = round(inset*1.65)
            radius = (height-2*inset)//2
            if self.role != "skip":
                dark_edge = .20 if self.role == "primary" else .12
                rounded_fill(pixels, (inset, inset, width-inset, height-inset), radius,
                             mix(colors[0], "#ffffff", .26), mix(colors[1], "#223241", dark_edge))
                inset += 2
                radius -= 2
            rounded_fill(pixels, (inset, inset, width-inset, height-inset), radius, *colors)
            self.photos[state] = ImageTk.PhotoImage(
                pixels.resize((self.width, self.height), Image.Resampling.LANCZOS), master=self)
        self.configure(image=self.photos[state])

    def _inside(self, event):
        return 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()

    def _move(self, event):
        inside = self._inside(event)
        if inside != self.hover:
            self.hover = inside
            self._paint()

    def _leave(self, _event):
        if self.hover:
            self.hover = False
            self._paint()

    def _press(self, event):
        if self._inside(event) and not self.clicks.repeated((self.kind, self.response), event):
            if self.keyboard:
                self.focus_set()
            self.hover = self.pressed = True
            self._paint()
        return "break"

    def _release(self, event):
        invoke = self.pressed and self._inside(event)
        self.pressed = False
        self.hover = self._inside(event)
        self._paint()
        if invoke:
            self.clicks.remember((self.kind, self.response), event)
            self.invoke()
        return "break"

    def _focus(self, focused):
        self.focused = focused
        if not focused:
            self.key_down = False
        self._paint()

    def _space_press(self, _event):
        if self.keyboard and self.clicks.space_owner is None:
            self.clicks.space_owner = self.kind, self.response
            self.key_down = True
            self._paint()
        return "break"

    def _space_release(self, _event):
        invoke = self.key_down and self.clicks.space_owner == (self.kind, self.response)
        self.clicks.space_owner = None
        self.key_down = False
        self._paint()
        if invoke:
            self.invoke()
        return "break"

    def restore_space_press(self):
        if self.clicks.space_owner == (self.kind, self.response):
            self.key_down = True
            self._paint()

    def cancel(self):
        self.hover = self.pressed = self.key_down = False
        self._paint()
