import sys
import unittest
from unittest.mock import Mock, patch

from lulu_pet import window_styles

if sys.platform == "win32":
    from tools.qa_native_desktop import completed_drag_capture


@unittest.skipUnless(sys.platform == "win32", "Win32 capture diagnostics")
class NativeDragEvidenceTests(unittest.TestCase):
    def test_native_capture_is_sampled_independently_of_the_tk_grab(self):
        label = Mock()
        label.winfo_id.return_value = 98
        label.grab_current.return_value = None
        with patch.object(window_styles, "_mouse_api") as native:
            native.return_value.GetCapture.return_value = 98
            self.assertEqual(window_styles.capture_flags(label), {"grabbed": False, "native_capture": True})
            native.return_value.GetCapture.return_value = 42
            self.assertEqual(window_styles.capture_flags(label), {"grabbed": False, "native_capture": False})
            label.grab_current.return_value = label
            self.assertEqual(window_styles.capture_flags(label), {"grabbed": True, "native_capture": False})

    def test_evidence_requires_capture_during_drag_and_release_in_the_same_press(self):
        down = dict(event="4", dragging=False, grabbed=False, native_capture=True)
        move = dict(event="6", dragging=True, grabbed=False, native_capture=True)
        up = dict(event="5", dragging=False, grabbed=False, native_capture=False, outcome="released")
        self.assertTrue(completed_drag_capture([down, move, up]))
        self.assertTrue(completed_drag_capture([down, move, dict(move, native_capture=False), up]))
        self.assertTrue(completed_drag_capture([down, dict(move, native_capture=False, grabbed=True), up]))
        self.assertFalse(completed_drag_capture([down, up]))
        self.assertFalse(completed_drag_capture([down, dict(move, native_capture=False), up]))
        self.assertFalse(completed_drag_capture([down, move, dict(up, native_capture=True)]))
        self.assertFalse(completed_drag_capture([down, move, dict(up, outcome="cancelled")]))
        self.assertFalse(completed_drag_capture([down, move, dict(up, outcome=None)]))
        self.assertFalse(completed_drag_capture([down, move, down, up]))
        self.assertFalse(completed_drag_capture([down, move, dict(up, dragging=True)]))
        self.assertFalse(completed_drag_capture([down, move, {"event": "5"}]))
        self.assertFalse(completed_drag_capture([move, up]))
