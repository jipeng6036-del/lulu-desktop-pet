from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lulu_pet.tray_bridge import TrayBridge, TrayReminderReply


class FakeIcon:
    def __init__(self,*args,**kwargs):
        self.visible=False
        self.items=kwargs["menu"]
        self.stops = 0
    def run_detached(self, setup):self.setup = setup
    def stop(self):
        self.stops += 1
        self.visible = False


class TrayBridgeTests(unittest.TestCase):
    def make_tray(self):
        module=SimpleNamespace(Icon=FakeIcon,Menu=lambda *items:items,
                               MenuItem=lambda text,action,**kwargs:(text,action))
        icon=Path(__file__).resolve().parents[1]/"assets/lulu/idle/frame_001.png"
        tray=TrayBridge(icon)
        with (patch("lulu_pet.tray_bridge.sys", SimpleNamespace(platform="win32")),
              patch.dict("sys.modules", {"pystray": module})):
            tray.start()
        return tray

    def test_native_callbacks_only_queue_commands_and_stop_is_idempotent(self):
        tray = self.make_tray()
        tray.icon.setup(tray.icon)
        self.assertTrue(tray.icon.visible)
        tray.set_reminder_offer(17)
        for _,callback in tray.icon.items:callback(None,None)
        self.assertTrue(tray.ready)
        self.assertEqual(tray.drain(),["toggle","restore","observe","settings","reminders",
                                       TrayReminderReply("later", 17), TrayReminderReply("skip", 17),
                                       "reminders_mute","reminders_resume",
                                       "cancel_fetch"])
        self.assertEqual(tray.drain(),["home","quit"])
        self.assertEqual(tray.drain(),[])
        tray.stop()
        tray.stop()
        self.assertFalse(tray.icon.visible)
        self.assertFalse(tray.ready)
        self.assertEqual(tray.icon.stops, 1)

    def test_close_before_native_tray_start_is_delivered_when_setup_runs(self):
        tray = self.make_tray()
        tray.stop()
        self.assertEqual(tray.icon.stops, 0)
        tray.icon.setup(tray.icon)
        self.assertEqual(tray.icon.stops, 1)
        self.assertFalse(tray.icon.visible)
