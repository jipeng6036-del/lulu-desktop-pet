"""One short round trip on the floor of the current display."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import pi, sin, tau

from lulu_pet.displays import Rect
from lulu_pet.movement import Motion, Point, distance, ease_toward


class StrollPhase(Enum):
    OUT = "out"
    LOOK = "look"
    NOTICE = "notice"
    HOME = "home"
    DONE = "done"


@dataclass
class Stroll:
    origin: Point
    destination: Point
    scale: float
    phase: StrollPhase = StrollPhase.OUT
    elapsed: float = 0.
    first_pointer: Point | None = None
    near_time: float = 0.
    last_greeting: float = 0.
    facing: float = 0.
    step_phase: float = 0.
    stride: float = 0.
    leg_start: float | None = None

    @classmethod
    def plan(cls, origin: Point, area: Rect, width: int, height: int, scale: float, *,
             prefer: int = 1, cushion: Point | None = None) -> Stroll | None:
        if (width > area.width or height > area.height or area.clamp(origin, width, height) != origin):
            return None
        # Leave room for the turn and for the mat if it is on this floor.
        room = {-1: origin.x-area.x, 1: area.right-origin.x-width}
        if cushion is not None and abs(cushion.y-origin.y) < 35*scale:
            offset = cushion.x-origin.x
            side = 1 if offset > 0 else -1
            room[side] = min(room[side], abs(offset)-112*scale)
        for side in (prefer, -prefer):
            span = min(round(96*scale), round(room[side]-10*scale))
            if span >= 72*scale:
                return cls(origin, Point(origin.x+side*span, origin.y), scale)
        return None

    @property
    def direction(self):
        return 1 if self.destination.x > self.origin.x else -1

    @property
    def target(self):
        return self.destination if self.phase == StrollPhase.OUT else self.origin

    @property
    def walking(self):
        return self.facing != 0. or self.phase in {StrollPhase.OUT, StrollPhase.HOME}

    @property
    def glance(self):
        if self.phase != StrollPhase.LOOK:
            return 0.
        # Let the last step settle before looking out, then check the way back.
        def look(start, duration):
            return sin(pi*(self.elapsed-start)/duration)**2 if start < self.elapsed < start+duration else 0.
        return self.direction * (look(.44, 1.10) - .74*look(1.54, 1.04))

    def _enter(self, phase):
        self.phase = phase
        self.elapsed = 0.
        self.leg_start = None

    def recall(self):
        if self.phase not in {StrollPhase.HOME, StrollPhase.DONE}:
            self._enter(StrollPhase.HOME)

    def _noticed(self, motion, dt, cursor):
        # The cursor left on a menu item is not an invitation. Require a
        # deliberate approach and a brief stay, not a passing pointer.
        if self.first_pointer is None:
            self.first_pointer = cursor
        if not self._near(motion, cursor) or distance(cursor, self.first_pointer) < 12*self.scale:
            self.near_time = 0.
        else:
            self.near_time += dt
        return self.near_time >= .35

    def _near(self, motion, cursor):
        face = Point(motion.x+96*self.scale, motion.y+76*self.scale)
        return cursor is not None and distance(cursor, face) <= 90*self.scale

    def _turn(self, toward, dt):
        # The first 13 gait poses are a turn in place. Show each one at
        # the original rate, without advancing the window across the desk.
        limit = dt * 1.7
        self.facing = max(-.68, min(.68, self.facing))
        delta = toward-self.facing
        self.facing = toward if abs(delta) <= limit+1e-8 else self.facing + max(-limit, min(limit, delta))
        self.stride = 0.

    def advance(self, motion: Motion, dt: float, cursor: Point | None) -> Motion:
        dt = min(.1, max(0., dt))
        self.elapsed += dt
        if self.phase in {StrollPhase.OUT, StrollPhase.LOOK} and self._noticed(motion, dt, cursor):
            self._enter(StrollPhase.NOTICE)
        if self.phase == StrollPhase.NOTICE:
            # Give the user a moment of actual eye contact after the turn.
            if self.facing:
                self.elapsed = 0.
            if self._near(motion, cursor):
                self.last_greeting = self.elapsed
            if self.elapsed >= 2.6 or (self.elapsed >= 1.2 and self.elapsed-self.last_greeting >= .5):
                self.recall()
        elif self.phase == StrollPhase.LOOK and self.elapsed >= 2.7:
            self.recall()
        if self.phase not in {StrollPhase.OUT, StrollPhase.HOME}:
            self._turn(0., dt)
            return Motion(motion.x, self.origin.y)
        target = self.target
        if self.phase == StrollPhase.HOME and motion.x == target.x:
            self._turn(0., dt)
            if not self.facing:
                self._enter(StrollPhase.DONE)
            return Motion(target.x, target.y)
        side = self.direction if self.phase == StrollPhase.OUT else -self.direction
        if self.leg_start is None:
            self._turn(.68*side, dt)
            if self.facing == .68*side:
                self.leg_start = motion.x
            return Motion(motion.x, self.origin.y)
        # Use an integral number of short steps. The entry and exit cells
        # are the closest matches to the standing side pose in each bank.
        span = abs(target.x-self.leg_start)
        # The shorter left stride covers roughly half the distance of the
        # right one. Matching the two tempos would slide the planted foot.
        cycles = max(1, round(span/((48 if side < 0 else 96)*self.scale)))
        speed = min(78*self.scale, max(36*self.scale, span*30/(cycles*18)))
        step = ease_toward(motion, target, dt, self.scale, speed_limit=speed)
        progress = abs(step.x-self.leg_start)/span
        phase = (13 if side < 0 else 12) / 18
        self.step_phase = tau*(phase + cycles*progress)
        self.stride = min(.4, abs(step.vx)/(195*self.scale))
        self.facing = side*(.68 + .32*max(.04, self.stride))
        if step.x == target.x and self.phase == StrollPhase.OUT:
            self._enter(StrollPhase.LOOK)
        return step
