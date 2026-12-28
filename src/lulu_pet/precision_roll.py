"""Three pull-and-release shots on a one-dimensional desktop lane."""

from dataclasses import dataclass
from enum import Enum
from math import sqrt

from lulu_pet.displays import Rect
from lulu_pet.ground_geometry import ORANGE_RADIUS
from lulu_pet.movement import Point


class RollPhase(str, Enum):
    READY = "ready"
    AIM = "aim"
    ROLL = "roll"
    FEEDBACK = "feedback"
    RESULTS = "results"
    CLOSED = "closed"


@dataclass(frozen=True)
class RollLane:
    start: Point
    direction: int
    radius: float
    pull_limit: float
    distance: float

    @classmethod
    def on_display(cls, work: Rect, actor: Rect, floor: float, scale: float):
        radius = ORANGE_RADIUS * scale
        left = actor.x - work.x
        right = work.right - actor.right
        direction = 1 if right >= left else -1
        space = max(left, right)
        # Reserve space for the backswing, ball, and the target's outer edge.
        pull = min(58 * scale, space * .22)
        edge = actor.right if direction > 0 else actor.x
        start = edge + direction * (pull + radius + 5 * scale)
        distance = min(224 * scale, space - abs(start - edge) - radius - 5 * scale)
        if distance < 115 * scale:
            return None
        y = max(work.y + radius, min(work.bottom - radius, floor - radius))
        return cls(Point(round(start), round(y)), direction, radius, pull, distance)


class PrecisionRoll:
    shots_per_round = 3
    power_steps = 20
    # Center as a fraction of useful travel, then full target width in radii.
    targets = ((.43, 4.7), (.79, 4.2), (.59, 3.6))
    feedback_seconds = 1.15
    result_seconds = 12
    input_seconds = 45

    def __init__(self, lane: RollLane, now: float):
        self.lane = lane
        self.phase = RollPhase.READY
        self.phase_at = now
        self.shots = self.score = 0
        self.results: tuple[bool, ...] = ()
        self.hit = False
        self.x = float(lane.start.x)
        self.angle = 0.0
        self.pull = 0.0
        self.keyboard_aim = False
        self.pointer_x = lane.start.x
        self.launch_x = self.x
        self.travel = 0.0
        self.duration = 0.0

    @property
    def ball_position(self):
        return Point(round(self.x), self.lane.start.y)

    @property
    def power(self):
        return self.pull / self.lane.pull_limit

    @property
    def minimum_pull(self):
        return self.lane.radius * .40

    @property
    def stop_offset(self):
        """Signed error in the direction of travel, independent of lane side."""
        return (self.x - self.target[0]) * self.lane.direction

    @property
    def shot(self):
        return self.shots + (self.phase in {RollPhase.READY, RollPhase.AIM})

    @property
    def target(self):
        fraction, width_in_radii = self.targets[self.shot - 1]
        half = min(self.lane.distance * .20, self.lane.radius * width_in_radii / 2)
        center = self.lane.start.x + self.lane.direction * self.lane.distance * fraction
        return center, half

    def expire(self, now: float) -> bool:
        """Enforce the same cut-off between animation ticks and while a menu is open."""
        age = now - self.phase_at
        if ((self.phase in {RollPhase.READY, RollPhase.AIM} and age >= self.input_seconds)
                or (self.phase == RollPhase.RESULTS and age >= self.result_seconds)):
            self.phase = RollPhase.CLOSED
        return self.phase == RollPhase.CLOSED

    def _can_aim(self, now: float) -> bool:
        return not self.expire(now) and (
            self.phase == RollPhase.READY or self.phase == RollPhase.AIM and self.keyboard_aim)

    def grab(self, now: float, pointer: Point) -> bool:
        if not self._can_aim(now):
            return False
        # Taking the ball from a keyboard aim must not snap it to zero.
        self.pointer_x = pointer.x + self.pull * self.lane.direction
        self.keyboard_aim = False
        self.phase, self.phase_at = RollPhase.AIM, now
        return True

    def drag(self, pointer: Point) -> None:
        if self.phase != RollPhase.AIM or self.keyboard_aim:
            return
        self.pull = min(self.lane.pull_limit, max(0, (self.pointer_x - pointer.x) * self.lane.direction))
        self._place(self.lane.start.x - self.lane.direction * self.pull)

    def adjust_power(self, now: float, direction: int) -> bool:
        if not self._can_aim(now):
            return False
        step = round(self.power*self.power_steps)
        selected = max(0, min(self.power_steps, step+direction))
        if selected == step:
            return False
        if selected == 0:
            self._reset(now)
            return True
        self.keyboard_aim = True
        self.phase, self.phase_at = RollPhase.AIM, now
        self.pull = self.lane.pull_limit*selected/self.power_steps
        self._place(self.lane.start.x - self.lane.direction*self.pull)
        return True

    def launch_from_keys(self, now: float) -> bool:
        if self.expire(now) or not self.keyboard_aim or self.phase != RollPhase.AIM:
            return False
        self.keyboard_aim = False
        self._launch(now)
        return True

    def cancel_aim(self, now: float) -> None:
        if not self.expire(now) and self.phase == RollPhase.AIM:
            self._reset(now)

    def release(self, now: float, pointer: Point) -> None:
        if self.expire(now) or self.phase != RollPhase.AIM or self.keyboard_aim:
            return
        self.drag(pointer)
        self._launch(now)

    def _launch(self, now: float) -> None:
        if self.pull < self.minimum_pull:
            self._reset(now)
            return
        self.launch_x = self.x
        self.travel = self.pull + self.lane.distance * self.power ** 2
        deceleration = 1.25 * self.lane.distance
        self.duration = sqrt(2 * self.travel / deceleration)
        self.shots += 1
        self.phase, self.phase_at = RollPhase.ROLL, now

    def advance(self, now: float) -> None:
        age = max(0., now - self.phase_at)
        if self.phase == RollPhase.ROLL:
            progress = min(1., age / self.duration)
            self._place(self.launch_x + self.lane.direction * self.travel * progress * (2 - progress))
            if progress == 1:
                center, half = self.target
                self.hit = abs(self.x - center) + self.lane.radius <= half
                self.score += int(self.hit)
                self.results += (self.hit,)
                self.phase, self.phase_at = RollPhase.FEEDBACK, now
        elif self.phase == RollPhase.FEEDBACK and age >= self.feedback_seconds:
            if self.shots == self.shots_per_round:
                self.phase, self.phase_at = RollPhase.RESULTS, now
            else:
                self._reset(now)
        else:
            self.expire(now)

    def _place(self, x: float) -> None:
        self.angle += (x - self.x) / self.lane.radius
        self.x = x

    def _reset(self, now: float) -> None:
        self.keyboard_aim = False
        self.x, self.angle, self.pull = float(self.lane.start.x), 0.0, 0.0
        self.phase, self.phase_at = RollPhase.READY, now
