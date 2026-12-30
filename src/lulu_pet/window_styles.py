"""Desktop input and overlay styles for this process's own Tk windows."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache
import logging
import os
import sys
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk
from weakref import ref

from lulu_pet.movement import Point


TRANSPARENT = 0x20
NOACTIVATE = 0x08000000
LAYERED = 0x80000
LOGGER = logging.getLogger(__name__)
MACOS = sys.platform == "darwin"
CONTEXT_BUTTON = "<Button-2>" if MACOS and tk.TkVersion < 9 else "<Button-3>"
UI_FONT = "PingFang SC" if MACOS else "Microsoft YaHei UI"


def bind_form_repeats(window):
    """Stop a held arrow or track when its control can no longer receive mouse-up."""
    # Tk's repeat timer belongs to the interpreter. Destroying the widget
    # alone can leave it firing against a hidden field or a dead window.
    if not window.tk.call("info", "commands", "::ttk::CancelRepeat"):
        return
    held = None

    def press(event):
        nonlocal held
        # The middle button jumps on a trough but repeats on a scrollbar arrow.
        if isinstance(event.widget, ttk.Scrollbar) or (
                event.num == 1 and isinstance(event.widget, (ttk.Spinbox, ttk.Scale))):
            held = event.widget, event.num

    def release(event):
        nonlocal held
        if held and event.num == held[1]:
            held = None

    def interrupt(event):
        nonlocal held
        if held and event.widget in (held[0], window):
            held = None
            window.tk.call("::ttk::CancelRepeat")

    for button in (1, 2):
        window.bind(f"<ButtonPress-{button}>", press, add="+")
        window.bind(f"<ButtonRelease-{button}>", release, add="+")
    for event in ("<Unmap>", "<FocusOut>", "<Destroy>"):
        window.bind(event, interrupt, add="+")


def overlay_background(window, color):
    if MACOS:
        from lulu_pet.macos import overlay_style

        window.wm_attributes("-transparent", True)
        overlay_style(window)
        color = "systemTransparent"
    else:
        window.wm_attributes("-transparentcolor", color)
    window.configure(background=color)
    return color


def sprite_label(window, **options):
    if MACOS:
        from lulu_pet.macos import SpriteLabel

        return SpriteLabel(window, **options)
    return tk.Label(window, **options)


def set_tool_window(window, enabled=True):
    if not MACOS:
        window.wm_attributes("-toolwindow", enabled)


def bind_context_menu(widget, callback):
    widget.bind(CONTEXT_BUTTON, callback)
    if MACOS:
        def context(event):
            callback(event)
            return "break"

        widget.bind("<Control-Button-1>", context)


def _arm_escape_watch(root, check_release):
    # Keep this function outside the bindings. Mutually recursive closures
    # would retain a Tk interpreter until an arbitrary thread ran cyclic GC.
    def watch_release():
        # Key-up can target an already destroyed control. The newly focused
        # widget may stay focused all the way through the next press.
        root._lulu_escape_job = None
        check_release()
        _arm_escape_watch(root, check_release)

    # An inactive thread's key state may be stale until focus returns.
    if getattr(root, "_lulu_escape_native", False) and getattr(root, "_lulu_escape_job", None) is None:
        focused = root.tk.call("focus")
        if focused and root.tk.call("winfo", "viewable", focused):
            root._lulu_escape_job = root.after(25, watch_release)


def bind_escape(root, window, callback):
    """Use one Escape press for one action, even if it closes the focused window."""
    def down():
        return _mouse_api().GetKeyState(0x1B) < 0

    def press(event):
        if not getattr(root, "_lulu_escape_held", False):
            root._lulu_escape_held = True
            # Tk and some accessibility clients can send a complete gesture
            # without changing the Windows input queue. Only infer a release
            # from a transition if the queue actually saw the key go down.
            root._lulu_escape_native = os.name == "nt" and down()
            _arm_escape_watch(root, check_release)
            callback(event)
        return "break"

    def release(_event):
        job = getattr(root, "_lulu_escape_job", None)
        if job is not None:
            root.after_cancel(job)
            root._lulu_escape_job = None
        root._lulu_escape_held = False
        root._lulu_escape_native = False
        root._lulu_escape_away = False

    def check_release(_event=None):
        if getattr(root, "_lulu_escape_held", False) and not down():
            release(None)

    def focus_out(event):
        # The key-up can go to another application after Alt+Tab. Do not
        # rearm while focus is moving between Lulu's own controls.
        # Returning to an ancestor widget can generate only FocusOut.
        if getattr(root, "_lulu_escape_native", False):
            check_release()
        if (event.widget is window and getattr(root, "_lulu_escape_held", False)
                and window.winfo_viewable() and not root.tk.call("focus")):
            if os.name == "nt":
                root._lulu_escape_away = True
            else:
                release(event)

    def focus_in(event):
        if (getattr(root, "_lulu_escape_native", False)
                or event.widget is window and getattr(root, "_lulu_escape_away", False)):
            root._lulu_escape_away = False
            check_release()
            _arm_escape_watch(root, check_release)

    window.bind("<Escape>", press)
    window.bind("<KeyRelease-Escape>", release)
    window.bind("<FocusOut>", focus_out, add="+")
    if os.name == "nt":
        # A queued release may have been addressed to a destroyed control.
        # Check this input queue on opening or returning, not on a transient
        # loss of focus between two windows in the same application.
        if window is not root:
            check_release()
        else:
            window.bind("<Destroy>", lambda event: release(event) if event.widget is root else None, add="+")
        window.bind("<FocusIn>", focus_in, add="+")


def forward_overlay_close(window, root):
    """Route native close requests for a borderless child to the app."""
    close = root.protocol("WM_DELETE_WINDOW")
    if close:
        window.protocol("WM_DELETE_WINDOW", close)


@dataclass(frozen=True)
class NativeMouseState:
    point: Point
    primary_down: bool
    foreground: int
    capture: int | None


@lru_cache(maxsize=1)
def _mouse_api():
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user.GetCursorPos.restype = wintypes.BOOL
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    user.GetKeyState.argtypes = [ctypes.c_int]
    user.GetKeyState.restype = ctypes.c_short
    user.GetSystemMetrics.argtypes = [ctypes.c_int]
    user.GetSystemMetrics.restype = ctypes.c_int
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetCapture.argtypes = []
    user.GetCapture.restype = wintypes.HWND
    return user


def desktop_pointer(root) -> Point | None:
    """Read one desktop-coordinate sample without relying on mouse messages."""
    if os.name != "nt":
        return Point(*root.winfo_pointerxy())
    point = wintypes.POINT()
    if not _mouse_api().GetCursorPos(ctypes.byref(point)):
        return None
    return Point(point.x, point.y)


def pointer_buttons_pressed() -> bool:
    """Exclude nearby drags from hover games without taking mouse capture."""
    if MACOS:
        from AppKit import NSEvent
        return bool(NSEvent.pressedMouseButtons())
    if os.name == "nt":
        pressed = _mouse_api().GetAsyncKeyState
        return any(pressed(button) < 0 for button in (1, 2, 4, 5, 6))
    return False


def native_mouse_state() -> NativeMouseState | None:
    """Read the pointer only while the caller owns a drag on this desktop."""
    if MACOS:
        from AppKit import NSEvent, NSWorkspace
        from Quartz import CGEventCreate, CGEventGetLocation

        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            return None
        point = CGEventGetLocation(CGEventCreate(None))
        return NativeMouseState(Point(round(point.x), round(point.y)),
                                bool(NSEvent.pressedMouseButtons() & 1), front.processIdentifier(), None)
    user = _mouse_api()
    point = wintypes.POINT()
    foreground = user.GetForegroundWindow()
    if not user.GetCursorPos(ctypes.byref(point)):
        return None
    # SM_SWAPBUTTON selects the physical button corresponding to Tk's logical button 1.
    primary = 0x02 if user.GetSystemMetrics(23) else 0x01
    return NativeMouseState(Point(point.x, point.y), user.GetAsyncKeyState(primary) < 0,
                            foreground or 0, user.GetCapture())


def capture_flags(widget):
    """Report current ownership, independent of what was recorded at press time."""
    return {"grabbed": widget.grab_current() is widget,
            "native_capture": os.name == "nt" and _mouse_api().GetCapture() == widget.winfo_id()}


def predates_press(event, pressed_at):
    """Compare Tk mouse times across the Win32 millisecond counter wrap."""
    timestamp = getattr(event, "time", None)
    return (isinstance(pressed_at, int) and isinstance(timestamp, int)
            and bool((timestamp-pressed_at) & 0x80000000))


@dataclass
class PointerPress:
    """Track one Tk press. Only follow capture that Windows gave this widget."""

    timestamp: int | None = None
    capture: int | None = None
    up_since: float | None = None
    outcome: str | None = None
    owner: int | None = None

    @classmethod
    def start(cls, widget, event):
        timestamp = getattr(event, "time", None)
        press = cls(timestamp if isinstance(timestamp, int) else None)
        if os.name == "nt" and press.timestamp is not None:
            press.owner = widget.winfo_id()
            state = native_mouse_state()
            if state and state.primary_down and state.capture == press.owner:
                press.capture = state.capture
        return press

    def predates_press(self, event):
        return predates_press(event, self.timestamp)

    def lost(self, now, *, releasing=False):
        if self.owner is None:
            return False
        state = native_mouse_state()
        if state is None:
            self.up_since = None
            return self.capture is not None
        if state.primary_down:
            self.up_since = None
            # The first sample can be missing. Upgrade the fallback only if
            # Windows subsequently reports this exact widget holding the press.
            if state.capture == self.owner:
                self.capture = state.capture
            return self.capture is not None and state.capture != self.capture
        if releasing:
            return False
        # A lost up can leave a tap latched even before any drag or grab.
        # Require sustained button-up and give queued Tk releases priority.
        if self.up_since is None:
            self.up_since = now
        return now - self.up_since >= .05


def _native(root, *, flush=True):
    if os.name != "nt":
        raise OSError("Click-through requires Windows")
    if flush:
        root.update_idletasks()
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    handle = user.GetAncestor(root.winfo_id(), 2)
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    if not handle or pid.value != os.getpid():
        raise OSError("Refusing to alter a window outside this process")
    getter = user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.GetWindowLongW
    setter = user.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.SetWindowLongW
    getter.argtypes, getter.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
    setter.argtypes, setter.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
    return user, handle, getter, setter


def extended_style(root):
    _, handle, getter, _ = _native(root)
    return getter(handle, -20)


def focus_on_click(widget):
    """Return keys to a clicked pet without activating a background window."""
    widget.focus_set()
    if os.name != "nt" or widget.tk.call("focus"):
        return
    # Tk only remembers the next focus target when the Windows input queue
    # has no focus. Supply it for the already-active window only.
    root = widget.winfo_toplevel()
    try:
        user, handle, _, _ = _native(root, flush=False)
    except OSError:
        return
    user.GetActiveWindow.argtypes, user.GetActiveWindow.restype = [], wintypes.HWND
    user.GetFocus.argtypes, user.GetFocus.restype = [], wintypes.HWND
    if user.GetActiveWindow() == handle and not user.GetFocus():
        user.SetFocus.argtypes, user.SetFocus.restype = [wintypes.HWND], wintypes.HWND
        user.SetFocus(root.winfo_id())


def set_noactivate(root):
    """Let an owned overlay receive clicks without stealing keyboard focus."""
    if MACOS:
        from lulu_pet.macos import overlay_style

        overlay_style(root)
        return
    user, handle, getter, setter = _native(root)
    wanted = getter(handle, -20) | NOACTIVATE
    ctypes.set_last_error(0)
    if not setter(handle, -20, wanted) and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    if not getter(handle, -20) & NOACTIVATE:
        raise OSError("Reminder activation style readback mismatch")
    return user, handle


def own_overlay_window(window, root):
    """Keep an overlay above its own pet in the native Z order."""
    if os.name != "nt":
        return
    user, hwnd, _, setter = _native(window)
    _, owner, _, _ = _native(root)
    user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetWindow.restype = wintypes.HWND
    if user.GetWindow(hwnd, 4) != owner:  # GW_OWNER
        ctypes.set_last_error(0)
        if not setter(hwnd, -8, owner) and ctypes.get_last_error():  # GWLP_HWNDPARENT
            raise ctypes.WinError(ctypes.get_last_error())
        if user.GetWindow(hwnd, 4) != owner:
            raise OSError("Overlay owner readback mismatch")


@lru_cache(maxsize=1)
def _subclass_api():
    controls = ctypes.WinDLL("comctl32", use_last_error=True)
    result = ctypes.c_ssize_t
    proc_type = ctypes.WINFUNCTYPE(result, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                  wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t)
    install = controls.SetWindowSubclass
    install.argtypes = [wintypes.HWND, proc_type, ctypes.c_size_t, ctypes.c_size_t]
    install.restype = wintypes.BOOL
    remove = controls.RemoveWindowSubclass
    remove.argtypes = [wintypes.HWND, proc_type, ctypes.c_size_t]
    remove.restype = wintypes.BOOL
    forward = controls.DefSubclassProc
    forward.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    forward.restype = result
    return proc_type, install, remove, forward


def physical_key(event):
    """Win32 Tk reports both Enter keys as Return, with an extended keypad bit."""
    if os.name == "nt" and event.keysym == "Return" and getattr(event, "state", 0) & 0x40000:
        return "KP_Enter"
    return event.keysym


def guard_game_repeats(root, interrupted):
    """Keep a held action key from starting a new turn after a focus change."""
    if os.name != "nt":
        return None
    # Tk receives keyboard messages on the pet's client HWND, even when
    # the canvas label has focus. The settings editor has its own HWND.
    _native(root, flush=False)
    client = root.winfo_id()
    proc_type, install, remove, forward = _subclass_api()
    actions = {0x20: "space", 0x0D: "Return"}

    @proc_type
    def proc(window, message, wparam, lparam, subclass, _):
        if message == 0x0082:  # WM_NCDESTROY
            remove(window, callback(), subclass)
        elif message in (0x0100, 0x0102) and lparam & (1 << 30):
            # WM_KEYDOWN and the matching translated WM_CHAR can both be
            # queued. Their previous-state bit is lost in Tk's KeyPress.
            key = "KP_Enter" if wparam == 0x0D and lparam & (1 << 24) else actions.get(wparam)
            if key in interrupted:
                return 0
        return forward(window, message, wparam, lparam)

    # GameKeys holds the strong reference through root.destroy(). The
    # native thunk only needs to look itself up to remove the subclass.
    callback = ref(proc)
    if not install(client, proc, 2, 0):
        raise OSError("Could not install the pet's game repeat guard")
    return proc


def noactivate_on_hit(root, widget, matches):
    """Let a matched widget pixel receive the click without activating Tk."""
    if MACOS:
        # The Aqua pet is already an override-redirect window that cannot become key.
        return True
    user, hwnd, _, _ = _native(root, flush=False)
    client = widget.winfo_id()
    screen_to_client = user.ScreenToClient
    screen_to_client.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    screen_to_client.restype = wintypes.BOOL
    mouse = _mouse_api()
    proc_type, install, remove, forward = _subclass_api()

    @proc_type
    def proc(window, message, wparam, lparam, subclass, _):
        if message == 0x0021:  # WM_MOUSEACTIVATE
            # Tk can dispatch this while Tcl_DoOneEvent owns the thread state.
            # Neither coordinate conversion nor matches may call Tcl here.
            try:
                point = wintypes.POINT()
                if (mouse.GetCursorPos(ctypes.byref(point))
                        and screen_to_client(client, ctypes.byref(point))
                        and matches(point.x, point.y)):
                    return 3  # MA_NOACTIVATE, with the click still delivered.
            except Exception:
                LOGGER.exception("Could not route mouse activation for the gift")
        elif message == 0x0082:  # WM_NCDESTROY
            remove(window, callback(), subclass)
        return forward(window, message, wparam, lparam)

    callback = ref(proc)
    if not install(hwnd, proc, 1, 0):
        raise OSError("Could not install the gift's mouse activation handler")
    return proc


def noactivate_mover(root):
    """Build a position-only move for the overlay's own wrapper window."""
    if MACOS:
        set_noactivate(root)

        def move(left: int, top: int) -> None:
            root.geometry(f"+{left}+{top}")

        return move
    user, handle = set_noactivate(root)
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user.SetWindowPos.restype = wintypes.BOOL

    def move(left: int, top: int) -> None:
        # NOSIZE | NOZORDER | NOACTIVATE | NOOWNERZORDER
        if not user.SetWindowPos(handle, None, left, top, 0, 0, 0x0215):
            raise ctypes.WinError(ctypes.get_last_error())

    return move


def show_noactivate(root):
    """Raise this process's visible overlay without activating its owner."""
    set_noactivate(root)
    if MACOS:
        root.lift()
        return
    user, handle, _, _ = _native(root)
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    if not user.SetWindowPos(handle, -1, 0, 0, 0, 0, 0x53):
        raise ctypes.WinError(ctypes.get_last_error())


@lru_cache(maxsize=1)
def _menu_compositor():
    if os.name != "nt":
        return None
    try:
        dwm = ctypes.WinDLL("dwmapi")
        cloak = dwm.DwmSetWindowAttribute
        cloak.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.POINTER(wintypes.BOOL), wintypes.DWORD]
        cloak.restype = ctypes.c_long
        draw = ctypes.WinDLL("gdi32").GdiFlush
        draw.argtypes, draw.restype = [], wintypes.BOOL
        present = dwm.DwmFlush
        present.argtypes, present.restype = [], ctypes.c_long
        return cloak, draw, present
    except (AttributeError, OSError):
        return None


_menu_flush_thread = None


def _start_menu_flush(present):
    """Only the Tk thread starts waits. Never queue behind a stuck compositor."""
    global _menu_flush_thread
    if _menu_flush_thread is not None and _menu_flush_thread.is_alive():
        return None
    # DwmFlush can block for hundreds of ms. Pass only the native function
    # to the worker, never the HWND, a Tk object or a bound panel method.
    worker = Thread(name="LuluMenuPresent", target=present, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        return None
    _menu_flush_thread = worker
    return worker


def defer_window_visibility(window, *, fixed_wrapper=False, revision=None):
    """Return a nonblocking reveal step, or None for a regular opaque window."""
    api = _menu_compositor()
    if api is None:
        return None
    cloak, draw, present = api
    _, handle, _, _ = _native(window, flush=False)
    client = window.winfo_id()

    def set_cloaked(hidden):
        value = wintypes.BOOL(hidden)
        return cloak(handle, 13, ctypes.byref(value), ctypes.sizeof(value)) == 0  # DWMWA_CLOAK

    if not set_cloaked(True):
        return None
    worker = deadline = last_revision = None

    def reveal():
        nonlocal worker, deadline, last_revision
        if revision is not None:
            current = revision()
            if current != last_revision:
                # A previous compositor flush cannot include a replacement
                # page which was painted while the window was still masked.
                worker = deadline = None
                last_revision = current
        if deadline is None:
            # A clean Win32 update region can precede Tk's actual canvas draw.
            # Only the drawing thread can submit its GDI batch.
            draw()
            deadline = monotonic()+.034  # at most two 60 Hz intervals of waiting
        # The parent may have owned the single slot on our first attempt.
        # Its earlier flush cannot include the child's later GDI work.
        if worker is None and monotonic() < deadline:
            worker = _start_menu_flush(present)
        if (worker is None or worker.is_alive()) and monotonic() < deadline:
            return False
        current = _native(window, flush=False)[1]
        if window.winfo_id() != client:
            raise OSError("Window changed before first paint")
        if current != handle:
            if fixed_wrapper:
                raise OSError("Menu window changed before first paint")
            # Tk can recreate a transient's wrapper when its owner maps.
            # The same Tk client is alive in a new, unmasked native window.
            # The old HWND no longer belongs to this editor. Never reuse it.
            return True
        if not set_cloaked(False):
            raise OSError("Could not reveal the window")
        return True

    return reveal


def defer_menu_visibility(window):
    return defer_window_visibility(window, fixed_wrapper=True)


def repaint_overlay(window):
    """Flush layout and paint every child of an owned overlay synchronously."""
    window.update_idletasks()
    if MACOS:
        return
    user, handle, _, _ = _native(window, flush=False)
    user.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HRGN, wintypes.UINT]
    user.RedrawWindow.restype = wintypes.BOOL
    # INVALIDATE | ERASE | ALLCHILDREN | UPDATENOW
    if not user.RedrawWindow(handle, None, None, 0x185):
        raise ctypes.WinError(ctypes.get_last_error())
    window.update_idletasks()


def _layer_alpha(user, handle, opacity):
    user.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF,
                                               ctypes.c_ubyte, wintypes.DWORD]
    user.SetLayeredWindowAttributes.restype = wintypes.BOOL
    if not user.SetLayeredWindowAttributes(handle, 0, opacity, 2):  # LWA_ALPHA
        raise ctypes.WinError(ctypes.get_last_error())


def set_card_visible(window, visible):
    """Change only a game card's opacity. Tk's -alpha also resets NOACTIVATE."""
    user, handle, getter, _ = _native(window, flush=False)
    if not getter(handle, -20) & LAYERED:
        raise OSError("Expected a layered game card")
    _layer_alpha(user, handle, 255 if visible else 0)


def set_passthrough(root, enabled, *, stable_layer=False):
    if MACOS:
        from lulu_pet.macos import overlay_style

        overlay_style(root, passthrough=enabled)
        return
    user, handle, getter, setter = _native(root)
    style = getter(handle, -20)
    mask = TRANSPARENT | NOACTIVATE | LAYERED
    if stable_layer:
        wanted = style | LAYERED | NOACTIVATE
        wanted = wanted | TRANSPARENT if enabled else wanted & ~TRANSPARENT
    elif enabled:
        if not hasattr(root, "_lulu_original_input_style"):
            root._lulu_original_input_style = style & mask
        wanted = style | mask
    else:
        wanted = (style & ~mask) | getattr(root, "_lulu_original_input_style", style & mask)
    if style != wanted:
        ctypes.set_last_error(0)
        if not setter(handle, -20, wanted) and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
    if wanted & LAYERED and not style & LAYERED:
        # Tk initialized windows that already use a color key or alpha.
        # A newly layered, opaque card needs its own compositor attributes.
        try:
            _layer_alpha(user, handle, 255)
        except OSError:
            setter(handle, -20, style)
            raise
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    # Retain the existing painted surface when toggling hit testing alone.
    flags = 0x17 if stable_layer else 0x37
    if not user.SetWindowPos(handle, 0, 0, 0, 0, 0, flags):
        raise ctypes.WinError(ctypes.get_last_error())
    if getter(handle, -20) & mask != wanted & mask:
        raise OSError("Click-through style readback mismatch")
    if not enabled and hasattr(root, "_lulu_original_input_style"):
        del root._lulu_original_input_style

