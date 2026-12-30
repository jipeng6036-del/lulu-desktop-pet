"""Pure scoring and timing for the two explicit desktop games."""

from dataclasses import dataclass
from enum import Enum

from lulu_pet.displays import Rect
from lulu_pet.movement import Point


@dataclass(frozen=True)
class Hoop:
    x: int
    y: int
    width: int

    @classmethod
    def on_display(cls, area: Rect, actor: Point, scale: float):
        width = max(28, min(round(114 * scale), area.width // 3))
        half = width // 2
        gap = min(round(36 * scale), area.width // 6)
        center = actor.x + round(96 * scale)
        side = 1 if center < area.x + area.width // 2 else -1
        x = max(area.x + half + gap, min(area.right - half - gap, center + round(side * 290 * scale)))
        y = max(area.y + area.height // 5,
                min(area.bottom - area.height // 6, actor.y + round(64 * scale)))
        return cls(x, y, width)

    def clears_rim(self, x: float, radius: float) -> bool:
        # The whole orange must clear the inner rim. Touching either side is a miss.
        return abs(x - self.x) + radius < self.width / 2

    def scores(self, before, after, radius: float) -> bool:
        if not before[1] < self.y <= after[1]:
            return False
        fraction = (self.y - before[1]) / (after[1] - before[1])
        entry_x = before[0] + (after[0] - before[0]) * fraction
        return self.clears_rim(entry_x, radius)


class BasketGame:
    shots_per_round = 3

    def __init__(self, hoop: Hoop):
        self.hoop = hoop
        self.shots = 0
        self.score = 0
        self.results: tuple[bool, ...] = ()
        self.in_flight = False
        self.hit = False
        self.result_until: float | None = None

    @property
    def complete(self) -> bool:
        return self.shots == self.shots_per_round and not self.in_flight

    def throw(self) -> bool:
        if self.in_flight or self.complete:
            return False
        self.shots += 1
        self.in_flight, self.hit = True, False
        return True

    def sample(self, before, after, radius: float) -> None:
        if self.in_flight and not self.hit and self.hoop.scores(before, after, radius):
            self.hit = True
            self.score += 1

    def recovered(self) -> None:
        if self.in_flight:
            self.results += (self.hit,)
        self.in_flight = False


class RhythmPhase(str, Enum):
    DEMO = "demo"
    INPUT = "input"
    NEXT = "next"
    MISSED = "missed"
    DONE = "done"
    CLOSED = "closed"


class RhythmGame:
    palm_x, palm_y = .26, .46
    palm_rx, palm_ry = .095, .12
    patterns = ((0.0, 0.65), (0.0, 0.65, 1.60), (0.0, 0.65, 1.60, 2.25))
    demo_lead = 0.55
    demo_hold = 0.30
    demo_tail = 0.62
    first_press_wait = 7.0
    tolerance = 0.26
    next_pause = 0.72
    panel_timeout = 9.0
    contact_time = 0.19

    def __init__(self, now: float):
        self.level = 0
        self.retry_available = True
        self.phase = RhythmPhase.DEMO
        self.phase_at = now
        self.hits = 0
        self.first_hit: float | None = None
        self.last_hit: float | None = None

    @property
    def beats(self) -> int:
        return len(self.patterns[self.level])

    def demo_beat(self, now: float) -> int | None:
        elapsed = now - self.phase_at - self.demo_lead
        for index, offset in enumerate(self.patterns[self.level]):
            if offset <= elapsed < offset + self.demo_hold:
                return index + 1
        return None

    def advance(self, now: float) -> None:
        age = now - self.phase_at
        if self.phase == RhythmPhase.DEMO:
            if age >= self.demo_lead + self.patterns[self.level][-1] + self.demo_tail:
                self.phase, self.phase_at = RhythmPhase.INPUT, now
        elif self.phase == RhythmPhase.INPUT:
            duration = self.first_press_wait if self.first_hit is None else self.patterns[self.level][self.hits] + self.tolerance
            if now > (self.phase_at if self.first_hit is None else self.first_hit) + duration:
                self.phase, self.phase_at = RhythmPhase.MISSED, now
        elif self.phase == RhythmPhase.NEXT and age >= self.next_pause:
            self.level += 1
            self.retry_available = True
            self._demo(now)
        elif self.phase in {RhythmPhase.MISSED, RhythmPhase.DONE} and age >= self.panel_timeout:
            self.phase = RhythmPhase.CLOSED

    @classmethod
    def palm_bounds(cls, actor: Rect) -> Rect:
        x = actor.x + round(actor.width * cls.palm_x)
        y = actor.y + round(actor.height * cls.palm_y)
        rx, ry = round(actor.width * cls.palm_rx), round(actor.height * cls.palm_ry)
        return Rect(x-rx, y-ry, rx*2, ry*2)

    @classmethod
    def on_palm(cls, x: float, y: float) -> bool:
        return ((x - cls.palm_x) / cls.palm_rx) ** 2 + ((y - cls.palm_y) / cls.palm_ry) ** 2 <= 1

    def press(self, now: float, x: float, y: float) -> bool:
        if not self.on_palm(x, y):
            self.advance(now)
            return False
        return self.beat(now)

    def beat(self, now: float) -> bool:
        """Score one deliberate beat using the same timing for either input."""
        # An event can reveal the input prompt, but cannot also answer it.
        prompted = self.phase == RhythmPhase.INPUT
        self.advance(now)
        if not prompted or self.phase != RhythmPhase.INPUT:
            return False
        if self.last_hit is not None and now - self.last_hit < self.contact_time:
            return False
        if self.first_hit is not None:
            target = self.first_hit + self.patterns[self.level][self.hits]
            if now < target - self.tolerance:
                return False
        else:
            self.first_hit = now
        self.hits += 1
        self.last_hit = now
        if self.hits == self.beats:
            self.phase = RhythmPhase.NEXT if self.level < len(self.patterns) - 1 else RhythmPhase.DONE
            self.phase_at = now
        return True

    def retry(self, now: float) -> bool:
        if self.phase == RhythmPhase.MISSED:
            self.advance(now)
        if self.phase != RhythmPhase.MISSED or not self.retry_available:
            return False
        self.retry_available = False
        self._demo(now)
        return True

    def _demo(self, now: float) -> None:
        self.phase, self.phase_at = RhythmPhase.DEMO, now
        self.hits = 0
        self.first_hit = self.last_hit = None

    def pose(self, now: float) -> tuple[str, float, int]:
        if self.last_hit is not None:
            age = max(0.0, now - self.last_hit)
            if self.phase == RhythmPhase.INPUT and age < .34:
                return "rhythm-contact", min(age, .34 - age) * 2, 3
            if self.phase in {RhythmPhase.NEXT, RhythmPhase.DONE} and age < .60:
                return "rhythm-contact", age * (1.1 / .60), 3
        if self.phase == RhythmPhase.DEMO:
            for beat in self.patterns[self.level]:
                age = now - self.phase_at - self.demo_lead - beat
                if -.23 <= age < 0:
                    return "rhythm-highfive", (age + .23) * (.8 / .23), 1
                if 0 <= age < .11:
                    return "rhythm-highfive", .8, 1
                if .11 <= age < .36:
                    return "rhythm-highfive", 4.4 + (age - .11) * (.6 / .25), 1
        if self.phase == RhythmPhase.INPUT:
            return "rhythm-highfive", min(.8, max(0, now - self.phase_at) * (.8 / .24)), 1
        return "none", 0.0, 0
