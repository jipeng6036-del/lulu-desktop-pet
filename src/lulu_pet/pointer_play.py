"""Recognize brief local gestures from the pet's existing gaze samples."""

from dataclasses import dataclass

from lulu_pet.companion import Action, Tease, follow_tease


NOD_INNER = 54
NOD_OUTER = 109
NOD_HEIGHT = 58


def within_reach(dx, dy, scale):
    """Only check mouse buttons inside either game's local gesture area."""
    return ((abs(dx) <= 210 and -75 <= dy <= 100)
            or (abs(dx) <= NOD_OUTER*scale and abs(dy) <= NOD_HEIGHT*scale))


@dataclass
class _Nod:
    x: float
    side: int
    started: float
    crossed: float
    turns: int = 0
    rest: tuple[float, float, float] | None = None


class PointerPlay:
    """A horizontal shake invites a dance. Two vertical loops invite a nod."""

    def __init__(self):
        self.tease = Tease()
        self.nod: _Nod | None = None
        self.nod_available = 0.0
        self.last_sample: float | None = None

    def cancel(self):
        if self.tease.side or self.tease.turns:
            self.tease = Tease(available_at=self.tease.available_at)
        self.nod = None
        self.last_sample = None

    def sample(self, now, dx, dy, scale):
        """dx and dy are desktop pixels relative to the center of the face."""
        if self.last_sample is not None and not 0 <= now - self.last_sample <= .25:
            self.cancel()
        self.last_sample = now
        self.tease, dance = follow_tease(self.tease, dx, dy, now, allowed=True)
        if dance:
            self.nod = None
            return Action.DANCE

        # Reserve the middle of the face for direct contact. Work in sprite
        # units so either side of the face works at every display scale.
        x, y = dx/scale, dy/scale
        if now < self.nod_available or not NOD_INNER <= abs(x) <= NOD_OUTER or abs(y) > NOD_HEIGHT:
            self.nod = None
            return None
        side = 1 if y >= 18 else -1 if y <= -18 else 0
        nod = self.nod
        if (nod is None or abs(x-nod.x) > 14
                or (now-nod.started > 1.65 if nod.turns < 4 else now-nod.crossed > .45)):
            self.nod = _Nod(x, side, now, now) if side else None
            return None
        if side and side != nod.side:
            if now-nod.crossed < .075 or nod.turns >= 6 or now-nod.started > 1.65:
                self.nod = None
                return None
            nod.side = side
            nod.turns += 1
            nod.crossed = now
            nod.rest = None
        if nod.turns < 4:
            return None

        # A short stop at the end gives Lulu a turn to reply.
        if nod.rest is None or max(abs(x-nod.rest[0]), abs(y-nod.rest[1])) > 4:
            nod.rest = x, y, now
        elif now-nod.rest[2] >= .18:
            self.nod_available = now+12
            self.cancel()
            return Action.MIRROR_NOD
        return None
