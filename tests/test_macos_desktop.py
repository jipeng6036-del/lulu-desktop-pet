"""Regression checks for the Aqua window and menu bar entry points."""

from pathlib import Path
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from lulu_pet.displays import Rect, enumerate_displays
from lulu_pet.tray_bridge import MENU_ITEMS, TrayBridge
from lulu_pet.window_styles import bind_context_menu, overlay_background, set_passthrough


@unittest.skipUnless(sys.platform == "darwin", "macOS Aqua and AppKit")
class MacDesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self._close_root)
        self.root.withdraw()

    def _close_root(self):
        if self.root.tk.call("info", "commands", "."):
            self.root.destroy()

    def test_quit_releases_the_bound_reopen_and_quit_commands(self):
        from lulu_pet.macos import configure_application

        owner = Mock()
        owner.close.side_effect = self.root.destroy
        configure_application(self.root, owner)
        self.root.tk.call("::tk::mac::ReopenApplication")
        owner._restore_interaction.assert_called_once()
        self.root.tk.call("::tk::mac::Quit")
        for name in ("::tk::mac::ReopenApplication", "::tk::mac::Quit"):
            self.assertFalse(self.root.tk.call("info", "commands", name))

    def test_passthrough_survives_remapping_and_restores_native_input(self):
        from AppKit import NSApplication, NSWindowStyleMaskTitled
        from Quartz import kCGNormalWindowLevel

        window = tk.Toplevel(self.root)
        window.withdraw()
        window.title("Lulu Overlay Input Verification")
        window.overrideredirect(True)
        self.assertEqual(overlay_background(window, "#f7fbff"), "systemTransparent")
        set_passthrough(window, True)
        window.deiconify()
        window.update()

        native = next(item for item in NSApplication.sharedApplication().windows() if item.title() == window.title())
        self.assertFalse(native.isOpaque())
        self.assertFalse(native.styleMask() & NSWindowStyleMaskTitled)
        self.assertFalse(native.canBecomeKeyWindow())
        self.assertTrue(native.ignoresMouseEvents())
        self.assertGreater(native.level(), kCGNormalWindowLevel)
        window.withdraw()
        window.deiconify()
        window.update()
        self.assertTrue(native.ignoresMouseEvents())
        set_passthrough(window, False)
        self.assertFalse(native.ignoresMouseEvents())

    def test_native_sprite_preserves_edge_alpha_and_hit_threshold(self):
        from AppKit import NSBitmapImageRep
        from lulu_pet.pet_window import PetWindow

        window = tk.Toplevel(self.root)
        window.withdraw()
        pet = PetWindow(window, Path(__file__).resolve().parents[1] / "assets/lulu")
        self.addCleanup(pet.close)
        window.deiconify()
        window.update_idletasks()

        native = pet.label._view.image()
        bitmap = next(rep for rep in native.representations() if isinstance(rep, NSBitmapImageRep))
        self.assertEqual((bitmap.pixelsWide(), bitmap.pixelsHigh()), (192, 208))
        source = pet.last_actor_pose.getchannel("A")
        samples = [
            (x, y, alpha)
            for y in range(160)
            for x in range(source.width)
            if 0 < (alpha := source.getpixel((x, y))) < 255
        ]
        self.assertTrue(any(alpha < 96 for _, _, alpha in samples))
        self.assertTrue(any(alpha >= 96 for _, _, alpha in samples))
        for x, y, alpha in samples:
            self.assertEqual(round(bitmap.colorAtX_y_(x, y).alphaComponent() * 255), alpha)
            self.assertEqual(pet._opaque_at(x, y), alpha >= 96)

    def test_right_click_and_control_click_open_context_menu(self):
        window = tk.Toplevel(self.root)
        label = tk.Label(window, text="噜噜")
        label.pack()
        window.update()
        opened, primary = Mock(), Mock()
        label.bind("<Button-1>", primary)
        bind_context_menu(label, opened)
        secondary = 2 if tk.TkVersion < 9 else 3
        label.event_generate(f"<ButtonPress-{secondary}>", x=5, y=5)
        label.event_generate(f"<ButtonRelease-{secondary}>", x=5, y=5)
        label.event_generate("<Control-ButtonPress-1>", x=5, y=5)
        label.event_generate("<Control-ButtonRelease-1>", x=5, y=5)
        self.assertEqual(opened.call_count, 2)
        primary.assert_not_called()

    def test_status_item_dispatches_restore_and_quit_to_the_tk_queue(self):
        bridge = TrayBridge(Path(__file__).resolve().parents[1] / "assets/lulu/idle/frame_001.png")
        self.addCleanup(bridge.stop)
        bridge.start()
        self.assertTrue(bridge.ready)
        self.assertEqual(bridge.backend, "cocoa")
        for name in ("observe", "restore", "quit"):
            index = [command for _, command in MENU_ITEMS].index(name)
            bridge.status_menu.menu.performActionForItemAtIndex_(index)
        self.assertEqual(bridge.drain(), ["observe", "restore", "quit"])
        bridge.stop()
        self.assertFalse(bridge.ready)

    def test_display_uses_logical_points_and_menu_and_dock_insets(self):
        from AppKit import NSMakeRect

        primary = Mock()
        primary.frame.return_value = NSMakeRect(0, 0, 1440, 900)
        primary.visibleFrame.return_value = NSMakeRect(0, 56, 1440, 820)
        primary.deviceDescription.return_value = {"NSScreenNumber": 11}
        secondary = Mock()
        secondary.frame.return_value = NSMakeRect(-1280, 900, 1280, 720)
        secondary.visibleFrame.return_value = NSMakeRect(-1280, 900, 1280, 696)
        secondary.deviceDescription.return_value = {"NSScreenNumber": 22}
        with patch("lulu_pet.macos.NSScreen", screens=lambda: [primary, secondary]):
            region = enumerate_displays()
        self.assertEqual(region.primary.work, Rect(0, 24, 1440, 820))
        self.assertEqual(region.primary.sprite_size(100), (192, 208))
        self.assertEqual(region.display("22").work, Rect(-1280, -696, 1280, 696))
