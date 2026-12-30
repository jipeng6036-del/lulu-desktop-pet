import sys
from weakref import proxy

from lulu_pet.window_styles import NOACTIVATE, TRANSPARENT, extended_style


def display_provider(case):
    """Observe hot-plug changes without retaining the test that owns the pet."""
    owner = proxy(case)
    return lambda: owner.region


def capture_callback_errors(root):
    """Keep callback evidence without making the interpreter own its test."""
    errors = []
    root.report_callback_exception = lambda *args: errors.append(args)
    return errors


def fail_call(kind, message):
    """Raise a fresh error instead of retaining a Tk traceback on a mock."""
    def fail(*args, **kwargs):
        raise kind(message)
    return fail


def overlay_input_style(window):
    """Read the platform's native activation and click-through flags."""
    if sys.platform != "darwin":
        return extended_style(window)

    style = window.tk.call("::tk::unsupported::MacWindowStyle", "style", window)
    _, attributes = window.tk.splitlist(style)
    attributes = window.tk.splitlist(attributes)
    flags = 0
    if "ignoreClicks" in attributes:
        flags |= TRANSPARENT
    if "noActivates" in attributes:
        flags |= NOACTIVATE
    return flags
