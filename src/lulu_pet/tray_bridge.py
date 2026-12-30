"""Tray callbacks communicate through a queue; only Tk's main thread touches Tk."""

from dataclasses import dataclass
import logging
import os
import sys
from queue import Empty, SimpleQueue
from threading import Lock

from lulu_pet.version import APP_TITLE, PROFILE_DIRECTORY

LOGGER = logging.getLogger(__name__)
WM_CANCELMODE = 0x001F
MENU_ITEMS = (
    ("显示 / 隐藏噜噜", "toggle"),
    ("恢复互动并显示", "restore"),
    ("纯观赏（点击穿透）", "observe"),
    ("大小与屏幕设置", "settings"),
    ("生活提醒", "reminders"),
    ("延后 10 分钟（仅本批可延后项）", "reminder_later"),
    ("跳过本批全部提醒", "reminder_skip"),
    ("免打扰 30 分钟", "reminders_mute"),
    ("结束免打扰", "reminders_resume"),
    ("结束橘子游戏", "cancel_fetch"),
    ("回到桌角", "home"),
    ("退出陪伴试玩", "quit"),
)


@dataclass(frozen=True)
class TrayReminderReply:
    response: str
    token: int


class _TrayCommands(SimpleQueue):
    # The Tk thread publishes just the current number. Native callbacks
    # never reach into the scheduler or a possibly retired Tk window.
    offered = None

    def put(self, item, block=True, timeout=None):
        if item in ("reminder_later", "reminder_skip"):
            token = self.offered
            if token is None:
                return
            item = TrayReminderReply("later" if item == "reminder_later" else "skip", token)
        super().put(item, block, timeout)


def _stop_icon(icon):
    try:
        if os.name == "nt" and getattr(icon, "_menu_hwnd", None):
            from pystray._util import win32
            # A native popup runs a modal loop inside the tray thread.
            # Dismiss it before posting pystray's ordinary stop message.
            win32.PostMessage(icon._menu_hwnd, WM_CANCELMODE, 0, 0)
    except OSError:
        LOGGER.warning("Could not dismiss Lulu's tray menu", exc_info=True)
    finally:
        icon.stop()


class TrayBridge:
    def __init__(self,image_path):
        self.image_path=image_path
        self.commands = _TrayCommands()
        self.icon=None
        self.status_menu=None
        self.closed=False
        self._startup_finished=False
        self._lifecycle_lock=Lock()

    def set_reminder_offer(self, token):
        self.commands.offered = token

    def start(self):
        if sys.platform == "darwin":
            from lulu_pet.macos import StatusMenu

            self.status_menu = StatusMenu(self.image_path, self.commands, MENU_ITEMS)
            return
        import pystray
        from PIL import Image
        def command(name):
            def send(icon,item):
                if not self.closed:self.commands.put(name)
            return send
        menu=pystray.Menu(*(pystray.MenuItem(title,command(name),default=name == "toggle")
                            for title,name in MENU_ITEMS))
        with Image.open(self.image_path) as image:
            self.icon=pystray.Icon(PROFILE_DIRECTORY,image.convert("RGBA"),APP_TITLE,menu=menu)
        self.icon.run_detached(setup=self._setup)

    def _setup(self, icon):
        # pystray's stop() is a no-op until its native message loop is ready.
        # If Tk closes first, this callback delivers the deferred shutdown.
        try:
            if not self.closed:
                icon.visible = True
        finally:
            with self._lifecycle_lock:
                self._startup_finished = True
                closed = self.closed
            if closed:
                _stop_icon(icon)

    @property
    def ready(self):
        if self.status_menu is not None:
            return not self.closed and self.status_menu.visible
        return bool(not self.closed and self.icon is not None and self.icon.visible)

    @property
    def backend(self):
        return self.status_menu.backend if self.status_menu is not None else "pystray" if self.icon is not None else None

    def drain(self):
        result=[]
        for _ in range(10):
            try:result.append(self.commands.get_nowait())
            except Empty:break
        return result

    def stop(self):
        with self._lifecycle_lock:
            if self.closed:
                return
            self.closed=True
            self.commands.offered = None
            icon = self.icon if self._startup_finished else None
        if icon is not None:
            _stop_icon(icon)
        if self.status_menu is not None:
            self.status_menu.close()
            self.status_menu = None
