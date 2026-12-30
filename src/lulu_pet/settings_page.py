"""Keep the settings tabs and action bar reachable on small work areas."""

from functools import partial
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from lulu_pet.reminder_surface import INK, PAPER, SUBTLE
from lulu_pet.window_styles import MACOS, UI_FONT


FormFrame = partial(ttk.Frame, style="LuluSettings.TFrame")
FormLabel = partial(ttk.Label, style="LuluSettings.TLabel")
FormCheck = partial(ttk.Checkbutton, style="LuluSettings.TCheckbutton")
FormButton = partial(ttk.Button, style="LuluSettings.TButton")


def form_fonts(root):
    """Set up the theme before creating controls and share its fonts per interpreter."""
    theme = ttk.Style(root).theme_use()
    if getattr(root, "_lulu_form_theme", None) != theme:
        body = tkfont.Font(root, family=UI_FONT, size=11)
        emphasis = tkfont.Font(root, family=UI_FONT, size=11, weight="bold")
        settings_styles(root, body, emphasis)
        root._lulu_form_fonts = body, emphasis
        root._lulu_form_theme = theme
        # ttk queues ThemeChanged on the interpreter, not on the form.
        # Resolve it once here even if the first form never reaches Map.
        root.update_idletasks()
    return root._lulu_form_fonts


def settings_styles(window, body, emphasis):
    """Scope the settings palette to these controls, keeping native focus elements."""
    style = ttk.Style(window)
    accent = "#185d56"
    style.configure("LuluSettings.TFrame", background=PAPER)
    style.configure("LuluSettings.TLabel", background=PAPER, foreground=INK, font=body)
    style.configure("Record.LuluSettings.TFrame", background="#ebf3f0")
    style.configure("Record.LuluSettings.TLabel", background="#ebf3f0")
    style.configure("LuluSettings.TCheckbutton", background=PAPER, foreground=INK, font=body)
    style.map("LuluSettings.TCheckbutton", foreground=[("disabled", SUBTLE), ("active", accent)])
    style.configure("LuluSettings.TButton", font=body, padding=(7, 4))
    style.configure("Compact.LuluSettings.TButton", padding=(2, 4))
    style.configure("Compact.LuluSettings.TCheckbutton", padding=0)
    style.configure("Edit.LuluSettings.TButton", foreground=accent, padding=(4, 2), anchor="w")
    for name, font, padding in (("LuluSettings", emphasis, (14, 7)), ("LuluReminder", body, (10, 5))):
        tab = name + ".TNotebook.Tab"
        style.configure(tab, font=font, padding=padding)
        style.map(tab, foreground=[("selected", accent), ("active", INK), ("!selected", SUBTLE)])
    style.configure("Narrow.LuluSettings.TNotebook.Tab", padding=(5, 6))
    style.configure("Narrow.LuluReminder.TNotebook.Tab", padding=(4, 5))
    style.configure("Short.LuluSettings.TNotebook.Tab", padding=(5, 3))
    style.configure("Short.LuluReminder.TNotebook.Tab", padding=(4, 2))
    if window.tk.call("tk", "windowingsystem") != "win32" or "clam" not in style.theme_names():
        return
    # The Windows theme paints over a button's background. Reuse just the
    # colourable border from Tk's clam theme without switching app themes.
    border = "Lulu.Button.border"
    if border not in style.element_names():
        style.element_create(border, "from", "clam", "Button.border")
    layout = style.layout("TButton")
    for name, fill, text, hover, pressed, edge in (
        ("LuluSettings.TButton", "#ffffff", INK, "#e9f5f0", "#d1ebe3", "#cbd5d2"),
        ("Apply.LuluSettings.TButton", accent, "#ffffff", "#217168", "#11453f", "#154e49"),
        ("Selected.LuluSettings.TButton", "#d9eee6", accent, "#cfe9de", "#bcded2", "#64a190"),
        ("Edit.LuluSettings.TButton", PAPER, accent, "#e9f5f0", "#d1ebe3", PAPER),
    ):
        style.layout(name, [(border, {**layout[0][1], "border": 1})])
        style.configure(name, background=fill, foreground=text, bordercolor=edge, lightcolor=fill,
                        darkcolor=fill, relief="raised", borderwidth=1, anchor="w" if name.startswith("Edit.") else "center")
        style.map(name, background=[("disabled", "#f0f2f1"), ("pressed", pressed), ("active", hover)],
                  foreground=[("disabled", "#66726f")],
                  bordercolor=[("focus", "#ae580c"), ("active", "#4d897f")])


class FormKeys:
    """Share one press across controls even when an action moves focus."""

    def __init__(self, window, apply=None):
        self.window = window
        self.apply = apply
        self.held = set()
        self._bind_apply(window)
        for key in ("Return", "space"):
            window.bind(f"<KeyRelease-{key}>", self._release, add="+")
        window.bind("<FocusOut>", self._focus_out, add="+")

    def _bind_apply(self, widget):
        if self.apply is not None:
            widget.bind("<Control-Return>", self._press)
            if MACOS:
                widget.bind("<Command-Return>", self._press)

    def bind_button(self, widget):
        widget.bind("<Return>", self._press_button)
        widget.bind("<KeyPress-space>", self._press_button)
        # A widget's Return binding runs before its toplevel shortcut.
        self._bind_apply(widget)

    def bind_actions(self, parent):
        """Keep a key held across Tab from activating a second control."""
        for widget in parent.winfo_children():
            if isinstance(widget, ttk.Button):
                if not widget.bind("<KeyPress-space>"):
                    self.bind_button(widget)
            elif isinstance(widget, (ttk.Checkbutton, tk.Radiobutton)):
                # Only Space selects these. Keep native arrow navigation.
                widget.bind("<KeyPress-space>", self._press_button, add="+")
            elif isinstance(widget, ttk.Entry) and not widget.bind("<KeyPress-space>"):
                self.guard_field(widget)
            self.bind_actions(widget)

    def guard_field(self, widget):
        # An edit link moves focus immediately. Its repeated spaces must
        # not replace the field's selection or toggle the new checkbox.
        widget.bind("<KeyPress-space>", self._held_space, add="+")

    def _held_space(self, event):
        if event.keysym in self.held:
            return "break"

    def _press_button(self, event):
        return self._press(event, event.widget.invoke)

    def _press(self, event, command=None):
        if event.keysym not in self.held:
            self.held.add(event.keysym)
            (command or self.apply)()
        return "break"

    def _release(self, event):
        self.held.discard(event.keysym)

    def _focus_out(self, event):
        if event.widget is self.window and self.held:
            focus = self.window.tk.call("focus")
            if not focus or str(self.window.tk.call("winfo", "toplevel", focus)) != str(self.window):
                self.held.clear()


class InputRow(ttk.Frame):
    """Keep a field and its wrapping hint together when the field has focus."""

    def __init__(self, parent, *, padding=None):
        super().__init__(parent, style="LuluSettings.TFrame", padding=padding)
        self.bind("<Configure>", self._changed)

    def focus_bounds(self, widget):
        return self.winfo_rooty(), self.winfo_height()

    def _changed(self, _event):
        focus = str(self.tk.call("focus"))
        if focus.startswith(str(self) + "."):
            self.tk.call("event", "generate", focus, "<<RevealInput>>")


class Disclosure(InputRow):
    """Read-only content that expands without changing a settings draft."""

    def __init__(self, page, keys, caption, close_caption):
        super().__init__(page.body)
        self.canvas = page.canvas
        self.captions = caption, close_caption
        self.expanded = False
        self.columnconfigure(0, weight=1)
        self.title = FormLabel(self, justify="left")
        self.title.grid(row=0, column=0, sticky="w")
        self.button = FormButton(self, text=caption, width=0, command=self.toggle)
        self.button.grid(row=0, column=1, sticky="e")
        keys.bind_button(self.button)
        self.button.bind("<Next>", self._page)
        self.button.bind("<Prior>", self._page)
        self.details = FormFrame(self)
        self.details.columnconfigure(0, weight=1)
        self.details.grid(row=2, columnspan=2, sticky="ew", pady=(6, 0))
        self.details.grid_remove()

    def destroy(self):
        super().destroy()
        self.title = self.button = self.details = self.canvas = None

    def _page(self, event):
        if self.expanded and not event.state & 4:
            if event.keysym == "Next":
                self.canvas.yview_scroll(1, "pages")
            else:
                self.button.event_generate("<<RevealInput>>")
            return "break"

    def toggle(self):
        self.expanded = not self.expanded
        self.button.focus_set()
        self.button.configure(text=self.captions[self.expanded])
        if self.expanded:
            self.details.grid()
        else:
            # A keyboard user can be reading the last row. Scroll back
            # while the button is still mapped by the taller canvas item.
            self.button.event_generate("<<RevealInput>>")
            self.details.grid_remove()

    def focus_bounds(self, widget):
        # Keep the toggle and the start of the list together even when
        # the full text cannot fit inside the scrolling page.
        return self.winfo_rooty(), min(self.winfo_height(), self.canvas.winfo_height()-8)


class InputGrid(InputRow):
    """Reveal the focused control's row, including taller adjacent labels."""

    def focus_bounds(self, widget):
        cell = widget.grid_info()
        _, y, _, height = self.grid_bbox(cell["column"], cell["row"])
        return self.winfo_rooty() + y, height


class SettingsPage(ttk.Frame):
    """A notebook page with local scrolling and keyboard focus tracking."""

    def __init__(self, parent, padding, *, reserve_scrollbar=False):
        super().__init__(parent, style="LuluSettings.TFrame")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, width=1, height=1, highlightthickness=0, borderwidth=0,
                                takefocus=False, background=PAPER)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical = ttk.Scrollbar(self, command=self.canvas.yview, takefocus=False)
        self.reserve_scrollbar = reserve_scrollbar
        if reserve_scrollbar:
            # Draft hints can add height while the pointer is still over
            # a spin arrow. Keep that arrow in the same screen position.
            self.columnconfigure(1, minsize=self.vertical.winfo_reqwidth())
        self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview, takefocus=False)
        self.canvas.configure(yscrollcommand=self.vertical.set, xscrollcommand=self.horizontal.set)
        self.body = FormFrame(self.canvas, padding=padding)
        self.item = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.bind("<Configure>", self._layout)
        self.body.bind("<Configure>", self._layout)
        self.bind("<Map>", self._layout)
        self.canvas.bind("<Configure>", self._reveal_after_resize)

    def destroy(self):
        super().destroy()
        # Tk removes its children but each Python widget keeps its master.
        self.body = self.canvas = self.vertical = self.horizontal = None

    def reserve_vertical_space(self, reserve):
        if self.reserve_scrollbar == reserve:
            return
        self.reserve_scrollbar = reserve
        self.columnconfigure(1, minsize=self.vertical.winfo_reqwidth() if reserve else 0)
        self._layout()

    def _reveal_after_resize(self, _event):
        # A previously hidden tab can receive focus at its old size before
        # Windows delivers the smaller viewport's Configure event.
        focus = str(self.tk.call("focus"))
        if focus.startswith(str(self.body) + "."):
            self.tk.call("event", "generate", focus, "<<RevealInput>>")

    def _layout(self, _event=None):
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 2:
            return
        natural_w, natural_h = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        bar_w = self.vertical.winfo_reqwidth()
        bar_h = self.horizontal.winfo_reqheight()
        scroll_y = natural_h > height
        scroll_x = natural_w > width - (bar_w if scroll_y or self.reserve_scrollbar else 0)
        if scroll_x and natural_h > height - bar_h:
            scroll_y = True
        if scroll_y:
            self.vertical.grid(row=0, column=1, sticky="ns")
        else:
            self.vertical.grid_remove()
        if scroll_y or self.reserve_scrollbar:
            width -= bar_w
        if scroll_x:
            self.horizontal.grid(row=1, column=0, sticky="ew")
        else:
            self.horizontal.grid_remove()
        width = max(width, natural_w)
        self.canvas.itemconfigure(self.item, width=width)
        self.canvas.configure(scrollregion=(0, 0, width, natural_h))

    def bind_controls(self):
        self._bind_tree(self.body)
        self.canvas.bind("<MouseWheel>", self._wheel)

    def _bind_tree(self, widget):
        # Comboboxes and spinboxes otherwise change the draft on wheel hover.
        widget.bind("<MouseWheel>", self._wheel)
        if isinstance(widget, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Scale, ttk.Notebook, tk.Radiobutton)):
            widget.bind("<FocusIn>", self._reveal, add="+")
            widget.bind("<<RevealInput>>", self._reveal)
        for child in widget.winfo_children():
            self._bind_tree(child)

    def _wheel(self, event):
        if event.delta and self.vertical.winfo_ismapped():
            steps = max(1, abs(event.delta) if MACOS else abs(event.delta)//120)
            self.canvas.yview_scroll(-steps if event.delta > 0 else steps, "units")
        return "break"

    def _reveal(self, event):
        widget = event.widget
        if not widget.winfo_ismapped():
            return
        top, height = widget.winfo_rooty(), widget.winfo_height()
        if isinstance(widget.master, InputRow):
            row_top, row_height = widget.master.focus_bounds(widget)
            if height <= row_height <= self.canvas.winfo_height():
                top, height = row_top, row_height
        for bar, position, length, extent, view_start, visible, scroll in (
            (self.vertical, top-self.body.winfo_rooty(), height,
             self.body.winfo_height(), self.canvas.canvasy(0), self.canvas.winfo_height(), self.canvas.yview_moveto),
            (self.horizontal, widget.winfo_rootx()-self.body.winfo_rootx(), widget.winfo_width(),
             self.body.winfo_width(), self.canvas.canvasx(0), self.canvas.winfo_width(), self.canvas.xview_moveto),
        ):
            if not bar.winfo_ismapped():
                continue
            if isinstance(widget, ttk.Notebook):
                # Only the tab strip is focused, not all of its page contents.
                length = min(length, 36)
            if position < view_start:
                scroll(max(0, position-4)/extent)
            elif position+length > view_start+visible:
                scroll((position+length-visible+4)/extent)
