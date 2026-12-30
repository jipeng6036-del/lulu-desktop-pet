"""Local, cumulative familiarity; time away never subtracts affection."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Bond:
    visits: int = 0
    pets: int = 0
    highfives: int = 0
    games: int = 0
    dances: int = 0
    work_sessions: int = 0

    @property
    def interactions(self) -> int:
        return self.pets + self.highfives + self.games + self.dances + self.work_sessions

    @property
    def level(self) -> int:
        return 3 if self.interactions >= 20 else 2 if self.interactions >= 8 else 1 if self.interactions >= 2 else 0

    @property
    def next_milestone(self) -> int | None:
        return 2 if self.interactions < 2 else 8 if self.interactions < 8 else 20 if self.interactions < 20 else None

    @property
    def favorite(self) -> str:
        return max(((self.pets, "pet"), (self.highfives, "highfive"), (self.games, "fetch"),
                    (self.dances, "dance"), (self.work_sessions, "work")),
                   key=lambda item: item[0])[1]

    def summary(self, *, protected=False) -> str:
        if protected:
            return "陪伴记录暂不可用"
        label = "噜噜：" + ("慢慢熟悉中", "有点熟悉了", "熟悉的伙伴", "老朋友了")[self.level]
        return label + (f" · 累计 {self.interactions} 次" if self.interactions else "")


def award(state: Bond, kind: str) -> Bond:
    field = {"pet": "pets", "highfive": "highfives", "fetch": "games", "visit": "visits",
             "dance": "dances", "work": "work_sessions"}.get(kind)
    if field is None:
        raise ValueError("Unknown familiarity event")
    return replace(state, **{field: min(1_000_000, getattr(state, field) + 1)})
