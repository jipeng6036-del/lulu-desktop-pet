"""Slide Lulu behind the bottom edge without moving a window off screen."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp

from lulu_pet.displays import Rect
from lulu_pet.movement import Point


def _ease(value: float) -> float:
    t = min(1., max(0., value))
    return t*t*(3.-2.*t)


@dataclass
class EdgePeek:
    origin: Point
    floor: int
    depth: int
    scale: float
    direction: int
    instant: bool
    travel: float = 0.
    shown_shift: int = 0
    elapsed: float = 0.
    return_from: float | None = None
    look_x: float = 0.
    look_y: float = 0.

    @classmethod
    def plan(cls, origin: Point, work: Rect, width: int, height: int, scale: float,
             *, instant: bool = False) -> EdgePeek | None:
        if (width > work.width or height > work.height or scale <= 0
                or work.clamp(origin, width, height) != origin):
            return None
        side = 1 if origin.x + width/2 <= work.x + work.width/2 else -1
        # Keep both ears, the orange, the muzzle and a little shoulder.
        peek = cls(origin, work.bottom-height, round(88*scale), scale, side, instant)
        if instant:
            peek.travel = peek.distance
        return peek

    @property
    def distance(self):
        return self.floor-self.origin.y + self.depth

    @property
    def point(self):
        return Point(self.origin.x, min(self.floor, self.origin.y+round(self.travel)))

    @property
    def shift(self):
        return max(0, self.origin.y+round(self.travel)-self.floor)

    @property
    def contact(self):
        return 1.-_ease(self.travel / (32*self.scale))

    @property
    def parked(self):
        return self.return_from is None and self.travel == self.distance

    @property
    def finished(self):
        return self.return_from is not None and self.travel == 0

    def recall(self):
        if self.return_from is None:
            self.return_from = self.travel
            self.elapsed = 0.
            if self.instant:
                self.travel = 0.

    def advance(self, dt: float):
        if self.parked or self.finished:
            return
        self.elapsed += max(0., dt)
        returning = self.return_from is not None
        distance = self.return_from if returning else self.distance
        # Near the taskbar the only movement is the short tuck. Give taller
        # screens some additional travel time without a long wait to return.
        duration = .22 + min(.48, max(0., distance-self.depth)/self.scale * .00085)
        progress = _ease(self.elapsed/duration)
        self.travel = distance * (1-progress if returning else progress)

    def look(self, dt: float, dx: float = 0., dy: float = 0.):
        """Track a nearby pointer in logical pixels, settling toward the screen."""
        fraction = 1.-exp(-max(0., dt)*13.)
        self.look_x += (dx-self.look_x)*fraction
        self.look_y += (dy-self.look_y)*fraction
        if abs(self.look_x)+abs(self.look_y) < .03:
            self.look_x = self.look_y = 0.

    def gaze(self, work: bool = False):
        reach = .5 if work else 1.
        bias = 1.6*self.direction
        strength = _ease(self.travel/self.distance)
        return ((bias + reach*self.look_x)*strength, (-1.9 + reach*self.look_y)*strength)


@dataclass
class EdgePull:
    """Keep the picked point under the finger until the actor clears the edge."""
    depth: int
    shift: int
    released_at: float | None = None

    def follow(self, desired: Point, floor: int) -> Point:
        self.shift = max(0, min(self.depth, desired.y-floor))
        return Point(desired.x, min(desired.y, floor))

    def release(self, now: float):
        self.depth = self.shift
        self.released_at = now

    def settle(self, now: float):
        if self.released_at is not None:
            self.shift = round(self.depth*(1.-_ease((now-self.released_at)/.26)))
