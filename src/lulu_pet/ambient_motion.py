"""Quiet background motion and the ordinary cursor chase, in sprite coordinates."""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, exp, hypot, pi

from lulu_pet.displays import Rect
from lulu_pet.movement import Point, distance
from lulu_pet.pet_state import PetMood


CHASE_PAW = {1: Point(147, 124), -1: Point(41, 92)}


def ambient_mode(quiet: bool, work: bool, reduced: bool, observation: bool) -> str:
    if reduced:
        return "reduced"
    if quiet or observation:
        return "quiet"
    return "work" if work else "normal"


@dataclass(frozen=True)
class AmbientPose:
    breath: float
    head_x: float
    head_y: float
    stride: float = 0.0
    step_phase: float = 0.0
    heading: float = 0.0
    eyelid: int = 0
    facing: float = 0.0
    walking: bool = False
    scan: float = 0.0
    travel_stride: float | None = None
    pouch_sway: float = 0.0


@dataclass(frozen=True)
class ChaseApproach:
    target: Point
    pointer_reachable: bool
    pointer_settled: bool


class AmbientMotion:
    def __init__(self, now: float, cycle_distances=(50.0,50.0)) -> None:
        self.last_at = now
        self.look_at: float | None = None
        self.gaze_motion_until = 0.
        self.look_x = self.look_y = 0.0
        self.eye_x = self.eye_y = 0.0
        self.head_x = self.head_y = 0.0
        self.hovering = False
        self.breath_phase = 0.0
        self.stride = self.step_phase = self.heading = 0.0
        self.facing = 0.0
        self.last_step_at = None
        self.far_since = None
        self.walk_remaining = float("inf")
        self.cycle_distances = cycle_distances
        self.position: tuple[float, float] | None = None
        self.chase_side = 0
        self.last_pointer: Point | None = None
        self.pointer_still_since: float | None = None
        self.manual_chase = False
        self.poke_at = None
        self.returning_home = False

    def look(self, now: float, x: float, y: float, mode: str, *, allowed: bool, crown: bool,
             pointer_present: bool = True) -> None:
        dx, dy = x - 96, y - 76
        # Follow around the whole sprite, including the transparent corners and below its feet.
        outside = hypot(max(0.0, -x, x - 192), max(0.0, -y, y - 208))
        reach = 84 if mode == "normal" else 56
        dt = 1 / 30 if self.look_at is None else max(0.0, min(0.1, now - self.look_at))
        self.look_at = now
        attentive = allowed and mode in {"normal", "work"}
        near = (attentive and pointer_present and not crown
                and outside <= reach + (10 if self.hovering else 0))
        entering = near and not self.hovering
        self.hovering = near
        if attentive and not near and not crown:
            if self.far_since is None:
                self.far_since = now
        else:
            self.far_since = None
        gain = 1.0 if mode == "normal" else 0.70
        tx = min(1.0, max(-1.0, dx / 118.0)) * gain if near else 0.0
        ty = min(1.0, max(-1.0, dy / 110.0)) * gain if near else 0.0
        weight = 1 - exp(-dt / (0.075 if near else 0.21))
        self.look_x += (tx - self.look_x) * weight
        self.look_y += (ty - self.look_y) * weight
        eye_gain = 1.0 if mode == "normal" else 0.84
        eye_x = max(-3.3, min(3.3, dx * 0.056)) * eye_gain if near else 0.0
        eye_y = max(-3.0, min(3.0, (y - 60) * 0.065)) * eye_gain if near else 0.0
        eye_dt = max(dt, 1 / 30) if entering else dt
        eye_weight = 1 - exp(-eye_dt / (0.026 if near else 0.13))
        # Ask for a steadier presentation clock only while the eyes or head
        # are visibly moving. A pointer parked beside Lulu can stay all day.
        if not near:
            self.gaze_motion_until = 0.
        elif (abs(eye_x-self.eye_x)+abs(eye_y-self.eye_y) > .055
              or abs(6.6*tx-self.head_x)+abs(5.*ty-self.head_y) > .12):
            self.gaze_motion_until = now+.18
        self.eye_x += (eye_x - self.eye_x) * eye_weight
        self.eye_y += (eye_y - self.eye_y) * eye_weight
        head_weight = 1 - exp(-dt / (0.20 if near else 0.24))
        self.head_x += (6.6 * self.look_x - self.head_x) * head_weight
        self.head_y += (5.0 * self.look_y - self.head_y) * head_weight
        if not near and abs(self.eye_x) + abs(self.eye_y) < 0.035:
            self.eye_x = self.eye_y = 0.0
        if not near and hypot(self.look_x, self.look_y) < 0.012 and hypot(self.head_x, self.head_y) < 0.045:
            self.look_x = self.look_y = self.head_x = self.head_y = 0.0

    @property
    def eyes(self) -> tuple[float, float] | None:
        if abs(self.eye_x) + abs(self.eye_y) < 0.035:
            return None
        return self.eye_x, self.eye_y

    @property
    def tracking(self) -> bool:
        return self.hovering or self.eyes is not None or abs(self.head_x) + abs(self.head_y) >= 0.045

    def retain_gaze(self, weight: float) -> None:
        """Resume tracking from the fraction of the look still visible."""
        self.look_x *= weight
        self.look_y *= weight
        self.eye_x *= weight
        self.eye_y *= weight
        self.head_x *= weight
        self.head_y *= weight

    def alone(self, now: float) -> bool:
        return self.far_since is not None and now - self.far_since >= 2.0

    def sample(self, now: float, position: tuple[float, float], scale: float,
               mode: str, *, walking: bool, looking: bool, pursuing: bool = False) -> AmbientPose:
        dt = max(0.0, min(0.1, now - self.last_at))
        self.last_at = now
        dx, dy = (0.0, 0.0) if self.position is None else (
            (position[0] - self.position[0]) / scale, (position[1] - self.position[1]) / scale)
        self.position = position
        # Ignore externally repositioned windows. Gait advances with distance
        # along the actual path, including when the cursor reverses direction.
        travel = hypot(dx, dy)
        moving = walking and dt > 0 and 0.04 < travel < 55
        if moving:
            self.last_step_at = now
        elif not walking:
            self.last_step_at = None
        length = self.cycle_distances[int((dx if abs(dx)>.2 else self.facing)>=0)]
        progress = travel if pursuing else min(22.0, travel)
        self.step_phase = (self.step_phase + (progress*2*pi/length if moving else 0.0)) % (2*pi)
        weight = 1 - exp(-dt * (16 if moving else 19))
        drive = min(1.0, travel / max(dt * 155, 1.0)) if moving else 0.0
        direction = max(-1.0, min(1.0, dx / max(dt * 115, 1.0))) if moving else 0.0
        waiting_for_step = (walking and not moving and travel <= .04 and self.last_step_at is not None
                            and now - self.last_step_at < .09 and self.walk_remaining > .9)
        if not waiting_for_step:
            self.stride += (drive - self.stride) * weight
            self.heading += (direction - self.heading) * weight
        side = (1 if dx > 0 else -1) if abs(dx) > .2 else (self.chase_side or (1 if self.facing >= 0 else -1))
        # The feet keep their phase on reversal. Turn the torso through the front,
        # and start facing the hand before the last short steps come to rest.
        if pursuing and moving:
            # A slow approach still faces the ball. Draw short braking steps
            # until the last few pixels, then return to the filmed pickup pose.
            target_facing = side * min(1.0, .72 + drive*.55, (self.walk_remaining + 12)/36)
        else:
            target_facing = side * min(1.0,drive*1.8,self.walk_remaining/48) if moving else 0.0
        turn_rate = (5.0 if pursuing else 3.5) * dt
        if not waiting_for_step:
            self.facing += max(-turn_rate,min(turn_rate,target_facing-self.facing))
        if not walking:
            self.stride = self.heading = self.facing = 0.0
        period = 3.65 if mode == "normal" else 4.5
        self.breath_phase = (self.breath_phase + dt / period) % 1.0
        # An easy inhale and a longer ease out, with no break across mode changes.
        phase = (self.breath_phase / 0.38 if self.breath_phase < 0.38 else
                 1 + (self.breath_phase - 0.38) / 0.62)
        breath = -cos(pi * phase)
        if mode == "quiet":
            breath *= 0.72
        elif mode == "reduced":
            breath *= 0.26
        return AmbientPose(breath, self.head_x if looking else 0.0, self.head_y if looking else 0.0,
                           self.stride,self.step_phase,self.heading,facing=self.facing,walking=walking,
                           travel_stride=self.stride if pursuing else None)

    def begin_chase(self, *, manual: bool = False) -> None:
        self.poke_at = None
        self.chase_side = 0
        self.last_pointer = None
        self.pointer_still_since = None
        self.manual_chase = manual
        self.returning_home = False

    def approach(self, now: float, cursor: Point, pet: Point, area: Rect,
                 width: int, height: int, offset: Point, scale: float) -> ChaseApproach:
        relative_x = cursor.x - pet.x - offset.x - 96 * scale
        hysteresis = 24 * scale
        if self.chase_side == 0 or relative_x * self.chase_side < -hysteresis:
            self.chase_side = 1 if relative_x >= 0 else -1
        paw = CHASE_PAW[self.chase_side]
        desired = Point(cursor.x - offset.x - round(paw.x * scale),
                        cursor.y - offset.y - round(paw.y * scale))
        target = area.clamp(desired, width + 2 * max(0, offset.x),
                            height + max(0, offset.x) + max(0, offset.y))
        reachable = area.contains(cursor) and distance(target, desired) <= 2.5 * scale
        if self.last_pointer is None or distance(self.last_pointer, cursor) > 3 * scale:
            self.last_pointer = cursor
            self.pointer_still_since = now
        assert self.pointer_still_since is not None
        return ChaseApproach(target, reachable, now - self.pointer_still_since >= 0.13)


def emotion_frame(mood: PetMood, inactivity: float, frame: int, *, gesture: bool = True) -> tuple[str, int]:
    if mood == PetMood.WAITING or mood == PetMood.CRYING and inactivity >= 186.0:
        entry = inactivity - 60.0
        if gesture and 1.05 <= entry < 1.47:
            return "waiting", 2
        return "waiting", 0 if 0 <= entry < 0.25 else 1
    if mood == PetMood.CRYING:
        age = inactivity - 180.0
        if age < 1.0:
            return "crying", min(3, max(0, int(age / 0.25)))
        if age < 1.4:
            return "crying", 4
        return "crying", 7
    if mood == PetMood.ANGRY:
        age = inactivity - 300.0
        return "angry", 1 if 0.26 <= age < 0.58 else 0
    if mood == PetMood.HAPPY:
        return "happy", 0
    return mood.value, frame
