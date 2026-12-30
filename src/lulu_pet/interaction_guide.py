"""An optional, read-only list of gestures in the companion settings."""

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

from lulu_pet.reminder_surface import SUBTLE
from lulu_pet.settings_page import Disclosure, FormFrame, FormLabel


HINTS = (
    ("抬眼", ("在小橘子上", "停半秒。")),
    ("看小包", ("在河豚包上", "停半秒。")),
    ("回蹭", ("摸摸额头，", "再松手。")),
    ("抖耳朵", ("回蹭时，", "轻点耳尖。")),
    ("点头", ("在脸旁", "上下动两次，", "再停一下。")),
    ("跳舞", ("在脸前", "左右晃鼠标。")),
)


class InteractionGuide(Disclosure):
    def __init__(self, page, font, keys, sprite):
        super().__init__(page, keys, "互动提示", "收起提示")
        self.font = font
        self.sprite = sprite
        self.photo = None
        self.title.configure(text="和噜噜打招呼")
        text = FormFrame(self.details)
        text.grid(row=0, column=0, sticky="ew")
        text.columnconfigure(1, weight=1)
        self.instructions = []
        for index, (action, _) in enumerate(HINTS):
            FormLabel(text, text=action, foreground="#185d56").grid(
                row=index, column=0, sticky="nw", padx=(0, 12), pady=2)
            instruction = FormLabel(text, justify="left")
            instruction.grid(row=index, column=1, sticky="w", pady=2)
            self.instructions.append(instruction)
        self.picture = FormLabel(self.details, takefocus=False)
        self.hint = FormLabel(self.details, foreground=SUBTLE, justify="left")
        self.hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(7, 2))
        self.wrap(font.metrics("linespace") * 21)

    def wrap(self, width):
        self.width = width
        def fit(phrases, room):
            lines = [""]
            for phrase in phrases:
                if lines[-1] and self.font.measure(lines[-1]+phrase) > room:
                    lines.append(phrase)
                else:
                    lines[-1] += phrase
            return "\n".join(lines)

        title_room = max(1, width-self.button.winfo_reqwidth()-10)
        self.title.configure(text=fit(("和噜噜", "打招呼"), title_room), wraplength=title_room)
        conditions = fit(("以日常陪伴和", "默认动效为例。"), width-4)
        apply = fit(("有改动先点「应用」，", "关掉设置再试。"), width-4)
        self.hint.configure(text=conditions+"\n"+apply, wraplength=width-4)
        # Use the same local pose as the size preview. Never decode or
        # schedule an animation just to open settings. Text takes priority.
        room = width - max(self.font.measure(name) for name, _ in HINTS) - 20
        side = min(146, self.font.metrics("linespace") * 4)
        show = max(self.font.measure("".join(parts)) for _, parts in HINTS) + side + 16 <= room
        if show and self.expanded and self.sprite is not None and ImageTk is not None:
            if self.photo is None:
                sprite = self.sprite.copy()
                sprite.thumbnail((side, side), Image.Resampling.LANCZOS)
                self.photo = ImageTk.PhotoImage(sprite, master=self)
                self.picture.configure(image=self.photo)
            self.picture.grid(row=0, column=1, padx=(12, 0))
            room -= side + 16
        else:
            self.picture.grid_remove()
        for instruction, (_, parts) in zip(self.instructions, HINTS):
            instruction.configure(text=fit(parts, room), wraplength=max(1, room))

    def _page(self, event):
        if not self.expanded or event.state & 4 or event.keysym != "Next":
            return super()._page(event)
        # Page by whole instructions. The stock 90% page step can split
        # a wrapped line on both pages and jump straight to the story buttons.
        top = self.canvas.winfo_rooty()
        bottom = top + self.canvas.winfo_height()
        for item in (*self.instructions, self.hint):
            y = item.winfo_rooty()
            if y + item.winfo_height() > bottom:
                if y <= top+4:
                    return super()._page(event)
                offset = y - self.master.winfo_rooty() - 4
                self.canvas.yview_moveto(offset / max(1, self.master.winfo_height()))
                break
        return "break"

    def toggle(self):
        super().toggle()
        if self.expanded:
            self.wrap(self.width)

    def destroy(self):
        super().destroy()
        self.instructions = self.picture = self.photo = self.sprite = self.hint = self.font = None
