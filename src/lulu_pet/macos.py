"""AppKit and Aqua Tk support for the standalone macOS companion."""

import tkinter as tk

from AppKit import (
    NSApplication, NSApplicationActivationPolicyAccessory, NSImage, NSImageScaleNone, NSImageView, NSMakeSize,
    NSMenu, NSMenuItem, NSObject, NSScreen, NSStatusBar, NSVariableStatusItemLength,
    NSViewHeightSizable, NSViewWidthSizable,
)

from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.version import APP_TITLE


def displays() -> DesktopRegion | None:
    screens = NSScreen.screens()
    if not screens:
        return None
    top = screens[0].frame().origin.y + screens[0].frame().size.height

    def area(rect):
        return Rect(round(rect.origin.x), round(top - rect.origin.y - rect.size.height),
                    round(rect.size.width), round(rect.size.height))

    return DesktopRegion(tuple(
        Display(str(screen.deviceDescription()["NSScreenNumber"]), area(screen.visibleFrame()),
                area(screen.frame()), scale=1.0, primary=index == 0)
        for index, screen in enumerate(screens)
    ))


def overlay_style(window, *, passthrough=None):
    """Store the input style in Tk so it survives hiding and remapping the window."""
    name, current = window.tk.splitlist(window.tk.call("::tk::unsupported::MacWindowStyle", "style", window))
    # Tk's initial mapping otherwise replaces the default document class for override-redirect windows.
    if name == "document" and window.overrideredirect():
        name = "simple"
        attributes = {"doesNotCycle"}
        if window.tk.getboolean(window.attributes("-transparent")):
            attributes.add("noShadow")
    else:
        attributes = set(window.tk.splitlist(current))
    attributes.add("noActivates")
    if passthrough is True:
        attributes.add("ignoreClicks")
    elif passthrough is False:
        attributes.discard("ignoreClicks")
    window.tk.call("::tk::unsupported::MacWindowStyle", "style", window, name, tuple(sorted(attributes)))
    if not getattr(window, "_lulu_overlay_map", False):
        def raise_overlay():
            if window.winfo_exists() and window.overrideredirect():
                window.wm_attributes("-topmost", True)

        def keep_above(event):
            if event.widget is window:
                # Aqua can reset the floating level at the end of the first map.
                window.after_idle(raise_overlay)

        window.bind("<Map>", keep_above, add="+")
        window._lulu_overlay_map = True


class SpriteImageView(NSImageView):
    def hitTest_(self, _point):
        # Leave mouse ownership with the surrounding Aqua Tk window.
        return None


class SpriteLabel(tk.Frame):
    """A Tk input surface with an AppKit image that preserves per-pixel alpha."""

    def __init__(self, master, *, image=None, **options):
        self._photo = image
        self._view = None
        if image is not None:
            options.setdefault("width", image.width())
            options.setdefault("height", image.height())
        super().__init__(master, **options)
        self.bind("<Map>", self._attach_image, add="+")
        self.bind("<Destroy>", self._detach_image, add="+")

    def cget(self, key):
        if key == "image":
            return str(self._photo) if self._photo is not None else ""
        return super().cget(key)

    def configure(self, cnf=None, **options):
        if "image" not in options:
            return super().configure(cnf, **options)
        self._photo = options.pop("image")
        options.setdefault("width", self._photo.width())
        options.setdefault("height", self._photo.height())
        super().configure(cnf, **options)
        self._publish_image()

    def _attach_image(self, _event):
        if self._view is not None:
            return
        window = self.winfo_toplevel()
        original_title = window.title()
        token = f"Lulu sprite {id(self)}"
        window.title(token)
        try:
            windows = NSApplication.sharedApplication().windows()
            content = next(native.contentView() for native in windows if native.title() == token)
        finally:
            window.title(original_title)
        self._view = SpriteImageView.alloc().initWithFrame_(content.bounds())
        self._view.setImageScaling_(NSImageScaleNone)
        self._view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        content.addSubview_(self._view)
        self._publish_image()

    def _publish_image(self):
        if self._view is not None and self._photo is not None:
            png = self.tk.call(str(self._photo), "data", "-format", "png")
            self._view.setImage_(NSImage.alloc().initWithData_(png))

    def _detach_image(self, _event):
        if self._view is not None:
            self._view.removeFromSuperview()
            self._view = None


def configure_application(root, window):
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    reopen, quit_app = "::tk::mac::ReopenApplication", "::tk::mac::Quit"
    root.createcommand(reopen, window._restore_interaction)
    root.createcommand(quit_app, window.close)

    def release_commands(event):
        # Unlike bindings, createcommand callbacks live on the interpreter
        # after the last widget is gone. Both commands hold the pet.
        if event.widget is root:
            root.deletecommand(reopen)
            root.deletecommand(quit_app)

    root.bind("<Destroy>", release_commands, add="+")


def activate_application():
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)


class StatusMenuTarget(NSObject):
    def choose_(self, sender):
        self.commands.put(str(sender.representedObject()))


class StatusMenu:
    """Use AppKit on the existing Tk main thread and route commands through its queue."""

    backend = "cocoa"

    def __init__(self, image_path, commands, items):
        self.item = None
        self.target = StatusMenuTarget.alloc().init()
        self.target.commands = commands
        self.menu = NSMenu.alloc().init()
        for title, command in items:
            entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "choose:", "")
            entry.setTarget_(self.target)
            entry.setRepresentedObject_(command)
            self.menu.addItem_(entry)
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        if self.item is None:
            raise RuntimeError("Could not create Lulu's macOS status item")
        try:
            image = NSImage.alloc().initWithContentsOfFile_(str(image_path))
            button = self.item.button()
            if image is None:
                button.setTitle_("噜噜")
            else:
                image.setSize_(NSMakeSize(18, 18))
                button.setImage_(image)
            button.setToolTip_(APP_TITLE)
            self.item.setMenu_(self.menu)
        except Exception:
            self.close()
            raise

    @property
    def visible(self):
        return self.item is not None and self.item.isVisible()

    def close(self):
        if self.item is not None:
            self.menu.cancelTracking()
            NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
            self.item = None
