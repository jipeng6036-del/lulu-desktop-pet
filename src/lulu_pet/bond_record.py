"""A read-only disclosure on the companion page. No settings variables."""

from lulu_pet.reminder_surface import SUBTLE
from lulu_pet.settings_page import Disclosure, FormFrame, FormLabel


class BondRecord(Disclosure):
    def __init__(self, page, font, bond, keys):
        super().__init__(page, keys, "展开记录", "收起记录")
        self.font = font
        self.width = font.metrics("linespace") * 21
        self.total = FormLabel(self)
        self.rows, self.values = [], []
        for index, name in enumerate(("摸摸头", "击掌", "橘子互动", "一起跳舞", "陪我工作")):
            # A light band connects each label to its count without turning
            # the record into a progress target or adding a focus stop.
            style = "Record.LuluSettings" if index % 2 == 0 else "LuluSettings"
            row = FormFrame(self.details, style=style+".TFrame")
            row.grid(row=index, sticky="ew", pady=2)
            FormLabel(row, text=name, style=style+".TLabel").pack(side="left")
            value = FormLabel(row, style=style+".TLabel", foreground="#185d56")
            value.pack(side="right")
            self.rows.append(row)
            self.values.append(value)
        self.empty = FormLabel(self.details, foreground=SUBTLE)
        self.empty.grid(row=0, sticky="w", pady=2)
        self.hint = FormLabel(self.details, foreground=SUBTLE, justify="left")
        self.hint.grid(row=len(self.rows), sticky="w", pady=(6, 0))
        self.refresh(bond)

    def destroy(self):
        super().destroy()
        # Release both directions of the Tk master/child relationships.
        self.total = self.empty = self.hint = None
        self.rows = self.values = self.font = None

    def refresh(self, bond, *, protected=False):
        self.bond = bond
        self.summary = bond.summary(protected=protected)
        show_counts = bool(bond.interactions and not protected)
        self.empty.configure(text="没能读取原有记录。\n请检查设置后重启噜噜。" if protected else "还没有互动记录")
        if show_counts:
            self.empty.grid_remove()
        else:
            self.empty.grid()
        for row, value, count in zip(self.rows, self.values, (
                bond.pets, bond.highfives, bond.games, bond.dances, bond.work_sessions)):
            if show_counts:
                value.configure(text=f"{count} 次")
                row.grid()
            else:
                row.grid_remove()
                value.configure(text="")
        if protected:
            self.hint.grid_remove()
        else:
            self.hint.grid()
        self.wrap(self.width)

    def wrap(self, width):
        self.width = width
        # Reserve both ends even if a live update takes a count to its cap.
        spare = width - self.font.measure("橘子互动 1000000 次") - 8
        inset = min(round(self.font.metrics("linespace")*.18), max(0, spare//2))
        vertical = 2 if spare >= self.font.measure("橘"*4) else 0
        for row in self.rows:
            row.configure(padding=(inset, vertical))
        room = width - self.button.winfo_reqwidth() - 10
        title, _, total = self.summary.partition(" · ")
        stacked = max(self.font.measure(title), self.font.measure(total)) > room
        text = self.summary
        self.total.grid_remove()
        if stacked and total and self.font.measure(total) <= room:
            text = title
            self.total.configure(text=total)
            self.total.grid(row=1, column=0, sticky="w")
        elif total and self.font.measure(text) > (width if stacked else room):
            text = f"{title}\n{total}"
        self.title.configure(text=text, wraplength=width)
        self.title.grid(columnspan=2 if stacked else 1)
        self.button.grid(row=int(stacked), column=1, sticky="e")
        self.empty.configure(wraplength=width)

        def fit(left, right):
            return left+right if self.font.measure(left+right) <= width else left+"\n"+right

        other = fit("其他同类互动，", "30 秒内只记一次。")
        work = fit("每段工作陪伴", "满 5 分钟记一次。")
        self.hint.configure(text=fit("橘子互动按回合记。", other)+"\n"+work, wraplength=width)
