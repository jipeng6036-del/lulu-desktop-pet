"""A small, explicitly draggable prop window; never a fullscreen input overlay."""

from __future__ import annotations

import logging
from time import perf_counter
import tkinter as tk
from math import pi
from typing import Callable

from lulu_pet.movement import Point
from lulu_pet.frame_pacing import InteractionTimer
from lulu_pet.session_presence import desktop_available
from lulu_pet.window_styles import (
    MACOS, bind_context_menu, bind_escape, forward_overlay_close, native_mouse_state, noactivate_mover, overlay_background,
    own_overlay_window, predates_press, repaint_overlay, set_noactivate, set_passthrough, sprite_label,
)


LOGGER = logging.getLogger(__name__)
DRAG_POLL_MS = 4
SAMPLE_RETRY_MS = 40
DISMISSED_DRAG_OPACITY = 0.04


class ToyWindow:
    def __init__(self, root: tk.Tk, image: tk.PhotoImage, color: str,
                 on_grab: Callable[[Point], bool], on_drag: Callable[[Point], None],
                 on_release: Callable[[Point], None], on_cancel: Callable[[], None],
                 rotation_frames: list | None = None, *, free_drag: bool = False,
                 on_drag_cancel: Callable[[], None] | None = None, owned: bool = False) -> None:
        self.window = tk.Toplevel(root)
        forward_overlay_close(self.window, root)
        self.window.withdraw()
        self.window.title("噜噜的小橘子")
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        background = overlay_background(self.window, color)
        self.image = image
        self.rotation_frames = rotation_frames or [image]
        self.label = sprite_label(self.window, image=image, bg=background, bd=0, highlightthickness=0, cursor="hand2")
        self.label.pack()
        self.on_grab, self.on_drag, self.on_release = on_grab, on_drag, on_release
        self.on_cancel = on_cancel
        self.on_drag_cancel = on_drag_cancel or on_cancel
        self.owned = owned
        self.free_drag = free_drag
        self.visible = False
        self.dragging = False
        self._gesture = 0
        self._press_time = None
        self._drag_job = None
        self._dismiss_job = None
        self._dismiss_point = None
        self._move_native = None
        self._requested_origin = None
        self._last_pointer = None
        self._drag_foreground = None
        self._native_capture = None
        self._drag_timer = InteractionTimer()
        self._saw_primary_down = False
        self._waiting_for_sample = False
        self._first_button_up = None
        self._retried_up = False
        self.closed = False
        self.retiring = False
        self.retire_job = None
        self.opacity = 1.0
        self.shadow = None
        self.shadow_center = None
        self.label.bind("<ButtonPress-1>", self._press)
        self.label.bind("<B1-Motion>", self._drag)
        self.label.bind("<ButtonRelease-1>", self._release)
        bind_context_menu(self.label, lambda event: on_cancel())
        bind_escape(root, self.window, lambda event: on_cancel())
        self.window.bind("<Unmap>", self._unmap)

    def show(self, center: Point, angle: float = 0.0, opacity: float = 1.0, *,
             floor: int | None = None, immediate: bool = False) -> None:
        image = self.rotation_frames[round(angle / (2 * pi) * len(self.rotation_frames)) % len(self.rotation_frames)]
        self._show(center, image, opacity, immediate=immediate)
        contact = Point(center.x, floor) if floor is not None and opacity >= .98 else None
        self._show_shadow(contact)

    def _show(self, center: Point, image: tk.PhotoImage, opacity: float, *, immediate=False) -> None:
        if self.closed or self._dismiss_job is not None:
            return
        if self.retire_job is not None:
            self.window.after_cancel(self.retire_job)
            self.retire_job = None
        self.retiring = False
        if abs(self.opacity - opacity) > 0.001:
            self.window.attributes("-alpha", opacity)
            self.opacity = opacity
        if image is not self.image:
            self.image = image
            self.label.configure(image=image)
        self._place(center, immediate=immediate or self.dragging)
        if not self.visible and self.window.master.state() != "withdrawn":
            try:
                if self.owned:
                    own_overlay_window(self.window, self.window.master)
                if self.free_drag:
                    self._move_native = noactivate_mover(self.window)
                elif self.owned:
                    set_noactivate(self.window)
                if not MACOS:
                    # The layered wrapper may map before its Tk label has painted.
                    self.window.attributes("-alpha", 0.0)
                self.window.deiconify()
                repaint_overlay(self.window)
                if not MACOS:
                    self.window.attributes("-alpha", self.opacity)
            except OSError:
                LOGGER.exception("Could not show the orange without activating it")
                self.on_cancel()
                return
            self.visible = True

    def hide(self) -> None:
        if self.closed:
            return
        if self.retire_job is not None:
            self.window.after_cancel(self.retire_job)
            self.retire_job = None
        self.retiring = False
        self._show_shadow(None)
        self._clear_drag()
        self.visible = False
        if self._dismiss_job is not None:
            return
        if self._native_capture is not None and self._follow_dismissed_drag():
            self._drag_timer.set_active(True)
            self.opacity = DISMISSED_DRAG_OPACITY
            self.window.attributes("-alpha", self.opacity)
            self._dismiss_job = self.window.after(DRAG_POLL_MS, self._poll_dismissal)
            return
        self._finish_hiding()

    def retire(self) -> None:
        if self.closed or not self.visible:
            return
        if self.retiring:
            return
        self._clear_drag()
        self._show_shadow(None)
        self.retiring = True
        self.retire_job = self.window.after(16, self._fade, self.opacity, perf_counter())

    def _fade(self, start, started_at):
        if self.closed or not self.retiring:
            return
        self.retire_job = None
        duration = 9 * .016
        progress = min(1.0, (perf_counter() - started_at) / duration)
        self.opacity = start * (1 - progress)
        self.window.attributes("-alpha", max(0, self.opacity))
        if progress >= 1:
            self.hide()
        else:
            remaining_ms = max(1, round(1000 * duration * (1 - progress)))
            self.retire_job = self.window.after(min(16, remaining_ms), self._fade, start, started_at)

    def close(self) -> None:
        if not self.closed:
            self.hide()
            if self._dismiss_job is not None:
                self._finish_hiding()
            self.closed = True
            if self.shadow is not None:
                self.shadow.destroy()
                self.shadow = None
            self.window.destroy()

    def _show_shadow(self, center: Point | None) -> None:
        if not self.owned or not self.visible:
            center = None
        if center == self.shadow_center:
            return
        if center is None:
            self.shadow.withdraw()
            self.shadow_center = None
            return
        # This separate, click-through surface lets the ball's own hit mask
        # remain just the fruit even when its contact shadow extends below it.
        if self.shadow is None:
            color = "#f7fbff"
            width, height = max(5, round(self.image.width() * .57)), max(3, round(self.image.width() * .095))
            shadow = tk.Toplevel(self.window.master)
            shadow.withdraw()
            shadow.title("橘子落地影")
            shadow.overrideredirect(True)
            shadow.attributes("-topmost", True)
            shadow.attributes("-alpha", .42)
            background = overlay_background(shadow, color)
            try:
                from PIL import Image, ImageDraw, ImageTk
            except ImportError:
                canvas = tk.Canvas(shadow, width=width, height=height, background=background,
                                   borderwidth=0, highlightthickness=0, takefocus=False)
                canvas.create_oval(0, 0, width, height, fill="#50483c", outline="")
                canvas.pack()
            else:
                image = Image.new("RGBA" if MACOS else "RGB", (width, height), (0, 0, 0, 0) if MACOS else color)
                ImageDraw.Draw(image).ellipse((0, 0, width - 1, height - 1), fill="#50483c")
                self.shadow_photo = ImageTk.PhotoImage(image, master=shadow)
                sprite_label(shadow, image=self.shadow_photo, bg=background, bd=0, highlightthickness=0).pack()
            try:
                own_overlay_window(shadow, self.window.master)
                set_passthrough(shadow, True)
            except OSError:
                shadow.destroy()
                LOGGER.exception("Could not show an orange contact shadow")
                return
            self.shadow = shadow
            self.shadow_size = width, height
        width, height = self.shadow_size
        self.shadow.geometry(f"{width}x{height}+{center.x - width // 2}+{center.y - height // 2}")
        if self.shadow_center is None:
            self.shadow.deiconify()
            self.shadow.lower(self.window)
        self.shadow_center = center

    def follow_drag(self, center: Point) -> None:
        if self.free_drag and self.dragging and self.visible:
            self._place(center, immediate=True)

    def _painted(self, x, y):
        if not (0 <= x < self.image.width() and 0 <= y < self.image.height()):
            return False
        return not self.label.tk.getboolean(self.label.tk.call(str(self.image), "transparency", "get", x, y))

    def over_orange(self, point: Point | None) -> bool | None:
        if (point is None or self.closed or self.retiring or self.dragging or not self.visible
                or self._dismiss_job is not None or not self.label.winfo_viewable()):
            return None
        x, y = self.label.winfo_rootx(), self.label.winfo_rooty()
        # Tk geometry is deferred. Until the visible label has caught up,
        # neither the abandoned drag point nor the new position is a hit.
        if self._requested_origin != (x, y):
            return None
        return self._painted(point.x-x, point.y-y)

    def _press(self, event: tk.Event) -> None:
        if self.closed or self.retiring or self.dragging or self._dismiss_job is not None:
            return
        if not self._painted(event.x, event.y):
            return
        point = Point(event.x_root, event.y_root)
        if not self.on_grab(point) or self.closed:
            return
        self.dragging = True
        self._gesture += 1
        self._press_time = getattr(event, "time", None)
        self._last_pointer = point
        self.label.configure(cursor="fleur")
        if self.free_drag and self.label.winfo_viewable():
            # Tk already starts an implicit button capture. An explicit grab-release
            # while the physical button is down can replay a press into the app below.
            native = native_mouse_state()
            self._waiting_for_sample = native is None
            self._drag_foreground = native.foreground if native else None
            self._native_capture = None
            self._saw_primary_down = bool(native and native.primary_down)
            if self._saw_primary_down and self._capture_lost(native.capture):
                self._finish_drag(self._gesture)
                return
            self._drag_timer.set_active(not self._waiting_for_sample)
            self._schedule_drag_poll(self._gesture)
        elif not self.free_drag and self.label.winfo_viewable():
            try:
                self.label.grab_set()
            except tk.TclError:
                self._finish_drag(self._gesture)

    def _drag(self, event: tk.Event) -> None:
        if predates_press(event, self._press_time):
            return
        point = Point(event.x_root, event.y_root)
        if self.free_drag and self._native_capture is not None:
            # A queued motion can describe a point the Windows cursor already
            # left. Moving back there briefly uncovers the current hotspot.
            state = native_mouse_state()
            if (state is None or not state.primary_down or state.capture != self._native_capture
                    or self._foreground_changed(state.foreground)):
                return
            point = state.point
        if self._dismiss_job is not None:
            self._place_dismissed_drag(point)
        else:
            self._move_drag(point)

    def _release(self, event: tk.Event) -> None:
        if predates_press(event, self._press_time):
            return
        if self._dismiss_job is not None:
            if not self._follow_dismissed_drag():
                self._finish_hiding()
            return
        if self.dragging and self.free_drag and self._drag_job is not None:
            # Tk's release can beat the poll that would have noticed a new
            # foreground or a stolen capture. A normal up is uncaptured.
            native = native_mouse_state()
            if native is None:
                # Keep Tk's fallback when native sampling never started.
                lost = self._saw_primary_down and (self._first_button_up is None or not desktop_available())
            else:
                lost = (self._foreground_changed(native.foreground)
                        or (native.primary_down or native.capture is not None)
                        and self._capture_lost(native.capture))
            lost = lost or self.label.grab_current() is not None
            if lost:
                self._finish_drag(self._gesture)
                return
        self._finish_drag(self._gesture, Point(event.x_root, event.y_root))

    def _move_drag(self, point: Point) -> None:
        if self.dragging and self._last_pointer != point:
            self._last_pointer = point
            self.on_drag(point)

    def _schedule_drag_poll(self, gesture: int) -> None:
        delay = SAMPLE_RETRY_MS if self._waiting_for_sample else DRAG_POLL_MS
        self._drag_job = self.window.after(delay, self._poll_drag, gesture)

    def _poll_drag(self, gesture: int) -> None:
        if not self.dragging or gesture != self._gesture:
            return
        self._drag_job = None
        native = native_mouse_state()
        if (native is None and self._first_button_up is not None and self._saw_primary_down
                and self.label.grab_current() is None and desktop_available()):
            # One failed read between the first up sample and Tk's release
            # is inconclusive. Allow one more poll before using that point.
            if self._retried_up:
                self._finish_drag(gesture, self._first_button_up)
            else:
                self._retried_up = True
                self._schedule_drag_poll(gesture)
            return
        if self._waiting_for_sample:
            # Keep Tk's implicit capture usable when the first native sample
            # failed, but recover detection of missed releases as soon as possible.
            if native is None:
                self._schedule_drag_poll(gesture)
                return
            self._waiting_for_sample = False
            self._drag_timer.set_active(True)
        if (native is None or self._foreground_changed(native.foreground)
                or self.label.grab_current() is not None):
            self._finish_drag(gesture)
            return
        if native.primary_down:
            if self._capture_lost(native.capture):
                self._finish_drag(gesture)
                return
            self._saw_primary_down = True
            self._first_button_up = None
            self._retried_up = False
            self._move_drag(native.point)
        elif not desktop_available():
            self._finish_drag(gesture)
            return
        elif self._first_button_up is not None:
            point = self._first_button_up if self._saw_primary_down else None
            self._finish_drag(gesture, point)
            return
        else:
            # Give the normal Tk button-release event priority over the fallback.
            self._first_button_up = native.point
        if self.dragging and gesture == self._gesture:
            self._schedule_drag_poll(gesture)

    def _capture_lost(self, capture):
        if self._native_capture is None and capture is not None:
            if capture != self.label.winfo_id():
                return True
            self._native_capture = capture
        return capture != self._native_capture

    def _foreground_changed(self, foreground: int) -> bool:
        if not foreground:
            return False
        if not self._drag_foreground:
            self._drag_foreground = foreground
        return foreground != self._drag_foreground

    def _unmap(self, event: tk.Event) -> None:
        if event.widget is self.window:
            if self._dismiss_job is not None:
                self._finish_hiding()
            self._finish_drag(self._gesture)

    def _finish_drag(self, gesture: int, point: Point | None = None) -> None:
        if not self.dragging or gesture != self._gesture:
            return
        self._clear_drag()
        self._native_capture = None
        if point is None:
            self.on_drag_cancel()
        else:
            self.on_release(point)

    def _clear_drag(self) -> None:
        if not self.dragging:
            return
        self._drag_timer.set_active(False)
        self.dragging = False
        if self._drag_job is not None:
            self.window.after_cancel(self._drag_job)
            self._drag_job = None
        if not self.free_drag and self.label.grab_current() is self.label:
            self.label.grab_release()
        self._first_button_up = None
        self._retried_up = False
        self.label.configure(cursor="hand2")

    def _follow_dismissed_drag(self) -> bool:
        native = native_mouse_state()
        if (native is None or not native.primary_down or native.capture != self._native_capture
                or not desktop_available()):
            return False
        # Tk apps on Windows reconstruct button state beneath the cursor on a timer.
        # Keep the tiny prop covering the cursor until the original button is up.
        self._place_dismissed_drag(native.point)
        return True

    def _place_dismissed_drag(self, point: Point) -> None:
        if point != self._dismiss_point:
            self._dismiss_point = point
            self._place(point, immediate=True)

    def _poll_dismissal(self) -> None:
        self._dismiss_job = None
        if self._follow_dismissed_drag():
            self._dismiss_job = self.window.after(DRAG_POLL_MS, self._poll_dismissal)
        else:
            self._finish_hiding()

    def _finish_hiding(self) -> None:
        self._drag_timer.set_active(False)
        if self._dismiss_job is not None:
            self.window.after_cancel(self._dismiss_job)
            self._dismiss_job = None
        self._dismiss_point = self._native_capture = None
        self._move_native = None
        self.window.withdraw()

    def _place(self, center: Point, *, immediate: bool = False) -> None:
        width, height = self.image.width(), self.image.height()
        left, top = center.x - width // 2, center.y - height // 2
        self._requested_origin = (left, top)
        if immediate and self._move_native is not None:
            try:
                self._move_native(left, top)
                return
            except OSError:
                LOGGER.warning("Immediate orange window movement failed; using Tk positioning", exc_info=True)
                self._move_native = None
        self.window.geometry(f"{width}x{height}+{left}+{top}")
