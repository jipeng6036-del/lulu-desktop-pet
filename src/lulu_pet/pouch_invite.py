"""Timing for a single, optional look inside Lulu's pufferfish pouch."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import cos, tau
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lulu_pet.ambient_motion import AmbientPose


INTRO = 1.65
RAISE = 26 / 30
HOLD = 2.2
DURATION = INTRO + 2*RAISE + HOLD
RETRY_AFTER = 240.
SETTLE = .27


@dataclass(frozen=True)
class PouchGlance:
    """The head and eyes actually shown when an early reply took over."""
    pose: AmbientPose
    eyes: tuple[float, float] | None

    def settle(self, remaining: float):
        # The first frame is still the exact glance, even after a long press.
        t = max(0., min(1., remaining / (SETTLE-.02)))
        gain = t*t*(3-2*t)
        pose = replace(self.pose, head_x=self.pose.head_x*gain, head_y=self.pose.head_y*gain,
                       breath=self.pose.breath*gain, eyelid=round(self.pose.eyelid*gain))
        eyes = None if self.eyes is None else tuple(c*gain for c in self.eyes)
        return pose, eyes


def pouch_frame(age: float, attention: float = 0.) -> int | None:
    """Return a feed-open frame, stopping before the fruit appears at 29."""
    t = age-INTRO
    if t < 0:
        return None
    if t < RAISE:
        return round(30*t)
    t -= RAISE
    if t < HOLD:
        # One quiet rummage. If the pointer nears the pouch, lift the paw
        # slightly. Meet frame 26 at both ends regardless of the pointer.
        frame = 24 + 2*cos(tau*t/HOLD)
        amount = min(1., t/.32, (HOLD-t)/.32) * min(1., max(0., attention))
        return round(frame + (28-frame)*amount)
    return max(0, round(26-30*(t-HOLD)))
