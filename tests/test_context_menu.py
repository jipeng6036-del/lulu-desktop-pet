"""Regression checks for first presentation and navigation of the Windows pet menu."""

import sys
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lulu_pet.context_menu import PetMenu
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.window_styles import repaint_overlay


@unittest.skipUnless(sys.platform == "win32", "Windows menu panels")
class ContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("160x180+500+300")
        self.errors = []
        self.root.report_callback_exception = lambda *error: self.errors.append(error)
        self.root.update()
        self.menu = PetMenu(self.root, tearoff=False)
        self.var = tk.BooleanVar(self.root, True)
        self.color = tk.StringVar(self.root, "mint")
        self.action = Mock()
        self.sub = tk.Menu(self.menu, tearoff=False)
        self.menu.add_cascade(label="互动", menu=self.sub)
        self.menu.add_command(label="设置", accelerator="Ctrl+,", command=self.action)
        self.sub.add_checkbutton(label="安静模式", variable=self.var)
        self.sub.add_separator()
        self.sub.add_command(label="休息", state="disabled")
        self.sub.configure(postcommand=lambda: self.sub.entryconfigure(2, label="休息中"))
        colors = tk.Menu(self.sub, tearoff=False)
        colors.add_radiobutton(label="薄荷绿", variable=self.color, value="mint")
        colors.add_radiobutton(label="浅蓝", variable=self.color, value="blue")
        self.sub.add_cascade(label="配色", menu=colors)
        self.root.focus_force()
        self.root.update()

    def tearDown(self):
        self.menu.dismiss()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def key(self, name):
        self.root.focus_get().event_generate(f"<KeyPress-{name}>")
        self.root.update()
        self.root.focus_get().event_generate(f"<KeyRelease-{name}>")
        self.root.update()

    def test_all_labels_exist_before_first_repaint_at_every_depth(self):
        shown = []

        def verify(window):
            panel = self.menu.panels[-1]
            self.assertIs(window, panel.window)
            self.assertEqual(window.attributes("-transparentcolor"), "")
            canvas = panel.canvas
            shown.append([canvas.itemcget(item, "text") for item in canvas.find_all()
                          if canvas.type(item) == "text"])
            repaint_overlay(window)

        with patch("lulu_pet.context_menu.repaint_overlay", side_effect=verify):
            self.menu.tk_popup(300, 250)
            self.key("Down")
            self.key("Right")
            panel = self.menu.panels[-1]
            self.assertTrue(panel.rows[0].checked)
            self.key("Down")
            self.assertEqual(panel.active, 3)
            self.key("Right")
            self.assertTrue(self.menu.panels[-1].rows[0].checked)
        self.assertEqual(shown, [["互动", "设置", "Ctrl+,"], ["安静模式", "休息中", "配色"], ["薄荷绿", "浅蓝"]])
        self.key("Down")
        self.key("Return")
        self.assertEqual(self.color.get(), "blue")
        self.assertFalse(self.menu.winfo_ismapped())
        self.assertIsNone(self.root.grab_current())

    def test_esc_closes_one_level_and_never_invokes_a_command(self):
        self.menu.tk_popup(300, 250)
        for key in ("Down", "Right", "Down", "Right"):
            self.key(key)
        for depth in (2, 1, 0):
            self.key("Escape")
            self.assertEqual(len(self.menu.panels), depth)
        self.action.assert_not_called()
        self.assertIsNone(self.root.grab_current())

    def test_pending_hover_is_cancelled_on_blur_and_on_dismiss(self):
        for blur in (False, True):
            self.menu.tk_popup(300, 250)
            panel = self.menu.panels[0]
            self.menu._motion(SimpleNamespace(x_root=panel.bounds.x+40,
                                               y_root=panel.bounds.y+panel.step//2))
            self.assertIsNotNone(self.menu.hover_job)
            if blur:
                self.root.focus_force()
            else:
                self.menu.dismiss()
            self.root.update()
            self.assertIsNone(self.menu.hover_job)
            self.assertIsNone(self.menu.blur_job)
            self.assertFalse(self.menu.panels)
            self.assertIsNone(self.root.grab_current())

    def test_negative_monitor_and_nested_menus_keep_opening_to_the_left(self):
        work = Rect(-1600, 0, 1600, 900)
        region = DesktopRegion((Display("left", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            self.menu.tk_popup(-15, 885)
            for key in ("Down", "Right", "Down", "Right"):
                self.key(key)
        a, b, c = (p.bounds for p in self.menu.panels)
        self.assertEqual(a.right, 0)
        self.assertEqual(a.bottom, work.bottom)
        self.assertEqual(b.right, a.x)
        self.assertEqual(c.right, b.x)

    def test_short_monitor_exposes_last_row_and_closes_before_command(self):
        for i in range(12):
            self.menu.add_command(label=str(i), command=self.action)
        work = Rect(0, 0, 600, 220)
        region = DesktopRegion((Display("small", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            self.menu.tk_popup(500, 150)
        panel = self.menu.panels[0]
        self.action.side_effect = lambda: self.assertFalse(self.menu.winfo_ismapped())
        self.key("End")
        self.assertGreater(panel.first, 0)
        self.assertEqual(panel.first+panel.capacity, len(panel.rows))
        self.key("space")
        self.action.assert_called_once_with()
