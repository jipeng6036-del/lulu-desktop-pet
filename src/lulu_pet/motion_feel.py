"""Presentation-only motion. Window position always stays directly under the hand."""

from collections import deque
from dataclasses import dataclass, replace
from math import exp, hypot, pi, sin

from lulu_pet.touch_nuzzle_track import LEFT_NUZZLE, RIGHT_NUZZLE


def spring(value: float, velocity: float, target: float, dt: float, speed: float) -> tuple[float, float]:
    offset = value - target
    impulse = velocity + speed * offset
    decay = exp(-speed * dt)
    return target + (offset + impulse * dt) * decay, (velocity - speed * impulse * dt) * decay


@dataclass(frozen=True)
class MotionStyle:
    lift: float = 0.0
    sway: float = 0.0
    squash: float = 0.0
    stride: float = 0.0
    phase: float = 0.0
    lean: float = 0.0
    kick: float = 0.0
    kick_direction: int = 1
    grip: tuple[float, float] | None = None


@dataclass(frozen=True)
class LiveTouchPose:
    relax: float = 0.0
    x: float = 0.0
    y: float = 0.0
    film_frame: int = -1
    film_weight: float = 0.0


@dataclass
class TouchRelease:
    start: float
    duration: float
    pose: LiveTouchPose
    nuzzle: bool
    contact: LiveTouchPose
    lead: float


class LiveTouch:
    """One continuous work-mode face pose, independent of window movement."""

    LIFT_BLEND = 0.16

    def __init__(self):
        self.pose = LiveTouchPose()
        self.contact = None
        self.last_at = 0.0
        self.velocity = (0.0, 0.0, 0.0)
        self.target = (0.0, 0.0)
        self.outro = None
        self.lift_started_at = None
        self.short_landing = False
        self.film_take = False
        self.film_handoff = None

    def _interrupt_film(self, now):
        self.film_take = False
        if self.pose.film_weight > 0:
            self.film_handoff = (now, self.pose.film_frame, self.pose.film_weight)

    def begin(self, now, x, y):
        fresh = self.contact is None and self.outro is None
        self._interrupt_film(now)
        self.contact = (x, y)
        self.last_at = now
        self.outro = None
        self.lift_started_at = None
        self.short_landing = False
        if fresh:
            # The first contact keeps the current eyelids and applies a small
            # pressure cue; the existing spring closes them over subsequent frames.
            self.pose = LiveTouchPose(relax=0.02, y=0.22)
            self.velocity = (0.0, 0.0, 0.0)
        self.move(x, y)

    def move(self, x, y):
        if self.contact is not None:
            dx, dy = x - self.contact[0], y - self.contact[1]
            self.target = (max(-4.5, min(4.5, (x - 96) * 0.025 + dx * 0.34)),
                           max(-2.4, min(3.2, 1.0 + dy * 0.24)))

    def end(self, now, duration, *, nuzzle=False, lifted=False, gemini=False, nuzzle_lead=0.0):
        if self.contact is None and self.outro is None:
            return
        self._interrupt_film(now)
        pose = self.pose
        if nuzzle_lead:
            # A long hold may have been spent waking up. Close the eyes
            # from the last visible pose before playing the full nuzzle.
            pose = LiveTouchPose(relax=.96, x=self.target[0], y=self.target[1])
        self.film_take = (gemini and nuzzle and pose.x >= -0.12 and pose.relax >= 0.65
                          and self.film_handoff is None)
        self.contact = None
        self.outro = TouchRelease(now, duration, pose, nuzzle, self.pose, nuzzle_lead)
        self.lift_started_at = now if lifted else None
        self.velocity = (0.0, 0.0, 0.0)

    def sample(self, now):
        film_frame, film_weight = -1, 0.0
        if self.contact is not None:
            dt = max(0, min(0.1, now - self.last_at))
            self.last_at = now
            targets = (0.96, *self.target)
            values = (self.pose.relax, self.pose.x, self.pose.y)
            pairs = [spring(value, velocity, target, dt, speed) for value, velocity, target, speed
                     in zip(values, self.velocity, targets, (9, 30, 26))]
            self.velocity = tuple(pair[1] for pair in pairs)
            self.pose = LiveTouchPose(*(pair[0] for pair in pairs))
        elif self.outro is not None:
            release = self.outro
            start, duration, pose = release.start, release.duration, release.pose
            contact, lead = release.contact, release.lead
            if lead and now < start + lead:
                t = max(0., (now-start)/lead)
                t = t*t*(3-2*t)
                self.pose = LiveTouchPose(contact.relax + t*(pose.relax-contact.relax),
                                          contact.x + t*(pose.x-contact.x),
                                          contact.y + t*(pose.y-contact.y))
                return self.pose
            start += lead
            if now >= start + duration:
                self.outro = None
                self.film_take = False
                self.film_handoff = None
                self.pose = LiveTouchPose()
                return None
            progress = max(0.0, (now - start) / duration)
            remaining = 1 - progress * progress * (3 - 2 * progress)
            direction = -1 if pose.x < -0.12 else 1
            if release.nuzzle:
                # Mirror the cheek displacement only. The clip, feet and pouch
                # keep their orientation as the hand changes sides.
                track = RIGHT_NUZZLE if direction == 1 else LEFT_NUZZLE
                cursor = progress * (len(track) - 1)
                index = min(len(track) - 2, int(cursor))
                fraction = cursor - index
                left, right = track[index:index + 2]
                beat = left + (right - left) * fraction
                opening = max(0.0, (progress - 0.28) / 0.72)
                relax = pose.relax * (1 - opening * opening * (3 - 2 * opening))
                shift = (3.6 if direction == 1 else -2.4) * beat
                if self.film_take:
                    film_frame = min(44, round(progress * 44))
                    film_weight = max(0.0, min(1.0, progress / .13, (1-progress) / .15))
                    shift *= 1-film_weight
            else:
                beat = 0.0
                relax = pose.relax * remaining
                shift = 0.0
            self.pose = LiveTouchPose(relax,
                                      pose.x * remaining + shift,
                                      pose.y * remaining + 0.6 * beat)
        else:
            return None
        if self.film_handoff is not None:
            start, film_frame, initial = self.film_handoff
            film_weight = initial * max(0.0, 1-(now-start)/self.LIFT_BLEND)
            if film_weight <= 0:
                self.film_handoff = None
        if film_weight > 0:
            self.pose = replace(self.pose, film_frame=film_frame, film_weight=film_weight)
        return self.pose

    def shift_clock(self, delta):
        self.last_at += delta
        if self.outro is not None:
            self.outro.start += delta
        if self.lift_started_at is not None:
            self.lift_started_at += delta
        if self.film_handoff is not None:
            start, frame, weight = self.film_handoff
            self.film_handoff = start + delta, frame, weight

    def clear(self):
        self.__init__()


class TouchFeel:
    """Canonical-pixel touch tracking; never changes the desktop window position."""

    def __init__(self, now: float) -> None:
        self.last_at = now
        self.pointer = None
        self.offset = self.velocity = self.target = 0.0
        self.released_at = None
        self.hold_seconds = 0.0
        self.direction = 0
        self.reversals = []

    def begin(self, now: float, x: float, y: float) -> None:
        self.pointer = (now, x, y)
        self.target = max(-1.0, min(1.0, (x - 96) / 55)) * 3.0
        self.released_at = None
        self.direction = 0
        self.reversals = []

    def move(self, now: float, x: float, y: float) -> bool:
        if self.pointer is None:
            return False
        before, px, py = self.pointer
        self.pointer = (now, x, y)
        self.target = max(-1.0, min(1.0, (x - 96) / 55)) * 3.0
        dt, dx = now - before, x - px
        if dt <= 0 or abs(dx) < 3:
            return False
        direction = 1 if dx > 0 else -1
        self.reversals = [stamp for stamp in self.reversals if now - stamp <= 0.65]
        if direction != self.direction and self.direction and abs(dx) / dt >= 120:
            self.reversals.append(now)
        self.direction = direction
        return len(self.reversals) >= 3

    def end(self, now: float, wait: bool = True) -> None:
        self.pointer = None
        self.released_at = now
        self.hold_seconds = 0.25 if wait else 0.0
        self.reversals = []

    def shift_clock(self, delta: float) -> None:
        self.last_at += delta
        if self.pointer is not None:
            stamp, x, y = self.pointer
            self.pointer = (stamp + delta, x, y)
        if self.released_at is not None:
            self.released_at += delta
        self.reversals = [stamp + delta for stamp in self.reversals]

    def sample(self, now: float, allowed: bool) -> float:
        dt = max(0.0, min(0.1, now - self.last_at))
        self.last_at = now
        if not allowed:
            self.end(now, wait=False)
            self.offset = self.velocity = self.target = 0.0
            return 0.0
        waiting = self.released_at is not None and now - self.released_at < self.hold_seconds
        target = self.target if self.pointer is not None or waiting else 0.0
        self.offset, self.velocity = spring(self.offset, self.velocity, target, dt, 18)
        return self.offset


class MotionFeel:
    def __init__(self, now: float) -> None:
        self.last_at = now
        self.lift = self.lift_velocity = 0.0
        self.sway = self.sway_velocity = self.sway_target = 0.0
        self.pointer: tuple[float, float, float] | None = None
        self._hand_path = deque()
        self.grip: tuple[float, float] | None = None
        self.position: tuple[float, float] | None = None
        self.drop_at: float | None = None
        self.phase = self.stride = self.lean = 0.0
        self.press_depth = self.press_velocity = 0.0
        self.body_release_at: float | None = None

    def release_body_press(self, now: float) -> None:
        self.body_release_at = now

    def cancel_body_release(self) -> None:
        self.body_release_at = None
        self.press_depth = self.press_velocity = 0.0

    def begin_hand(self, now: float, x: float, y: float, grip: tuple[float, float]) -> None:
        self.body_release_at = None
        self._hand_path.clear()
        self.pointer = now, x, y
        self.sway_target = 0.0
        self.grip = grip

    def move_hand(self, now: float, x: float, y: float) -> None:
        if self.pointer is not None:
            previous_at, px, _ = self.pointer
            # Keep a time span, not just the last mouse report. A faster
            # input device gives smaller deltas for the same hand speed.
            path = self._hand_path
            if not path or previous_at - path[-1][0] >= .001 - 1e-9:
                path.append((previous_at, px))
            while len(path) > 1 and now - path[1][0] >= .016 - 1e-9:
                path.popleft()
            start, anchor = path[0]
            speed = (x-anchor) / max(.016, now-start)
            self.sway_target = max(-.075, min(.075, -speed*.0001))
        self.pointer = now, x, y

    def drop(self, now: float, position: tuple[float, float] | None = None) -> None:
        self.drop_at = now
        self.pointer = None
        self._hand_path.clear()
        self.grip = None
        self.sway_target = 0.0
        if position is not None:
            self.position = position
            self.stride = self.lean = 0.0

    def shift_clock(self, delta: float) -> None:
        self.last_at += delta
        if self.drop_at is not None:
            self.drop_at += delta
        if self.body_release_at is not None:
            self.body_release_at += delta
        if self.pointer is not None:
            t, x, y = self.pointer
            self.pointer = t + delta, x, y
            self._hand_path = deque((at+delta, px) for at, px in self._hand_path)

    def sample(self, now: float, held: bool, position: tuple[float, float], pressed: bool = False) -> MotionStyle:
        dt = max(0.0, min(0.1, now - self.last_at))
        self.last_at = now
        self.press_depth, self.press_velocity = spring(self.press_depth, self.press_velocity,
                                                       .014 if pressed and not held else 0, dt, 35)
        self.lift, self.lift_velocity = spring(self.lift, self.lift_velocity, float(held), dt, 20)
        target = self.sway_target if held and self.pointer and now - self.pointer[0] < 0.09 else 0.0
        self.sway, self.sway_velocity = spring(self.sway, self.sway_velocity, target, dt, 15)
        dx, dy = (0.0, 0.0) if self.position is None else (position[0] - self.position[0], position[1] - self.position[1])
        self.position = position
        distance = hypot(dx, dy) if not held else 0.0
        moving = dt > 0 and 0.05 < distance < 60
        self.phase += min(12, distance) / 30 * pi if moving else 0.0
        blend = 1 - exp(-dt * 14)
        self.stride += ((min(1.0, distance / max(1, dt * 100)) if moving else 0.0) - self.stride) * blend
        self.lean += ((max(-1.0, min(1.0, dx / max(1, dt * 190))) if moving else 0.0) - self.lean) * blend
        age = now - self.drop_at if self.drop_at is not None else 10.0
        squash = 0.0 if held or not 0 <= age < 0.85 else sin(age * 17) * exp(-age * 6) * 0.045
        if self.body_release_at is not None:
            released = now - self.body_release_at
            if released >= 0.22:
                self.body_release_at = None
            elif not held and released >= 0:
                # A small elastic release stays under the same planted pose,
                # including the first frames of a second press's reaction.
                rebound = released / 0.045
                tail = min(1.0, (0.22 - released) / 0.09)
                squash -= 0.021 * rebound * exp(1 - rebound) * tail * tail * (3 - 2 * tail)
        return MotionStyle(self.lift, self.sway, squash+self.press_depth, self.stride, self.phase, self.lean,
                           grip=self.grip if held else None)
