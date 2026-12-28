"""Disposable reminder view; never receives a pet owner or production scheduler."""

import logging
import tkinter as tk

from lulu_pet.reminder_window import ReminderWindow
from lulu_pet.reminder_panel import DISPLAY_SIZES

LOGGER = logging.getLogger(__name__)


class ReminderPreview:
    def __init__(self, root, area, private=False, display_size="prominent", display_position="top_center",
                 asset_root=None, kinds=("water", "toilet", "rest"), on_close=None, return_to=None):
        self.root, self.area, self.private = root, area, private
        self.token = 1
        self.pending = kinds
        self.closed = False
        self.failed = False
        self.on_close = on_close
        self.return_to = return_to
        self.job = None
        self.prompt = ReminderWindow(root, self.respond, standard=True, title=f"噜噜提醒预览 · {DISPLAY_SIZES[display_size]}",
                                     display_size=display_size, display_position=display_position,
                                     asset_root=asset_root, on_dismiss=self._dismiss)
        try:
            self.prompt.show(self.pending, self.token, area, private)
            self.job = root.after(30000, self.close)
        except (OSError, tk.TclError):
            self.close()
            raise

    def respond(self, kind, response, token):
        if self.closed or token != self.token or kind not in self.pending or response not in {"done", "later", "later5", "later15", "skip"}:
            return False
        self.pending = tuple(value for value in self.pending if value != kind)
        if self.pending:
            try:
                self.prompt.show(self.pending, self.token, self.area, self.private)
            except (OSError, tk.TclError) as error:
                self.failed = True
                LOGGER.warning("Could not refresh the reminder preview: %s", error)
                self.close()
                return False
        else:
            self._return_focus()
            self.close()
        return True

    def _return_focus(self):
        # Only explicit user actions return to the editor. Its original
        # control may now be on a hidden tab.
        target = self.return_to
        if target is None or not target.winfo_exists():
            return
        if not target.winfo_viewable():
            target = target.winfo_toplevel()
        if target.winfo_viewable():
            target.focus_set()

    def _dismiss(self, _kinds, _token):
        self._return_focus()
        self.close(defer_destroy=True)

    def close(self, *, defer_destroy=False):
        if self.closed:
            return
        self.closed = True
        self.token += 1
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        self.return_to = None
        self.prompt.close(defer_destroy=defer_destroy)
        on_close, self.on_close = self.on_close, None
        if on_close:
            on_close(self)
