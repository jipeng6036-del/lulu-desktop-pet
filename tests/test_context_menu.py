"""Regression checks for first presentation and navigation of the Windows pet menu."""

import sys
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lulu_pet.context_menu import PetMenu
from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.window_styles import _menu_compositor, defer_menu_visibility, defer_window_visibility, repaint_overlay
from window_test_support import capture_callback_errors


@unittest.skipUnless(sys.platform == "win32", "Windows menu panels")
class ContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("160x180+500+300")
        self.errors = capture_callback_errors(self.root)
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

    def open_submenu(self):
        self.menu.tk_popup(250, 200)
        self.key("Down")
        self.key("Right")
        self.wait_for_paint()
        return tuple(self.menu.panels)

    def wait_for_paint(self):
        deadline = time.monotonic()+1
        while any(p.reveal is not None for p in self.menu.panels):
            self.assertLess(time.monotonic(), deadline, "a menu stayed hidden")
            self.root.update()
            self.root.after(1)

    def point(self, panel, index):
        top, end = panel.spans[index]
        return SimpleNamespace(x_root=panel.bounds.x+panel.bounds.width//2,
                               y_root=panel.bounds.y+(top+end)//2, num=1)

    def test_failed_first_panel_releases_fonts_and_allows_an_immediate_retry(self):
        def fail(*_):
            raise OSError("monitor changed")

        self.root.update_idletasks()
        children = set(self.root.winfo_children())
        fonts = set(self.root.tk.call("font", "names"))
        with (patch("lulu_pet.context_menu.own_overlay_window", fail),
              self.assertLogs("lulu_pet.context_menu", level="ERROR")):
            self.menu.tk_popup(250, 200)
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.menu.menu_font)
        self.assertIsNone(self.menu.small_font)
        self.assertEqual(set(self.root.winfo_children()), children)
        self.assertEqual(set(self.root.tk.call("font", "names")), fonts)
        parent, child = self.open_submenu()
        self.assertTrue(parent.window.winfo_viewable() and child.window.winfo_viewable())

    def test_diagonal_entry_reinstates_branch_and_cancels_pending_parent_switch(self):
        parent, child = self.open_submenu()
        self.menu._motion(self.point(parent, 1))
        self.assertIsNotNone(self.menu.hover_job)
        self.menu._motion(self.point(child, 0))
        self.assertIsNone(self.menu.hover_job)
        self.assertEqual(parent.active, 0)
        self.assertIs(self.menu.panels[-1], child)
        self.key("Return")
        self.assertFalse(self.var.get())
        self.action.assert_not_called()

    def test_enter_on_new_parent_selection_never_dispatches_to_old_child(self):
        parent, child = self.open_submenu()
        self.menu._motion(self.point(parent, 1))
        self.key("Return")
        self.action.assert_called_once_with()
        self.assertTrue(self.var.get())
        self.assertFalse(child.window.winfo_exists())
        self.assertIsNone(self.menu.hover_job)

    def test_clicking_open_branch_does_not_rebuild_child_or_lose_its_selection(self):
        parent, child = self.open_submenu()
        self.key("Down")
        self.assertEqual(child.active, 3)
        event = self.point(parent, 0)
        self.menu._press(event)
        self.menu._release(event)
        self.assertIs(self.menu.panels[-1], child)
        self.assertEqual(child.active, 3)

    def test_moving_outside_cancels_mouse_dwell_without_closing_menu(self):
        self.menu.tk_popup(250, 200)
        self.wait_for_paint()
        panel = self.menu.panels[0]
        self.menu._motion(self.point(panel, 0))
        self.assertIsNotNone(self.menu.hover_job)
        self.menu._motion(SimpleNamespace(x_root=5, y_root=5))
        self.assertIsNone(self.menu.hover_job)
        self.assertIsNone(panel.active)
        self.assertIs(self.menu.panels[0], panel)

    def test_pointer_drift_does_not_commit_the_wrong_branch(self):
        self.menu.tk_popup(250, 200)
        self.wait_for_paint()
        panel = self.menu.panels[0]
        press = self.point(panel, 0)
        self.menu._press(press)
        self.menu._motion(self.point(panel, 1))
        self.menu._release(press)
        self.assertIs(self.menu.panels[-1].model, self.sub)
        self.action.assert_not_called()

    def test_escape_cancels_held_click_on_an_open_branch(self):
        parent, child = self.open_submenu()
        press = self.point(parent, 0)
        self.menu._press(press)
        self.key("Escape")
        self.menu._release(press)
        self.assertEqual(self.menu.panels, [parent])
        self.assertIsNone(self.menu.pressed)

    def test_empty_submenu_is_not_an_interactive_phantom_row(self):
        self.sub.delete(0, "end")
        self.sub.configure(postcommand="")
        self.menu.tk_popup(250, 200)
        self.key("Down")
        self.key("Right")
        self.assertEqual(len(self.menu.panels), 1)

    def test_left_with_a_pending_sibling_closes_only_the_deepest_menu(self):
        parent, child = self.open_submenu()
        self.key("Down")
        self.key("Right")
        self.assertEqual(len(self.menu.panels), 3)
        self.menu._motion(self.point(child, 0))
        self.key("Left")
        self.assertEqual(self.menu.panels, [parent, child])
        self.assertIsNone(self.menu.hover_job)

    def test_closing_a_third_level_restores_the_open_branch_on_its_ancestor(self):
        parent, child = self.open_submenu()
        self.key("Down")
        self.key("Right")
        self.assertEqual(len(self.menu.panels), 3)
        self.menu._motion(self.point(parent, 1))
        self.assertEqual(parent.active, 1)
        self.key("Left")
        self.assertEqual(self.menu.panels, [parent, child])
        self.assertEqual((parent.opened, parent.active), (0, 0))

    def test_canvas_maps_before_an_opaque_menu_is_exposed_at_each_depth(self):
        import ctypes
        from ctypes import wintypes
        if sys.getwindowsversion()[:2] < (6, 2):
            self.skipTest("Window cloaking requires Windows 8")
        read = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
        read.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        read.restype = ctypes.c_long

        def state(panel):
            handle = int(panel.window.wm_frame(), 16)
            value = wintypes.DWORD()
            status = read(handle, 14, ctypes.byref(value), ctypes.sizeof(value))
            return status, value.value & 1  # DWMWA_CLOAKED, DWM_CLOAKED_APP

        seen = []

        def mapped(event):
            if self.menu.panels and event.widget is self.menu.panels[-1].canvas:
                panel = self.menu.panels[-1]
                seen.append((state(panel), event.widget.winfo_width(), panel.bounds.width))

        self.root.bind_class("Canvas", "<Map>", mapped, add="+")
        self.open_submenu()
        self.key("Down")
        self.key("Right")
        self.wait_for_paint()
        self.assertEqual(len(seen), 3)
        for initial, width, expected in seen:
            self.assertEqual(initial, (0, 1))
            self.assertEqual(width, expected)
        for panel in self.menu.panels:
            self.assertEqual(state(panel), (0, 0))
            self.assertEqual(panel.window.attributes("-transparentcolor"), "")
        self.assertIs(self.root.grab_current(), self.menu.panels[0].window)
        self.key("Escape")
        self.assertEqual(len(self.menu.panels), 2)

    def test_a_stalled_compositor_cannot_block_escape_or_hide_the_next_menu(self):
        if _menu_compositor() is None or sys.getwindowsversion()[:2] < (6, 2):
            self.skipTest("No DWM cloaking")
        cloak, flush, _ = _menu_compositor()
        release = threading.Event()
        calls = []
        draws = []

        def paint():
            draws.append(threading.get_ident())
            return flush()

        def stalled():
            calls.append(threading.current_thread())
            release.wait(2)
            return 0

        try:
            with patch("lulu_pet.window_styles._menu_compositor", new=lambda: (cloak, paint, stalled)), \
                    patch("lulu_pet.window_styles._menu_flush_thread", new=None):
                self.menu.tk_popup(250, 200)
                self.root.update()
                self.assertEqual(len(calls), 1)
                self.assertIsNot(calls[0], threading.current_thread())
                self.assertTrue(calls[0].is_alive())
                self.key("Escape")
                self.assertFalse(self.menu.panels)
                self.assertIsNone(self.root.grab_current())
                self.menu.tk_popup(250, 200, entry=1)
                self.root.update()
                self.wait_for_paint()
                self.assertTrue(calls[0].is_alive())
                self.assertEqual(len(calls), 1)
                self.assertEqual(draws, [threading.get_ident()]*2)
                self.key("Return")
                self.action.assert_called_once_with()
                self.assertIsNone(self.root.grab_current())
        finally:
            release.set()
            for thread in calls:
                if thread is not threading.current_thread():
                    thread.join(1)

    def test_error_queuing_the_canvas_redraw_dismisses_the_hidden_menu(self):
        original = tk.Canvas.configure

        def fail_on_map(canvas, *args, **kwargs):
            if canvas.winfo_ismapped() and "background" in kwargs:
                raise tk.TclError("canvas went away")
            return original(canvas, *args, **kwargs)

        with patch.object(tk.Canvas, "configure", new=fail_on_map), \
                self.assertLogs("lulu_pet.context_menu", level="ERROR"):
            self.menu.tk_popup(250, 200)
            self.root.update()
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.root.grab_current())
        self.action.assert_not_called()

    def test_press_before_first_paint_cannot_commit_a_command_after_reveal(self):
        ready = threading.Event()
        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: ready.is_set):
            self.menu.tk_popup(250, 200)
            self.root.update()
            panel = self.menu.panels[0]
            event = self.point(panel, 1)
            self.menu._press(event)
            ready.set()
            self.wait_for_paint()
            self.menu._release(event)
        self.action.assert_not_called()
        self.assertEqual(self.menu.panels, [panel])
        self.menu._press(event)
        self.menu._release(event)
        self.action.assert_called_once_with()

    def test_hidden_flyout_never_catches_a_click_on_its_future_first_row(self):
        self.menu.tk_popup(250, 200)
        self.wait_for_paint()
        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: lambda: False):
            self.key("Down")
            self.key("Right")
            child = self.menu.panels[-1]
            event = self.point(child, 0)
            self.menu._press(event)
            self.menu._release(event)
        self.assertTrue(self.var.get())
        self.key("Escape")
        self.assertEqual(len(self.menu.panels), 1)
        self.assertIsNone(child.reveal_job)

    def test_entering_a_pending_flyout_cancels_a_diagonal_parent_switch(self):
        self.menu.tk_popup(250, 200, entry=0)
        self.wait_for_paint()
        ready = threading.Event()
        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: ready.is_set):
            self.key("Right")
        parent, child = self.menu.panels
        self.menu._motion(self.point(parent, 1))
        self.assertIsNotNone(self.menu.hover_job)
        self.menu._motion(self.point(child, 0))
        self.assertIsNone(self.menu.hover_job)
        self.assertEqual(parent.active, 0)
        ready.set()
        self.wait_for_paint()
        self.assertEqual(self.menu.panels, [parent, child])
        self.assertEqual(child.active, 0)

    def test_a_new_flyout_retires_a_hover_on_the_row_it_just_covered(self):
        work = Rect(0, 0, 360, 420)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        ready = threading.Event()
        with patch("lulu_pet.context_menu.enumerate_displays", new=lambda: region):
            self.menu.tk_popup(250, 200, entry=0)
            self.wait_for_paint()
            with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: ready.is_set):
                self.key("Right")
            parent, child = self.menu.panels
            event = self.point(parent, 1)
            self.menu._motion(event)
            self.assertIs(self.menu.hover_panel, parent)
            self.assertEqual(parent.active, 1)
            pending = self.menu.hover_job
            ready.set()
            self.wait_for_paint()
            self.assertIs(self.menu._hit(event)[0], child)
            self.assertNotIn(pending, self.root.tk.call("after", "info"))
            self.assertIsNone(self.menu.hover_panel)
            self.assertEqual(parent.active, 0)
            self.key("Return")
            self.assertFalse(self.var.get())
            self.action.assert_not_called()

    def test_opening_beside_the_pointer_preserves_a_real_parent_selection(self):
        ready = threading.Event()
        self.menu.tk_popup(250, 200, entry=0)
        self.wait_for_paint()
        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: ready.is_set):
            self.key("Right")
        parent, child = self.menu.panels
        event = self.point(parent, 1)
        self.menu._motion(event)
        ready.set()
        self.wait_for_paint()
        self.assertIs(self.menu._hit(event)[0], parent)
        self.assertIs(self.menu.hover_panel, parent)
        self.key("Return")
        self.action.assert_called_once_with()
        self.assertTrue(self.var.get())

    def test_only_the_visible_parent_can_be_clicked_under_a_pending_flyout(self):
        work = Rect(0, 0, 360, 420)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", new=lambda: region):
            self.menu.tk_popup(250, 200, entry=0)
            self.wait_for_paint()
            with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: lambda: False):
                self.key("Right")
            parent, child = self.menu.panels
            event = self.point(parent, 1)
            self.assertTrue(child.bounds.contains(SimpleNamespace(x=event.x_root, y=event.y_root)))
            self.menu._motion(event)
            self.assertEqual(parent.active, 1)
            self.menu._press(event)
            self.menu._release(event)
            self.action.assert_called_once_with()
            self.assertFalse(self.menu.panels)

    def test_a_new_page_needs_its_own_flush_before_reveal(self):
        window = SimpleNamespace(winfo_id=lambda: 1)
        calls = []
        revision = 3
        first = SimpleNamespace(is_alive=lambda: True)
        done = SimpleNamespace(is_alive=lambda: False)
        api = (lambda hwnd, *_: calls.append(("cloak", hwnd)) or 0,
               lambda: calls.append(("draw", revision)), lambda: 0)
        with (patch("lulu_pet.window_styles._menu_compositor", new=lambda: api),
              patch("lulu_pet.window_styles._native", return_value=(None, 41, None, None)),
              patch("lulu_pet.window_styles.monotonic", return_value=100.) as clock,
              patch("lulu_pet.window_styles._start_menu_flush", side_effect=[first, done]) as start):
            reveal = defer_window_visibility(window, revision=lambda: revision)
            self.assertFalse(reveal())
            self.assertFalse(reveal())
            revision += 1
            clock.return_value = 100.1  # the old page's wait has already expired
            self.assertTrue(reveal())
            self.assertEqual(start.call_count, 2)
            self.assertEqual(calls, [("cloak", 41), ("draw", 3), ("draw", 4), ("cloak", 41)])

    def test_only_the_same_settings_client_can_survive_a_native_wrapper_replacement(self):
        for prepare, current_client in ((defer_menu_visibility, 1), (defer_window_visibility, 2),
                                        (defer_window_visibility, 1)):
            with self.subTest(prepare=prepare.__name__, client=current_client):
                calls = []
                window = SimpleNamespace(client=1, wrapper=41)
                window.winfo_id = lambda: window.client
                api = (lambda hwnd, *_: calls.append(hwnd) or 0, lambda: True, lambda: 0)
                done = SimpleNamespace(is_alive=lambda: False)
                with patch("lulu_pet.window_styles._menu_compositor", new=lambda: api), \
                        patch("lulu_pet.window_styles._start_menu_flush", new=lambda _: done), \
                        patch("lulu_pet.window_styles._native", new=lambda widget, **_: (None, widget.wrapper, None, None)):
                    reveal = prepare(window)
                    window.wrapper = 42
                    window.client = current_client
                    if prepare is defer_window_visibility and current_client == 1:
                        self.assertTrue(reveal())
                    else:
                        with self.assertRaises(OSError):
                            reveal()
                    # Neither a retired handle nor the new wrapper may be
                    # modified after Tk swaps out the original wrapper.
                    self.assertEqual(calls, [41])

    def test_a_child_submits_its_own_frame_when_the_previous_flush_finishes(self):
        window = tk.Toplevel(self.root)
        window.withdraw()
        calls = []

        def start(_):
            calls.append(1)
            if len(calls) > 1:
                return SimpleNamespace(is_alive=lambda: False)

        api = (lambda *_: 0, lambda: True, lambda: 0)
        with patch("lulu_pet.window_styles._menu_compositor", new=lambda: api), \
                patch("lulu_pet.window_styles._start_menu_flush", new=start), \
                patch("lulu_pet.window_styles.monotonic", new=lambda: 1.0):
            reveal = defer_menu_visibility(window)
            self.assertFalse(reveal())
            self.assertTrue(reveal())
        self.assertEqual(len(calls), 2)

    def test_cutting_off_a_focused_flyout_preserves_escape_and_arrow_navigation(self):
        parent, child = self.open_submenu()
        child.canvas.focus_force()
        # The local grab may restore focus to the parent on the next turn.
        # Cut the branch while the child still has it.
        self.assertIs(self.root.focus_get(), child.canvas)
        self.menu._motion(self.point(parent, 1))
        self.menu._expand(parent, False)
        self.assertIs(self.root.focus_get(), parent.window)
        self.root.update()
        self.assertEqual(self.menu.panels, [parent])
        self.assertIs(self.root.focus_get(), parent.window)
        self.key("Down")
        self.assertEqual(parent.active, 0)
        self.key("Escape")
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.root.grab_current())

    def test_a_pending_reveal_cannot_flash_after_focus_has_left(self):
        calls = []
        ready = threading.Event()

        def reveal():
            if ready.is_set():
                calls.append("visible")
                return True
            return False

        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: reveal):
            self.menu.tk_popup(250, 200)
            self.root.update()
        panel = self.menu.panels[0]
        self.root.focus_force()
        self.menu._focus_out(None)
        self.assertIsNotNone(self.menu.blur_job)
        ready.set()
        # A due timer precedes the idle focus check in Tcl's event loop.
        panel.window.after_cancel(panel.reveal_job)
        panel.reveal_job = panel.window.after(0, panel._present)
        self.root.update()
        self.assertEqual(calls, [])
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.root.grab_current())

    def test_unexpected_panel_destruction_retires_the_cascade_and_its_timers(self):
        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: lambda: False):
            self.menu.tk_popup(250, 200, entry=0)
            self.key("Right")
            parent, child = self.menu.panels
            jobs = parent.reveal_job, child.reveal_job
            parent.window.destroy()
            self.root.update()
        self.assertFalse(self.menu.panels)
        self.assertFalse(child.window.winfo_exists())
        self.assertIsNone(self.root.grab_current())
        self.assertIsNone(self.menu.menu_font)
        for job in jobs:
            self.assertNotIn(job, self.root.tk.call("after", "info"))
        self.menu.tk_popup(250, 200, entry=1)
        self.wait_for_paint()
        self.key("Return")
        self.action.assert_called_once_with()

    def test_closing_on_first_canvas_map_does_not_leave_a_grab_or_callback(self):
        pending = []

        def close_on_map(event):
            if self.menu.panels and event.widget is self.menu.panels[-1].canvas:
                pending.append(getattr(self.menu.panels[-1], "reveal_job", None))
                self.menu.dismiss()

        self.root.bind_class("Canvas", "<Map>", close_on_map, add="+")
        self.menu.tk_popup(250, 200)
        self.root.update()
        self.assertEqual(len(pending), 1)
        if pending[0] is not None:
            self.assertNotIn(pending[0], self.root.tk.call("after", "info"))
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.root.grab_current())

    def test_missing_compositor_keeps_the_plain_canvas_and_keyboard_usable(self):
        with patch("lulu_pet.window_styles._menu_compositor", new=lambda: None):
            parent, child = self.open_submenu()
            self.assertIs(self.root.grab_current(), parent.window)
            self.assertTrue(child.canvas.winfo_viewable())
            self.assertIsNone(child.reveal_job)
            self.assertEqual(child.window.attributes("-transparentcolor"), "")
            self.key("Return")
            self.assertFalse(self.var.get())
            self.assertFalse(self.menu.panels)
            self.assertIsNone(self.root.grab_current())

    def test_failed_reveal_releases_the_grab_and_does_not_poison_the_next_menu(self):
        def fail():
            raise OSError("display was disconnected")

        with patch("lulu_pet.context_menu.defer_menu_visibility", new=lambda _: fail), \
                self.assertLogs("lulu_pet.context_menu", level="ERROR"):
            self.menu.tk_popup(250, 200, entry=1)
            self.root.update()
        self.assertFalse(self.menu.panels)
        self.assertIsNone(self.root.grab_current())
        self.action.assert_not_called()
        self.root.focus_force()
        self.root.update()
        self.menu.tk_popup(250, 200, entry=1)
        self.root.update()
        self.key("Return")
        self.action.assert_called_once()

    def test_keyboard_opening_has_a_visible_choice_before_each_first_paint(self):
        shown = []
        def paint(window):
            shown.append(self.menu.panels[-1].active)
            repaint_overlay(window)
        with patch("lulu_pet.context_menu.repaint_overlay", new=paint):
            self.menu.tk_popup(250, 200, entry=0)
            self.key("Right")
        self.assertEqual(shown, [0, 0])

    def test_ctrl_enter_does_not_run_a_menu_command(self):
        self.menu.tk_popup(250, 200)
        self.key("End")
        self.root.focus_get().event_generate("<KeyPress-Return>", state=4)
        self.root.update()
        self.action.assert_not_called()
        self.assertTrue(self.menu.winfo_ismapped())
        self.root.focus_get().event_generate("<KeyRelease-Return>", state=4)
        self.key("Return")
        self.action.assert_called_once_with()

    def test_releasing_a_modifier_does_not_turn_a_held_shortcut_into_a_confirmation(self):
        for state, name in ((4, "Return"), (0x20000, "space"), (0x40004, "Return")):
            with self.subTest(state=state, name=name):
                self.action.reset_mock()
                self.menu.tk_popup(250, 200, entry=1)
                self.root.update()
                self.root.focus_get().event_generate(f"<KeyPress-{name}>", state=state)
                self.root.update()
                extended = state & 0x40000
                self.root.focus_get().event_generate(f"<KeyPress-{name}>", state=extended)
                self.root.update()
                self.action.assert_not_called()
                self.root.focus_get().event_generate(f"<KeyRelease-{name}>", state=extended)
                self.key(name)
                self.action.assert_called_once_with()

    def test_the_main_and_keypad_enter_have_independent_release_state(self):
        self.menu.tk_popup(250, 200, entry=0)
        self.root.update()
        self.root.focus_get().event_generate("<KeyPress-Return>")
        self.root.update()
        self.key("Down")
        self.root.focus_get().event_generate("<KeyPress-Return>", state=0x40008)
        self.root.update()
        self.assertEqual(len(self.menu.panels), 3)
        self.root.focus_get().event_generate("<KeyRelease-Return>", state=0x40008)
        self.root.update()
        self.root.focus_get().event_generate("<KeyPress-Return>")
        self.root.update()
        self.assertEqual(len(self.menu.panels), 3)
        self.root.focus_get().event_generate("<KeyRelease-Return>")
        self.key("Return")
        self.assertFalse(self.menu.panels)

    def test_held_confirmation_opens_one_submenu_without_answering_its_first_item(self):
        # Win32 Tk reports the keypad Enter as extended Return (Mod bit
        # 0x40000). Generating KP_Enter directly gives an unknown keycode.
        for name, state in (("Return", 0), ("Return", 0x40008), ("space", 0)):
            with self.subTest(name=name, state=state):
                self.var.set(True)
                self.menu.tk_popup(250, 200, entry=0)
                self.root.update()
                for _ in range(3):
                    self.root.focus_get().event_generate(f"<KeyPress-{name}>", state=state)
                    self.root.update()
                self.assertTrue(self.var.get())
                self.assertEqual(len(self.menu.panels), 2)
                self.assertEqual(self.menu.panels[-1].active, 0)
                self.root.focus_get().event_generate(f"<KeyRelease-{name}>", state=state)
                self.root.update()
                self.root.focus_get().event_generate(f"<KeyPress-{name}>", state=state)
                self.root.update()
                self.root.focus_get().event_generate(f"<KeyRelease-{name}>", state=state)
                self.root.update()
                self.assertFalse(self.var.get())
                self.assertFalse(self.menu.panels)

    def test_held_confirmation_does_not_follow_arrow_navigation_or_survive_menu_dismissal(self):
        self.menu.tk_popup(250, 200, entry=0)
        self.root.update()
        self.root.focus_get().event_generate("<KeyPress-Return>")
        self.root.update()
        for _ in range(3):
            self.root.focus_get().event_generate("<KeyPress-Down>")
            self.root.update()
        self.assertEqual(self.menu.panels[-1].active, 3)
        self.root.focus_get().event_generate("<KeyPress-Return>")
        self.root.update()
        self.assertEqual(len(self.menu.panels), 2)
        self.menu.dismiss()
        self.menu.tk_popup(250, 200, entry=1)
        self.root.update()
        self.key("Return")
        self.action.assert_called_once_with()

    def test_num_lock_does_not_disable_arrow_or_enter_navigation(self):
        self.menu.tk_popup(250, 200)
        for key in ("Down", "Right", "Return"):
            self.root.focus_get().event_generate(f"<KeyPress-{key}>", state=0x8)
            self.root.update()
        self.assertFalse(self.var.get())
        self.assertFalse(self.menu.winfo_ismapped())

    def test_shift_key_keeps_pending_hover_and_submenu(self):
        parent, child = self.open_submenu()
        self.menu._motion(self.point(parent, 1))
        job = self.menu.hover_job
        self.key("Shift_L")
        self.assertEqual(self.menu.panels, [parent, child])
        self.assertEqual(self.menu.hover_job, job)

    def test_disabled_row_and_group_gap_do_not_retarget_an_open_submenu(self):
        parent, child = self.open_submenu()
        self.key("Down")
        self.key("Right")
        leaf = self.menu.panels[-1]
        for row in (1, 2):
            self.menu._motion(self.point(child, row))
            self.assertIsNone(self.menu.hover_job)
            self.assertIs(self.menu.panels[-1], leaf)
        self.key("Return")
        self.assertTrue(self.menu.winfo_ismapped())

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

        with patch("lulu_pet.context_menu.repaint_overlay", new=verify):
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
            self.wait_for_paint()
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

    def test_focus_can_travel_between_menu_levels_but_leaving_cancels_a_press(self):
        parent, child = self.open_submenu()
        for target in (child.canvas, parent.window):
            target.focus_force()
            self.root.update()
            self.assertEqual(self.menu.panels, [parent, child])
            self.assertIs(self.root.grab_current(), parent.window)
        point = self.point(child, 0)
        self.menu._press(point)
        self.assertIsNotNone(self.menu.pressed)
        self.root.focus_force()
        self.root.update()
        self.menu._release(point)
        self.assertTrue(self.var.get())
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
        self.addCleanup(setattr, self.action, "side_effect", None)
        self.key("End")
        self.assertGreater(panel.first, 0)
        self.assertEqual(panel.first+panel.capacity, len(panel.rows))
        self.key("space")
        self.action.assert_called_once_with()

    def test_narrow_flyout_has_mouse_back_without_activating_an_item(self):
        work = Rect(0, 0, 360, 420)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            parent, child = self.open_submenu()
            texts = [child.canvas.itemcget(i, "text") for i in child.canvas.find_all()
                     if child.canvas.type(i) == "text"]
            self.assertIn("返回", texts)
            back = SimpleNamespace(x_root=child.bounds.x+40, y_root=child.bounds.y+24, num=1)
            self.menu._press(back)
            self.menu._release(back)
        self.assertEqual(self.menu.panels, [parent])
        self.assertEqual(parent.active, 0)
        self.assertTrue(self.var.get())

    def test_keyboard_back_on_an_overlapping_flyout_ignores_reveal_motion(self):
        work = Rect(0, 0, 360, 640)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        for key in ("Left", "Escape"):
            with self.subTest(key=key), patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
                self.menu.dismiss()
                self.root.update()
                parent, child = self.open_submenu()
                self.assertGreater(child.header, 0)
                point = self.point(parent, 0)
                with patch.object(self.root, "winfo_pointerxy", return_value=(point.x_root, point.y_root)):
                    self.key(key)
                self.assertEqual(self.menu.panels, [parent])
                point.x_root += 1
                self.menu._motion(point)
                self.assertIsNone(self.menu.hover_job)
                point.x_root += 16
                self.menu._motion(point)
                self.assertIsNotNone(self.menu.hover_job)
                self.menu.dismiss()

    def test_scrolling_skips_separators_and_exposes_a_new_command(self):
        self.sub.add_separator()
        for i in range(14):
            self.sub.add_command(label=str(i) + ("很长的需要另起一行显示的菜单选项" if i % 3 == 0 else ""))
        work = Rect(0, 0, 450, 535)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            _, panel = self.open_submenu()
        for delta in (1, -1):
            for _ in range(len(panel.rows)):
                before = {i for i in panel.spans if panel.rows[i].kind != "separator"}
                if (delta > 0 and max(before) == len(panel.rows)-1) or (delta < 0 and panel.first == 0):
                    break
                panel.scroll(delta)
                self.assertNotEqual(panel.rows[panel.first].kind, "separator")
                after = {i for i in panel.spans if panel.rows[i].kind != "separator"}
                self.assertTrue(after-before)
        self.assertEqual(panel.first, 0)
        self.key("End")
        self.assertNotEqual(panel.rows[panel.first].kind, "separator")
        self.assertIn(len(panel.rows)-1, panel.spans)

    def test_back_button_does_not_bounce_open_when_cursor_moves_one_pixel(self):
        work = Rect(0, 0, 360, 640)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            parent, child = self.open_submenu()
            x = max(child.bounds.x, parent.bounds.x)+40
            back = SimpleNamespace(x_root=x, y_root=child.bounds.y+32, num=1)
            self.menu._press(back)
            self.menu._release(back)
            self.assertEqual(self.menu._hit(back), (parent, 0))
            back.x_root += 1
            self.menu._motion(back)
            self.root.after(230, self.root.quit)
            self.root.mainloop()
            self.assertEqual(self.menu.panels, [parent])
            self.menu._press(back)
            self.menu._release(back)
            self.assertEqual(len(self.menu.panels), 2)

    def test_long_label_wraps_within_screen_and_click_on_second_line_selects_it(self):
        label = "逗噜噜追一下（当前互动还在进行）"
        self.menu.add_command(label=label, command=self.action)
        work = Rect(0, 0, 350, 475)
        region = DesktopRegion((Display("portrait", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            self.menu.tk_popup(180, 150)
        self.wait_for_paint()
        panel = self.menu.panels[0]
        canvas = panel.canvas
        item = next(i for i in canvas.find_all() if canvas.type(i) == "text"
                    and canvas.itemcget(i, "text").replace("\n", "") == label)
        x, y, right, bottom = canvas.bbox(item)
        self.assertLess(right, panel.bounds.width)
        self.assertGreater(bottom-y, panel.step)
        event = SimpleNamespace(x_root=panel.bounds.x+x+10, y_root=panel.bounds.y+bottom-4, num=1)
        self.menu._press(event)
        self.menu._release(event)
        self.action.assert_called_once_with()

    def test_bottom_scroll_control_pages_without_accidentally_invoking_a_row(self):
        for i in range(15):
            self.menu.add_command(label=str(i), command=self.action)
        work = Rect(0, 0, 460, 300)
        region = DesktopRegion((Display("small", work, work, 2, True),))
        with patch("lulu_pet.context_menu.enumerate_displays", return_value=region):
            self.menu.tk_popup(450, 140)
        self.wait_for_paint()
        panel = self.menu.panels[0]
        for _ in range(len(panel.rows)):
            event = SimpleNamespace(x_root=panel.bounds.x+panel.bounds.width//2,
                                    y_root=panel.bounds.bottom-12, num=1)
            self.menu._press(event)
            self.menu._release(event)
            if panel.first+panel.capacity == len(panel.rows):
                break
        self.assertEqual(panel.first+panel.capacity, len(panel.rows))
        self.action.assert_not_called()
