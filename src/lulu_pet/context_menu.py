"""Opaque Windows popup panels backed by the existing Tk menu commands."""

from dataclasses import dataclass
import logging
import sys
import tkinter as tk
from tkinter import font as tkfont

from lulu_pet.displays import Rect, enumerate_displays
from lulu_pet.movement import Point
from lulu_pet.window_styles import UI_FONT, bind_escape, own_overlay_window, repaint_overlay, set_tool_window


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


class _Panel:
    """Lay out every line before showing the window, including nested menus."""

    def __init__(self, owner, model, origin, parent):
        self.model = model
        self.rows = list(_rows(model))
        self.active = None
        self.first = 0
        self.font = owner.menu_font
        self.pad = max(4, self.font.metrics("linespace") // 4)
        self.step = self.font.metrics("linespace") + 2 * self.pad
        self.side = self.step
        work = owner.display.work
        label_width = max((self.font.measure(row.label) for row in self.rows), default=0)
        shortcut_width = max((self.font.measure(row.shortcut) for row in self.rows), default=0)
        width = label_width + 2*self.side + 2*self.pad
        if shortcut_width:
            width += shortcut_width + self.pad
        width = min(work.width, max(6*self.step, width))
        self.capacity = max(1, min(len(self.rows), (work.height - 2*self.pad)//self.step))
        height = min(work.height, self.capacity*self.step + 2*self.pad)
        self.leftward = False
        if parent is not None:
            left, right = parent.bounds.x-work.x, work.right-parent.bounds.right
            self.leftward = (parent.leftward and left >= width) or (right < width and left > right)
            x = parent.bounds.x-width if self.leftward else parent.bounds.right
            origin = Point(x, parent.bounds.y+(parent.active-parent.first)*parent.step)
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
            self.canvas = tk.Canvas(window, background="#fffefa", highlightthickness=0, bd=0)
            self.canvas.pack(fill="both", expand=True)
            self.draw()
            owner.bind_panel(window)
            own_overlay_window(window, owner.master)
        except Exception:
            self.window.destroy()
            raise

    def draw(self):
        c, w, p = self.canvas, self.bounds.width, self.pad
        c.delete("all")
        c.create_rectangle(0, 0, w-1, self.bounds.height-1, outline="#c7c9c5")
        for line, row in enumerate(self.rows[self.first:self.first+self.capacity]):
            y = p+line*self.step
            mid = y+self.step//2
            if row.kind == "separator":
                c.create_line(p*2, mid, w-p*2, mid, fill="#dedfd9")
                continue
            if row.index == self.active:
                c.create_rectangle(p, y, w-p, y+self.step, fill="#d8eee9", outline="")
            ink = ("#075f5b" if row.index == self.active else "#253437") if row.enabled else "#848d90"
            c.create_text(self.side, mid, anchor="w", text=row.label, font=self.font, fill=ink)
            if row.checked:
                x = self.side//2
                if row.kind == "radiobutton":
                    c.create_oval(x-p, mid-p, x+p, mid+p, fill=ink, outline="")
                else:
                    c.create_line(x-p, mid, x-1, mid+p, x+p+2, mid-p, fill=ink, width=2)
            if row.kind == "cascade":
                x = w-self.side//2
                c.create_line(x-p//2, mid-p, x+p//2, mid, x-p//2, mid+p, fill=ink, width=2)
            elif row.shortcut:
                c.create_text(w-2*p, mid, anchor="e", text=row.shortcut, font=self.font, fill=ink)
        for y, direction, show in ((p, -1, self.first > 0),
                                   (self.bounds.height-p, 1, self.first+self.capacity < len(self.rows))):
            if show:
                x = w//2
                c.create_line(x-p, y, x, y+direction*(p-2), x+p, y, fill="#075f5b", width=2)

    def select(self, index):
        if index == self.active:
            return
        self.active = index
        if index is not None:
            self.first = max(index-self.capacity+1, min(self.first, index))
        self.draw()

    def move(self, delta):
        choices = [row.index for row in self.rows if row.enabled]
        if choices:
            start = choices.index(self.active) if self.active in choices else (-1 if delta > 0 else 0)
            self.select(choices[(start+delta) % len(choices)])


class PetMenu(tk.Menu):
    """Keep Tk variables and invocation semantics without Win32 #32768 popups."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.panels = []
        self.hover_job = self.blur_job = None
        self.pressed = None
        self.menu_font = None

    def winfo_ismapped(self):
        return bool(self.panels) or super().winfo_ismapped()

    def tk_popup(self, x, y, entry=""):
        if sys.platform != "win32":
            return super().tk_popup(x, y, entry)
        if self.panels:
            return
        origin = Point(x, y)
        self.display = enumerate_displays().for_point(origin)
        self.menu_font = tkfont.Font(root=self.master, family=UI_FONT, size=-round(13*self.display.scale))
        panel = self._show(self, origin, None)
        if panel in self.panels:
            try:
                panel.window.grab_set()
                panel.window.focus_force()
            except tk.TclError:
                self.dismiss()
                raise

    def _show(self, model, origin, parent):
        try:
            panel = _Panel(self, model, origin, parent)
            self.panels.append(panel)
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
        window.bind("<ButtonPress>", self._press)
        window.bind("<ButtonRelease-1>", self._release)
        window.bind("<MouseWheel>", self._wheel)
        window.bind("<KeyPress>", self._key)
        window.bind("<FocusOut>", self._focus_out)
        bind_escape(self.master, window, self._escape)

    def _focus_out(self, event):
        if self.panels and self.blur_job is None:
            self.blur_job = self.master.after_idle(self._check_focus)

    def _check_focus(self):
        self.blur_job = None
        focused = str(self.tk.call("focus"))
        if not any(focused == str(p.window) or focused.startswith(str(p.window)+".") for p in self.panels):
            self.dismiss()

    def _cancel_hover(self):
        if self.hover_job is not None:
            self.master.after_cancel(self.hover_job)
            self.hover_job = None

    def _trim(self, count):
        self._cancel_hover()
        while len(self.panels) > count:
            self.panels.pop().window.destroy()

    def dismiss(self):
        if not self.panels:
            return
        self.pressed = None
        self.panels[0].window.grab_release()
        self._trim(0)
        if self.blur_job is not None:
            self.master.after_cancel(self.blur_job)
            self.blur_job = None
        self.menu_font = None

    def _hit(self, event):
        point = Point(event.x_root, event.y_root)
        for panel in reversed(self.panels):
            if panel.bounds.contains(point):
                line = (point.y-panel.bounds.y-panel.pad)//panel.step
                if 0 <= line < panel.capacity:
                    row = panel.rows[panel.first+line]
                    if row.enabled:
                        return panel, row.index
                return panel, None
        return None, None

    def _motion(self, event):
        panel, index = self._hit(event)
        if panel is None:
            return
        if panel.active == index:
            if (index is None or panel is not self.panels[-1] or self.hover_job is not None
                    or panel.rows[index].kind != "cascade"):
                return
        self._cancel_hover()
        panel.select(index)
        if panel is not self.panels[-1] or (index is not None and panel.rows[index].kind == "cascade"):
            self.hover_job = self.master.after(180, self._expand, panel, False)

    def _expand(self, panel, keyboard):
        self._cancel_hover()
        if panel not in self.panels:
            return
        self._trim(self.panels.index(panel)+1)
        if panel.active is None or panel.rows[panel.active].kind != "cascade":
            return
        submenu = panel.model.nametowidget(panel.model.entrycget(panel.active, "menu"))
        child = self._show(submenu, None, panel)
        if keyboard and child in self.panels:
            child.move(1)

    def _press(self, event):
        self._cancel_hover()
        panel, index = self._hit(event)
        self.pressed = None
        if panel is None:
            self.dismiss()
        elif index is not None and event.num == 1:
            panel.select(index)
            self.pressed = (panel, index)
        return "break"

    def _release(self, event):
        panel, index = self._hit(event)
        pressed, self.pressed = self.pressed, None
        if panel is not None and index is not None and pressed == (panel, index):
            self._activate(panel, index, False)
        return "break"

    def _activate(self, panel, index, keyboard):
        if panel.rows[index].kind == "cascade":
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
            panel.first = min(len(panel.rows)-panel.capacity, max(0, panel.first+(-1 if event.delta > 0 else 1)))
            panel.active = None
            panel.draw()
        return "break"

    def _escape(self, event):
        if len(self.panels) > 1:
            self._trim(len(self.panels)-1)
            self.panels[0].window.focus_set()
        else:
            self.master.focus_set()
            self.dismiss()
        return "break"

    def _key(self, event):
        if not self.panels:
            return "break"
        self._cancel_hover()
        panel = self.panels[-1]
        key = event.keysym
        if key in ("Down", "Up", "Home", "End"):
            if key in ("Home", "End"):
                panel.select(None)
            panel.move(1 if key in ("Down", "Home") else -1)
        elif key == "Left" and len(self.panels) > 1:
            self._escape(event)
        elif key == "Right":
            self._expand(panel, True)
        elif key in ("Return", "KP_Enter", "space") and panel.active is not None:
            self._activate(panel, panel.active, True)
        return "break"
