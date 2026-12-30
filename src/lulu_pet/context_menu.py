"""Opaque Windows popup panels backed by the existing Tk menu commands."""

from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
import logging
import sys
import tkinter as tk
from tkinter import font as tkfont

from lulu_pet.displays import Rect, enumerate_displays
from lulu_pet.movement import Point
from lulu_pet.window_styles import (
    UI_FONT, bind_escape, defer_menu_visibility, own_overlay_window, physical_key, repaint_overlay, set_tool_window,
)


PAPER = "#fffefa"


@dataclass(frozen=True)
class _Row:
    index: int
    kind: str
    label: str = ""
    shortcut: str = ""
    enabled: bool = False
    checked: bool = False


def _rows(menu):
    prepare = menu.cget("postcommand")
    if prepare:
        menu.tk.call(prepare)
    last = menu.index("end")
    for i in range(last + 1 if last is not None else 0):
        kind = menu.type(i)
        if kind == "separator":
            yield _Row(i, kind)
            continue
        checked = False
        if kind in ("checkbutton", "radiobutton"):
            variable = menu.entrycget(i, "variable")
            option = "onvalue" if kind == "checkbutton" else "value"
            checked = bool(menu.tk.call("string", "equal", menu.getvar(variable), menu.entrycget(i, option)))
        yield _Row(i, kind, menu.entrycget(i, "label"), menu.entrycget(i, "accelerator"),
                   menu.entrycget(i, "state") != "disabled", checked)


class _Control(Enum):
    BACK = "back"
    UP = "up"
    DOWN = "down"


class MenuModel(tk.Menu):
    """Group existing items visually, without changing their native Tk indices."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.groups = {}

    def section(self, role="group"):
        last = self.index("end")
        self.groups[0 if last is None else last+1] = role


def _wrap(text, font, width):
    """Prefer keeping the reason in a disabled command on its own line."""
    if font.measure(text) <= width:
        return text
    before, sep, rest = text.partition("（")
    if sep and before and font.measure(before) <= width and font.measure(sep+rest) <= width:
        return before + "\n" + sep + rest
    lines = []
    line = ""
    for char in text:
        if line and font.measure(line+char) > width:
            lines.append(line.rstrip())
            line = ""
        line += char
    lines.append(line)
    return "\n".join(lines)


class _Panel:
    """One opaque menu level. Drawing and pointer hit testing share the same row bounds."""

    def __init__(self, owner, model, origin, parent, rows):
        self.owner = owner
        self.reveal_job = None
        self.destroyed = False
        self.model = model
        self.rows = rows
        self.groups = getattr(model, "groups", {})
        self.parent_index = parent.active if parent is not None else None
        self.active = self.opened = self.control = None
        self.first = 0
        self.font = owner.menu_font
        self.small = owner.small_font
        self.scale = owner.display.scale
        self.pad = max(4, round(4*self.scale))
        self.step = max(round(28*self.scale), self.font.metrics("linespace")+2*self.pad)
        self.gap = max(7, round(9*self.scale))
        self.left = round((26 if any(r.kind in ("checkbutton", "radiobutton") for r in rows) else 13)*self.scale)
        self.right = round((24 if any(r.kind == "cascade" for r in rows) else 13)*self.scale)
        work = owner.display.work
        width = self._measure(work.width)
        self.leftward = False
        self.heading = ""
        if parent is not None:
            left, right = parent.bounds.x-work.x, work.right-parent.bounds.right
            self.leftward = (parent.leftward and left >= width) or (right < width and left > right)
            x = parent.bounds.x-width if self.leftward else parent.bounds.right
            # When the child has to cover a previous level, keep a way back
            # for users without a keyboard, even on a very narrow monitor.
            if any(x < p.bounds.right and x+width > p.bounds.x for p in owner.panels) or max(left, right) < width:
                self.heading = parent.rows[parent.active].label
            origin = Point(x, parent.bounds.y+parent.spans[parent.active][0]-self.pad)
        self.header = self.step+self.pad if self.heading else 0
        full = self.header+2*self.pad+sum(self.heights)
        self.rail = 0
        if full > work.height:
            # Keep the type size. On short screens reduce only the space
            # between rows, leaving room for a real pointer target at each end.
            compact = max(round(25*self.scale), self.font.metrics("linespace")+self.pad)
            self.heights = [height if row.kind == "separator" else height-self.step+compact
                            for row, height in zip(self.rows, self.heights)]
            self.step = compact
            self.header = self.step+self.pad if self.heading else 0
            full = self.header+2*self.pad+sum(self.heights)
        if full > work.height:
            spare = work.height-self.header-2*self.pad-max(self.heights)
            self.rail = min(round(16*self.scale), max(0, spare//2))
        height = min(work.height, full)
        pos = work.clamp(origin, width, height)
        self.bounds = Rect(pos.x, pos.y, width, height)
        self.window = tk.Toplevel(owner.master)
        try:
            window = self.window
            window.withdraw()
            window.title(f"噜噜菜单 · {len(owner.panels)+1}")
            window.overrideredirect(True)
            set_tool_window(window)
            window.attributes("-topmost", True)
            window.geometry(f"{width}x{height}+{pos.x}+{pos.y}")
            window.configure(background=PAPER)
            self.canvas = tk.Canvas(window, background=PAPER, highlightthickness=0, bd=0)
            self.canvas.pack(fill="both", expand=True)
            self.draw()
            owner.bind_panel(window)
            own_overlay_window(window, owner.master)
            self.reveal = defer_menu_visibility(window)
            self.canvas.bind("<Map>", self._mapped)
            window.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            self.window.destroy()
            raise

    def _mapped(self, _event):
        # The toplevel can be mapped with a 1x1 or absent Canvas HWND.
        # Requeue the complete canvas draw now, ahead of the idle reveal.
        try:
            self.canvas.configure(background=PAPER)
            if self.reveal is not None and self.reveal_job is None:
                self.reveal_job = self.window.after_idle(self._present)
        except tk.TclError:
            self._presentation_failed()

    def _present(self):
        self.reveal_job = None
        if self.reveal is None:
            return
        try:
            if self.owner.blur_job is not None:
                # A due timer can overtake the idle focus check. Let that
                # check dismiss the menu before any pending level appears.
                self.reveal_job = self.window.after_idle(self._present)
            elif self.reveal():
                self.reveal = None
                self.owner._panel_revealed(self)
            else:
                self.reveal_job = self.window.after(2, self._present)
        except (OSError, tk.TclError):
            self._presentation_failed()

    def _presentation_failed(self):
        logging.getLogger(__name__).exception("Could not finish menu presentation")
        # A cloaked menu must never retain a pointer grab.
        if self in self.owner.panels:
            self.owner.dismiss()

    def _on_destroy(self, event):
        if event.widget is self.window:
            self.destroyed = True
            # A normal trim pops its panel first. Losing a window to an
            # external close invalidates the grab and the entire path.
            if self in self.owner.panels:
                self.owner.dismiss()

    def close(self):
        if self.reveal_job is not None:
            with suppress(tk.TclError):
                self.window.after_cancel(self.reveal_job)
            self.reveal_job = None
        self.reveal = None
        if not self.destroyed:
            with suppress(tk.TclError):
                self.window.destroy()

    def _measure(self, available):
        label_width = max(self.font.measure(r.label) for r in self.rows)
        shortcuts = max(self.small.measure(r.shortcut) for r in self.rows)
        width = min(available, max(round(146*self.scale), self.left+self.right+label_width+2
                                   + (shortcuts+3*self.pad if shortcuts else 0)))
        self.labels = []
        self.heights = []
        self.shortcuts = []
        for row in self.rows:
            if row.kind == "separator":
                self.heights.append(self.gap)
                self.labels.append("")
                self.shortcuts.append("")
                continue
            font = self.small if self.groups.get(row.index) == "status" else self.font
            room = width-self.left-self.right-2
            shortcut = row.shortcut
            if shortcut and font.measure(row.label)+3*self.pad+self.small.measure(shortcut) > room:
                shortcut = ""
            self.shortcuts.append(shortcut)
            label = _wrap(row.label, font, room)
            self.labels.append(label)
            height = self.step + label.count("\n")*font.metrics("linespace")
            self.heights.append(height + (self.gap if row.index in self.groups else 0))
        return width

    @property
    def capacity(self):
        return len(self.spans)

    @property
    def _space(self):
        return self.bounds.height-self.header-2*(self.pad+self.rail)

    def _used(self, first, end):
        return sum(self.heights[first:end]) - (self.gap if first in self.groups else 0)

    def _content(self, index, step):
        while 0 <= index < len(self.rows):
            if self.rows[index].kind != "separator":
                return index
            index += step
        return None

    def _page_start(self, last):
        """Fit a complete item at the bottom, never a separator at the top."""
        first = last
        while (previous := self._content(first-1, -1)) is not None:
            if self._used(previous, last+1) > self._space:
                break
            first = previous
        return first

    def _layout(self):
        # Backfill the last page when scrolling or jumping to the last row.
        if self.first > 0 and self._used(self.first, len(self.rows)) <= self._space:
            self.first = self._page_start(len(self.rows)-1)
        top = self.header+self.pad+self.rail
        self.spans = {}
        y = top
        for i in range(self.first, len(self.rows)):
            if i == self.first and i in self.groups:
                y -= self.gap
            end = y+self.heights[i]
            if end > top+self._space and self.spans:
                break
            self.spans[i] = (y+(self.gap if i in self.groups else 0), end)
            y = end

    def hit(self, y):
        if y < self.header:
            return _Control.BACK
        if self.rail and y < self.rail+self.header+self.pad:
            return _Control.UP if self.first else None
        if self.rail and y >= self.bounds.height-self.rail-self.pad:
            return _Control.DOWN if self.first+self.capacity < len(self.rows) else None
        for i, (top, end) in self.spans.items():
            if top <= y < end:
                return i if self.rows[i].enabled else None
        return None

    def _stroke(self, *points, color):
        self.canvas.create_line(*points, fill=color, width=max(1.5, 1.6*self.scale),
                                capstyle=tk.ROUND, joinstyle=tk.ROUND)

    def _band(self, top, bottom, fill):
        x, y = self.pad, top+1
        w, h = self.bounds.width-x, bottom-1
        r = min(self.pad+2, (h-y)//2)
        self.canvas.create_polygon(x+r,y, w-r,y, w,y, w,y+r, w,h-r, w,h, w-r,h,
                                   x+r,h, x,h, x,h-r, x,y+r, x,y, smooth=True, fill=fill)

    def _draw_controls(self):
        c, w, h, p = self.canvas, self.bounds.width, self.bounds.height, self.pad
        if self.header:
            y = (self.header+p)//2
            self._band(p, self.header, "#e1f0eb" if self.control == _Control.BACK else "#f8f4ec")
            self._stroke(4*p, y-p, 3*p, y, 4*p, y+p, color="#0b5b56")
            c.create_text(6*p, y, anchor="w", text="返回", fill="#0b5b56", font=self.small)
            if self.small.measure(self.heading+"返回")+12*p < w:
                c.create_text(w-3*p, y, anchor="e", text=self.heading, fill="#746958", font=self.small)
        if self.rail:
            for which, top, sign, available in (
                (_Control.UP, self.header+p, -1, self.first > 0),
                (_Control.DOWN, h-self.rail-p, 1, self.first+self.capacity < len(self.rows)),
            ):
                self._band(top, top+self.rail, "#e1f0eb" if self.control == which else "#f7f3eb")
                x, y = w//2, top+self.rail//2
                self._stroke(x-p, y-sign*p//2, x, y+sign*p//2, x+p, y-sign*p//2,
                             color="#0b5b56" if available else "#c7c6bd")

    def draw(self):
        self._layout()
        c, w, h, p = self.canvas, self.bounds.width, self.bounds.height, self.pad
        c.delete("all")
        c.create_rectangle(0, 0, w-1, h-1, outline="#d6d0c6")
        self._draw_controls()
        for i, (y, end) in self.spans.items():
            row = self.rows[i]
            mid = (y+end)//2
            role = self.groups.get(i)
            if role or row.kind == "separator":
                seam = mid if row.kind == "separator" else y-self.gap//2
                if i != self.first:
                    c.create_line(2*p, seam, w-2*p, seam, fill="#e8e3da")
                if row.kind == "separator":
                    continue
            current = i == self.active
            ink = "#2b3433" if row.enabled else "#7a807d"
            font = self.font
            if role == "status":
                self._band(y, end, "#f8f4ec")
                ink, font = "#746958", self.small
            elif role == "exit":
                ink = "#5f4f4a"
                if current:
                    self._band(y, end, "#f7e9e6")
                    ink = "#963c32"
            elif i == self.opened:
                self._band(y, end, "#eff4ef")
                ink = "#335b57"
            elif current:
                self._band(y, end, "#e1f0eb")
                ink = "#0b5b56"
            c.create_text(self.left, mid, anchor="w", text=self.labels[i], font=font, fill=ink)
            if row.checked:
                x = self.left//2
                mark = "#2e7a72" if row.enabled else ink
                if row.kind == "radiobutton":
                    r = max(3, round(3*self.scale))
                    c.create_oval(x-r, mid-r, x+r, mid+r, fill=mark, outline="")
                else:
                    self._stroke(x-p, mid, x-1, mid+p-1, x+p+1, mid-p, color=mark)
            if row.kind == "cascade":
                x = w-self.right//2
                self._stroke(x-p//2, mid-p, x+p//2, mid, x-p//2, mid+p, color=ink)
            elif self.shortcuts[i]:
                c.create_text(w-self.right, mid, anchor="e", text=self.shortcuts[i], font=self.small,
                              fill="#2b6b66" if current else "#68736f")

    def select(self, index):
        if index == self.active and self.control is None:
            return
        self.active = index
        self.control = None
        if index is not None and index not in self.spans:
            self.first = self._page_start(index) if index > max(self.spans) else index
        self.draw()

    def move(self, delta):
        choices = [row.index for row in self.rows if row.enabled]
        if choices:
            start = choices.index(self.active) if self.active in choices else (-1 if delta > 0 else 0)
            self.select(choices[(start+delta) % len(choices)])

    def scroll(self, delta):
        index = self._content(self.first-1, -1) if delta < 0 else self._content(max(self.spans)+1, 1)
        if index is None:
            return
        self.first = index if delta < 0 else self._page_start(index)
        self.active = self.control = None
        self.draw()


class PetMenu(MenuModel):
    """Keep Tk variables and invocation semantics without Win32 #32768 popups."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.panels = []
        self.hover_job = self.blur_job = None
        self.hover_panel = None
        self.pointer_panel = None
        self.pointer_point = None
        self.back_point = None
        self.pressed = None
        self._confirm_down = set()
        self.menu_font = self.small_font = None

    def winfo_ismapped(self):
        return bool(self.panels) or super().winfo_ismapped()

    def tk_popup(self, x, y, entry=""):
        if sys.platform != "win32":
            return super().tk_popup(x, y, entry)
        if self.panels:
            return
        origin = Point(x, y)
        self.display = enumerate_displays().for_point(origin)
        try:
            self.menu_font = tkfont.Font(root=self.master, family=UI_FONT, size=-round(13*self.display.scale))
            self.small_font = tkfont.Font(root=self.master, family=UI_FONT, size=-round(12*self.display.scale))
            panel = self._show(self, origin, None, entry)
            if panel in self.panels:
                panel.window.grab_set()
                panel.window.focus_force()
        except tk.TclError:
            self.dismiss()
            raise
        finally:
            if not self.panels:
                self.menu_font = self.small_font = None

    def _show(self, model, origin, parent, entry=""):
        try:
            rows = list(_rows(model))
            if not rows:
                return None
            panel = _Panel(self, model, origin, parent, rows)
            self.panels.append(panel)
            if entry != "":
                index = model.index(entry)
                if index is not None and rows[index].enabled:
                    panel.select(index)
                else:
                    panel.move(1)
            if parent is not None:
                parent.opened = parent.active
                parent.draw()
            panel.window.deiconify()
            repaint_overlay(panel.window)
            return panel
        except (tk.TclError, OSError):
            logging.getLogger(__name__).exception("Could not present context menu")
            self.dismiss()
            return None

    def bind_panel(self, window):
        window.protocol("WM_DELETE_WINDOW", self.dismiss)
        window.bind("<Motion>", self._motion)
        window.bind("<Leave>", self._leave)
        window.bind("<ButtonPress>", self._press)
        window.bind("<ButtonRelease-1>", self._release)
        window.bind("<MouseWheel>", self._wheel)
        window.bind("<KeyPress>", self._key)
        window.bind("<KeyRelease>", self._key_up)
        window.bind("<FocusOut>", self._focus_out)
        bind_escape(self.master, window, self._escape)

    def _focus_out(self, event):
        if not self.panels:
            return
        focused = str(self.tk.call("focus"))
        # A local grab can send focus back to the popup before the next
        # idle turn. Remember a real transfer to the owner or another dialog.
        # An empty path can also mean a transfer between our own panels.
        departed = bool(focused) and not self._owns_focus(focused)
        if departed:
            self._cancel_hover()
            self.pressed = None
            if self.blur_job is not None:
                self.master.after_cancel(self.blur_job)
        if departed or self.blur_job is None:
            self.blur_job = self.master.after_idle(self._check_focus, departed)

    def _owns_focus(self, focused, start=0):
        return any(focused == str(p.window) or focused.startswith(str(p.window)+".") for p in self.panels[start:])

    def _check_focus(self, departed):
        self.blur_job = None
        if departed or not self._owns_focus(str(self.tk.call("focus"))):
            self.dismiss()

    def _cancel_hover(self):
        if self.hover_job is not None:
            self.master.after_cancel(self.hover_job)
            self.hover_job = None
        self.hover_panel = None

    def _trim(self, count):
        self._cancel_hover()
        self.pressed = None
        self.pointer_panel = None
        if 0 < count < len(self.panels) and self._owns_focus(str(self.tk.call("focus")), count):
            self.panels[0].window.focus_set()
        while len(self.panels) > count:
            self.panels.pop().close()
        if self.panels and self.panels[-1].opened is not None:
            self.panels[-1].opened = None
            self.panels[-1].draw()
            self._restore_path(self.panels[-1])

    def dismiss(self):
        self._confirm_down.clear()
        if not self.panels:
            return
        self.back_point = None
        with suppress(tk.TclError):
            self.panels[0].window.grab_release()
        self._trim(0)
        if self.blur_job is not None:
            with suppress(tk.TclError):
                self.master.after_cancel(self.blur_job)
            self.blur_job = None
        self.menu_font = self.small_font = None

    def _hit(self, event):
        point = Point(event.x_root, event.y_root)
        for panel in reversed(self.panels):
            if panel.reveal is None and panel.bounds.contains(point):
                return panel, panel.hit(point.y-panel.bounds.y)
        return None, None

    def _leave(self, event):
        if self._hit(event)[0] is None:
            self._exit_path()

    def _exit_path(self):
        self._cancel_hover()
        if self.pointer_panel is not None and self.panels and self.pressed is None:
            self._restore_path(self.panels[-1])
            if self.panels[-1].reveal is None:
                self.panels[-1].select(None)
        self.pointer_panel = None

    def _panel_revealed(self, panel):
        # On a narrow screen a submenu can appear directly over a pending
        # parent hover. Windows sends no new motion for a stationary pointer.
        if (self.pointer_panel is not None and self.pointer_point is not None
                and panel.bounds.contains(self.pointer_point)
                and self.panels.index(self.pointer_panel) < self.panels.index(panel)):
            self._cancel_hover()
            self._restore_path(panel)
            self.pointer_panel = None

    def _restore_path(self, panel):
        # A diagonal crossing can briefly highlight a sibling of the open
        # branch. Entering the child confirms which branch the user meant.
        for depth in range(self.panels.index(panel)):
            self.panels[depth].select(self.panels[depth+1].parent_index)

    def _motion(self, event):
        if self.pressed is not None:
            return
        if self.back_point is not None:
            # The back bar can be directly above the parent cascade.
            # A synthetic motion on uncover or a tiny twitch is not a new visit.
            dx, dy = event.x_root-self.back_point.x, event.y_root-self.back_point.y
            if max(abs(dx), abs(dy)) <= 5*self.display.scale:
                return
            self.back_point = None
        panel, index = self._hit(event)
        if panel is None:
            self._exit_path()
            return
        self.pointer_point = Point(event.x_root, event.y_root)
        if panel is not self.pointer_panel:
            self._cancel_hover()
            self._restore_path(panel)
            self.pointer_panel = panel
        if isinstance(index, _Control):
            self._cancel_hover()
            if panel.control != index:
                panel.control = index
                panel.active = None
                panel.draw()
            return
        if panel.active == index and panel.control is None:
            if (index is None or panel is not self.panels[-1] or self.hover_job is not None
                    or panel.rows[index].kind != "cascade"):
                return
        self._cancel_hover()
        panel.select(index)
        if index is not None and (panel is not self.panels[-1] or panel.rows[index].kind == "cascade"):
            self.hover_panel = panel
            self.hover_job = self.master.after(180, self._expand, panel, False)

    def _expand(self, panel, keyboard):
        self._cancel_hover()
        if panel not in self.panels:
            return
        depth = self.panels.index(panel)+1
        if depth < len(self.panels) and self.panels[depth].parent_index == panel.active:
            child = self.panels[depth]
            if keyboard and child.active is None:
                child.move(1)
            return
        self._trim(depth)
        if panel.active is None or panel.rows[panel.active].kind != "cascade":
            return
        submenu = panel.model.nametowidget(panel.model.entrycget(panel.active, "menu"))
        self._show(submenu, None, panel, 0 if keyboard else "")

    def _press(self, event):
        self._cancel_hover()
        self.back_point = None
        panel, index = self._hit(event)
        self.pressed = None
        if panel is None:
            # Ignore a press in a still-hidden flyout, but keep the visible
            # parent interactive underneath it on narrow screens.
            point = Point(event.x_root, event.y_root)
            if not any(p.bounds.contains(point) for p in self.panels):
                self.dismiss()
        elif index is not None and event.num == 1:
            self._restore_path(panel)
            if not isinstance(index, _Control):
                panel.select(index)
            self.pressed = (panel, index)
        return "break"

    def _release(self, event):
        panel, index = self._hit(event)
        pressed, self.pressed = self.pressed, None
        if panel is not None and index is not None and pressed == (panel, index):
            if index == _Control.BACK:
                self.back_point = Point(event.x_root, event.y_root)
            self._activate(panel, index, False)
        return "break"

    def _activate(self, panel, index, keyboard):
        if index == _Control.BACK:
            self._trim(self.panels.index(panel))
        elif isinstance(index, _Control):
            self._trim(self.panels.index(panel)+1)
            panel.scroll(-1 if index == _Control.UP else 1)
        elif panel.rows[index].kind == "cascade":
            self._expand(panel, keyboard)
        else:
            # Game commands inspect keyboard ownership as soon as they start.
            # Restore it before invocation, then let dialogs take focus.
            self.master.focus_set()
            self.dismiss()
            panel.model.invoke(index)

    def _wheel(self, event):
        panel, _ = self._hit(event)
        if panel is not None and panel.capacity < len(panel.rows):
            self._trim(self.panels.index(panel)+1)
            panel.scroll(-1 if event.delta > 0 else 1)
            self._motion(event)
        return "break"

    def _escape(self, event):
        if len(self.panels) > 1:
            if self.panels[-1].header:
                self.back_point = Point(*self.master.winfo_pointerxy())
            self._trim(len(self.panels)-1)
        else:
            self.master.focus_set()
            self.dismiss()
        return "break"

    def _key_up(self, event):
        self._confirm_down.discard(physical_key(event))

    def _key(self, event):
        if not self.panels:
            return "break"
        key = physical_key(event)
        if key in ("Return", "KP_Enter", "space"):
            # Remember shortcuts too: releasing Ctrl or Alt before Return
            # must not turn the next key repeat into a menu command.
            if key in self._confirm_down:
                return "break"
            self._confirm_down.add(key)
            if self.pointer_panel is not None and self.pointer_panel.active is None:
                return "break"
        # Windows Tk reports Num Lock as Mod1 (0x8). Only Ctrl and Alt
        # indicate a shortcut rather than ordinary menu navigation.
        if getattr(event, "state", 0) & (0x4 | 0x20000):
            return "break"
        if key == "Left":
            if len(self.panels) > 1:
                self._escape(event)
            return "break"
        if key not in ("Down", "Up", "Home", "End", "Right", "Return", "KP_Enter", "space"):
            return "break"
        # A key pressed during the hover delay must follow the highlighted
        # parent, not a command still visible in its previous submenu.
        pending = self.hover_panel
        self._cancel_hover()
        self.back_point = None
        self.pointer_panel = None
        self.pressed = None
        if pending in self.panels and pending is not self.panels[-1]:
            self._trim(self.panels.index(pending)+1)
        panel = self.panels[-1]
        if key in ("Down", "Up", "Home", "End"):
            if key in ("Home", "End"):
                panel.select(None)
            panel.move(1 if key in ("Down", "Home") else -1)
        elif key == "Right":
            self._expand(panel, True)
        elif key in ("Return", "KP_Enter", "space") and panel.active is not None:
            self._activate(panel, panel.active, True)
        return "break"
