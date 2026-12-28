"""Hand-timed ground play; one Pymunk body, shared floor, finite rounds."""

from enum import Enum
from math import sqrt

import pymunk

from lulu_pet.fetch_game import Bounds
from lulu_pet.gift_gesture import (
    GIFT_FPS, GIFT_JOIN_FRAMES, GIFT_LAST_FRAME, GIFT_TAKE_FRAMES, GIFT_TIMEOUT_SECONDS,
    GIFT_WAIT_SECONDS, GIFT_WAIT_START, gift_orange, gift_take_frame,
    gift_timeout_frame, gift_wait_pose,
)
from lulu_pet.ground_geometry import ORANGE_RADIUS, PASS_PUSH_TRAVEL, PUSH_START, ground_anchor
from lulu_pet.movement import Point, is_near


class GroundPhase(str, Enum):
    LOOK = "ground_look"
    REACH = "ground_reach"
    PUSH = "ground_push"
    ROLL = "ground_roll"
    FOLLOW = "ground_follow"
    WATCH = "ground_watch"
    WAIT = "ground_wait"
    BACK = "ground_back"
    CATCH = "ground_catch"
    ACKNOWLEDGE = "ground_acknowledge"
    STEADY = "ground_steady"
    RETIRE = "ground_retire"
    DONE = "done"


class GroundGame:
    fixed_step = 1 / 120
    pass_wait_seconds = 8

    def __init__(self, origin, area, now, scale=1.0, client_offset=Point(0, 0),
                 mode="roll", preferred_direction=1, steady=False):
        if mode not in {"roll", "pass", "gift"}:
            raise ValueError("Unknown ground game")
        self.mode, self.origin, self.area = mode, origin, area
        self.scale, self.client_offset = scale, client_offset
        self.last_pet = origin
        self.radius = ORANGE_RADIUS * scale
        self.floor = ground_anchor(origin, scale, client_offset).y
        self.roll_y = self.floor - self.radius
        self.lane_left, self.lane_right = area.x + 24 * scale, area.right - 24 * scale
        starts = {side: origin.x + client_offset.x + x * scale for side, x in
                  (PUSH_START if mode == "pass" else {-1: 16, 1: 180}).items()}
        rooms = {-1: starts[-1] - self.lane_left, 1: self.lane_right - starts[1]}
        preferred_direction = -1 if preferred_direction < 0 else 1
        self.direction = preferred_direction if rooms[preferred_direction] >= 100 * scale else max(rooms, key=rooms.get)
        if mode == "gift":
            self.direction = preferred_direction
        self.contact_x = max(self.lane_left, min(self.lane_right, starts[self.direction]))
        available = self.lane_right - self.contact_x if self.direction > 0 else self.contact_x - self.lane_left
        self.distance = max(0, min(180 * scale, available - 4 * scale))
        push_travel = PASS_PUSH_TRAVEL if mode == "pass" else 8 if self.direction > 0 else 16
        self.hand_travel = min(push_travel * scale, self.distance / 4)
        self.follow_distance = min(38 * scale, max(0, self.distance - 65 * scale))
        self.bounds = Bounds(round(self.lane_left - self.radius), round(area.y),
                             round(self.lane_right + self.radius), max(round(area.y + 64), self.floor))
        self.space = pymunk.Space()
        self.space.gravity = (0, 0)
        self.body = pymunk.Body(body_type=pymunk.Body.KINEMATIC)
        self.body.position = self.contact_x, self.roll_y
        self.shape = pymunk.Circle(self.body, self.radius)
        self.space.add(self.body, self.shape)
        self.phase = GroundPhase.REACH if mode == "gift" else GroundPhase.LOOK
        self.started_at = self.phase_at = self.last_at = now
        self.deadline = now + 45
        self.contact_at = None
        self.round_index = 0
        self.delivered = self.success = False
        self.accumulator = 0.0
        self.physics_steps = 0
        self.stop_x = self.contact_x
        self.deceleration = 150 * scale
        self.roll_deceleration = self.deceleration
        self.back_look_progress = 0.0
        self.back_duration = 0.0
        self.back_pose_age = 0.0
        self.retire_bent = False
        self.retire_snapshot = None
        self.steady_enabled = bool(steady)
        self.gift_taken_pose = 0
        if mode == "gift":
            self._position_gift(now, origin)
        self.steady_used = False
        self.steady_x = max(self.lane_left, min(self.lane_right,
                           origin.x + client_offset.x + (158 if self.direction > 0 else 53) * scale))
        if mode == "pass":
            self.steady_x = max(self.lane_left, min(self.lane_right,
                                self.contact_x - self.direction * 15 * scale))

    @property
    def active(self):
        return self.phase != GroundPhase.DONE

    @property
    def moving(self):
        return self.phase == GroundPhase.FOLLOW

    @property
    def target(self):
        if self.moving:
            return self.area.clamp(Point(round(self.origin.x + self.direction * self.follow_distance), self.origin.y),
                                   round(192 * self.scale), round(208 * self.scale))
        return self.origin

    @property
    def ball_position(self):
        return Point(round(self.body.position.x), round(self.body.position.y))

    @property
    def opacity(self):
        if self.mode == "gift":
            return float(self.active and not self.delivered)
        return max(0, 1 - (self.last_at - self.phase_at) / 0.55) if self.phase == GroundPhase.RETIRE else 1.0

    def _gift_frame(self, now):
        age = max(0, now - self.phase_at)
        elapsed = int(age * GIFT_FPS + 1e-6)
        if self.phase == GroundPhase.REACH:
            return min(GIFT_LAST_FRAME, elapsed)
        if self.phase == GroundPhase.WAIT:
            return GIFT_WAIT_START + gift_wait_pose(age)
        if self.phase == GroundPhase.BACK:
            if self.delivered:
                return gift_take_frame(self.gift_taken_pose, elapsed)
            return gift_timeout_frame(age)
        return 0

    def presentation(self, now):
        side = "right" if self.direction > 0 else "left"
        if self.mode == "gift":
            return "ground-gift-" + side, self._gift_frame(now) / GIFT_FPS
        prefix = "ground-" + side + "-"
        age = max(0, now - self.phase_at)
        if self.mode == "pass":
            return self._pass_presentation(side, age)
        if self.phase == GroundPhase.LOOK:
            return prefix + "look", min(age, 17 / 30)
        if self.phase == GroundPhase.REACH:
            return prefix + "reach", min(age, 23 / 30)
        if self.phase == GroundPhase.PUSH:
            return prefix + "push", min(age, 11 / 30)
        if self.phase == GroundPhase.ROLL:
            return prefix + "rise", min(age, 23 / 30)
        if self.phase == GroundPhase.WATCH:
            return prefix + "look", min(age, 17 / 30)
        if self.phase == GroundPhase.WAIT:
            if age < 0.6:
                return prefix + "look", min(age, 17 / 30)
            cycle = (age - 0.6) % 3.8
            if cycle < 0.9:
                progress = 1
            elif cycle < 1.5:
                progress = 1 - (cycle - 0.9) / 0.6
            elif cycle < 2.2:
                progress = 0
            elif cycle < 2.8:
                progress = (cycle - 2.2) / 0.6
            else:
                progress = 1
            return prefix + "look", progress * 17 / 30
        if self.phase == GroundPhase.BACK:
            remaining = max(0, 0.6 - self.back_look_progress)
            if age < remaining:
                return prefix + "look", min(self.back_look_progress + age, 17 / 30)
            return prefix + "reach", min(age - remaining, 23 / 30)
        if self.phase == GroundPhase.CATCH:
            return prefix + "reach", 23 / 30
        if self.phase == GroundPhase.STEADY:
            return prefix + "steady", min(age, 47 / 30)
        if self.phase == GroundPhase.ACKNOWLEDGE:
            if age < 0.8:
                return prefix + "reach", (1 - age / 0.8) * 23 / 30
            if age < 1.4:
                return prefix + "look", max(0, (1 - (age - 0.8) / 0.6) * 17 / 30)
            if age < 1.75:
                return prefix + "look", 0
            if age < 2.35:
                return prefix + "look", min(17 / 30, (age - 1.75) / 0.6 * 17 / 30)
            return prefix + "reach", min(23 / 30, (age - 2.35) / 0.8 * 23 / 30)
        if self.phase == GroundPhase.RETIRE and self.retire_snapshot is not None:
            name, position = self.retire_snapshot
            t = min(1, age / 0.55)
            if name.endswith("steady"):
                remaining = 47 / 30 - position
                elapsed = t * (remaining + 0.8)
                return ((name, position + elapsed) if elapsed < remaining else
                        (prefix + "stow", min(23 / 30, elapsed - remaining)))
            if name.endswith("reach"):
                total = position + 17 / 30
                remaining = total * (1 - t)
                return ((name, remaining - 17 / 30) if remaining > 17 / 30 else
                        (prefix + "look", remaining))
            return name, position * (1 - t)
        if self.phase == GroundPhase.RETIRE and self.retire_bent:
            return prefix + "stow", min(age * 0.8 / 0.55, 23 / 30)
        if self.phase == GroundPhase.RETIRE:
            return prefix + "look", max(0, (1 - age / 0.55) * 17 / 30)
        return None

    def _pass_presentation(self, side, age):
        prefix = f"ground-pass-{side}-"
        phases = {
            GroundPhase.LOOK: ("look", 26), GroundPhase.REACH: ("reach", 21),
            GroundPhase.PUSH: ("push", 17), GroundPhase.ROLL: ("rise", 26),
            GroundPhase.CATCH: ("catch", 5), GroundPhase.STEADY: ("steady", 47),
            GroundPhase.ACKNOWLEDGE: ("ack", 39),
        }
        if self.phase in phases:
            action, last = phases[self.phase]
            return prefix + action, min(age, last / 30)
        if self.phase == GroundPhase.WAIT:
            return prefix + "wait", age % (54 / 30)
        if self.phase == GroundPhase.BACK:
            if age < self.back_look_progress:
                cycle = 54 / 30
                drift = (self.back_pose_age + cycle / 2) % cycle - cycle / 2
                if age == 0:
                    return prefix + "wait", self.back_pose_age
                return prefix + "wait", (drift * (1 - age / self.back_look_progress)) % cycle
            progress = (age - self.back_look_progress) / max(.01, self.back_duration - self.back_look_progress)
            return prefix + "receive", min(1, progress) * 33 / 30
        if self.phase == GroundPhase.RETIRE and self.retire_snapshot is not None:
            name, start = self.retire_snapshot
            if name.endswith("-ack"):
                return (name, start + age) if start + age < 39 / 30 else (prefix + "stow", age + start - 39 / 30)
            if name.endswith("-steady"):
                return (name, start + age) if start + age < 47 / 30 else (prefix + "stow", age + start - 47 / 30)
        if self.phase == GroundPhase.RETIRE:
            return prefix + ("stow" if self.retire_bent else "retire"), min(age, 16 / 30)
        return None

    def _enter(self, phase, now):
        self.phase, self.phase_at = phase, now
        if phase == GroundPhase.PUSH:
            self.contact_at = now
        if phase == GroundPhase.RETIRE:
            self.body.velocity = (0, 0)

    def _position(self, x):
        x = max(self.lane_left, min(self.lane_right, x))
        delta = x - self.body.position.x
        self.body.position = x, self.roll_y
        self.body.angle += delta / self.radius

    def _launch(self, target, minimum_duration=0):
        self.stop_x = max(self.lane_left, min(self.lane_right, target))
        distance = self.stop_x - self.body.position.x
        self.roll_deceleration = (min(self.deceleration, 2 * abs(distance) / minimum_duration ** 2)
                                  if minimum_duration and distance else self.deceleration)
        speed = sqrt(2 * self.roll_deceleration * abs(distance))
        self.body.velocity = (speed if distance > 0 else -speed), 0
        self.accumulator = 0

    def _physics(self, dt):
        self.accumulator += dt
        while self.accumulator + 1e-9 >= self.fixed_step:
            before = self.body.position.x
            velocity = self.body.velocity.x
            speed = max(0, abs(velocity) - self.roll_deceleration * self.fixed_step)
            sign = 1 if velocity >= 0 else -1
            self.body.velocity = sign * (abs(velocity) + speed) / 2, 0
            self.space.step(self.fixed_step)
            after = self.body.position.x
            if sign * (after - self.stop_x) >= 0 or speed < 0.5 * self.scale:
                after, speed = self.stop_x, 0
            self.body.position = before, self.roll_y
            self._position(after)
            self.body.velocity = sign * speed, 0
            self.accumulator -= self.fixed_step
            self.physics_steps += 1

    def tap(self, now):
        if self.phase != GroundPhase.WAIT:
            return
        if self.mode == "gift":
            # The orange is available until the presentation tick actually
            # replaces this visible waiting pose with the timeout return.
            self.gift_taken_pose = self._gift_frame(self.last_at) - GIFT_WAIT_START
            self.round_index = 1
            self.delivered = self.success = True
            self.last_at = now
            self._enter(GroundPhase.BACK, now)
        elif now >= self.deadline or now-self.phase_at >= self.pass_wait_seconds:
            # Input can beat the timer callback at the end of the wait.
            self.last_at = now
            self._enter(GroundPhase.RETIRE, now)
        else:
            pose_age = self.presentation(now)[1]
            self._launch(self.contact_x, minimum_duration=1.5)
            if self.mode == "pass":
                # Join the next crossing of the waiting pose before reaching.
                # The ball and paw reach the receiving point at the same time.
                self.back_pose_age = pose_age
                self.back_look_progress = .16
                self.back_duration = abs(self.body.velocity.x) / self.roll_deceleration
            else:
                self.back_look_progress = pose_age
            self.last_at = now
            self._enter(GroundPhase.BACK, now)

    def advance(self, now, pet):
        if not self.active:
            return
        dt = min(0.1, max(0, now - self.last_at))
        self.last_at, self.last_pet = now, pet
        if self.mode == "gift":
            self._advance_gift(now, pet)
            return
        if now >= self.deadline and self.phase != GroundPhase.RETIRE:
            if self.phase in {GroundPhase.ACKNOWLEDGE, GroundPhase.STEADY}:
                self.retire_snapshot = self.presentation(now)
            self.retire_bent = self.phase in {GroundPhase.REACH, GroundPhase.PUSH, GroundPhase.CATCH, GroundPhase.BACK}
            self._enter(GroundPhase.RETIRE, now)
        age = now - self.phase_at
        look_time, reach_time, push_time = (27 / 30, 22 / 30, 18 / 30) if self.mode == "pass" else (.6, .8, .4)
        if self.phase == GroundPhase.LOOK and age >= look_time - 1e-8:
            self._enter(GroundPhase.REACH, now)
        elif self.phase == GroundPhase.REACH and age >= reach_time - 1e-8:
            self._enter(GroundPhase.PUSH, now)
        elif self.phase == GroundPhase.PUSH:
            t = min(1, age / (push_time - 1 / 30 if self.mode == "pass" else push_time))
            progress = t if self.mode == "pass" else t * t * (3 - 2 * t)
            self._position(self.contact_x + self.direction * self.hand_travel * progress)
            if age >= push_time - 1e-8:
                self._launch(self.contact_x + self.direction * self.distance)
                self._enter(GroundPhase.ROLL, now)
        elif self.phase in {GroundPhase.ROLL, GroundPhase.FOLLOW, GroundPhase.BACK}:
            self._physics(dt)
            if self.phase == GroundPhase.BACK:
                if abs(self.body.velocity.x) < 0.01:
                    self._enter(GroundPhase.CATCH, now)
            elif self.mode == "roll":
                if self.phase == GroundPhase.ROLL and age >= 0.8:
                    self._enter(GroundPhase.FOLLOW, now)
                elif self.phase == GroundPhase.FOLLOW and abs(self.body.velocity.x) < 0.01 and is_near(pet, self.target, 3):
                    self._enter(GroundPhase.WATCH, now)
            elif age >= 0.8 and abs(self.body.velocity.x) < 0.01:
                self._enter(GroundPhase.WAIT, now)
        elif self.phase == GroundPhase.CATCH and age >= (6 / 30 if self.mode == "pass" else .35):
            self.round_index += 1
            self.delivered = self.success = True
            if self.round_index >= 3 or now + 6 >= self.deadline:
                self.retire_bent = True
                self._enter(GroundPhase.RETIRE, now)
            else:
                if self.steady_enabled and not self.steady_used:
                    self.steady_used = True
                    self._enter(GroundPhase.STEADY, now)
                else:
                    self._enter(GroundPhase.ACKNOWLEDGE, now)
        elif self.phase == GroundPhase.STEADY:
            fraction = min(3, age / (1.6 / 3))
            amount = fraction if fraction < 1 else 1 if fraction < 2 else 3 - fraction
            amount = amount * amount * (3 - 2 * amount)
            self._position(self.contact_x + (self.steady_x - self.contact_x) * amount)
            if age >= 1.6 - 1e-8:
                self._position(self.contact_x)
                self._enter(GroundPhase.ACKNOWLEDGE, now)
        elif self.phase == GroundPhase.ACKNOWLEDGE and age >= (40 / 30 if self.mode == "pass" else 3.15):
            self._enter(GroundPhase.PUSH, now)
        elif self.phase == GroundPhase.WATCH and age >= 1.4:
            self.round_index = 1
            self.delivered = self.success = True
            self._enter(GroundPhase.RETIRE, now)
        elif self.phase == GroundPhase.WAIT and age >= self.pass_wait_seconds:
            self._enter(GroundPhase.RETIRE, now)
        elif self.phase == GroundPhase.RETIRE and age >= 0.55:
            self._enter(GroundPhase.DONE, now)

    def _advance_gift(self, now, pet):
        age = now - self.phase_at
        stroke = (GIFT_LAST_FRAME + 1) / GIFT_FPS
        if self.phase == GroundPhase.REACH and age >= stroke - 1e-8:
            self._enter(GroundPhase.WAIT, self.phase_at + stroke)
        elif self.phase == GroundPhase.WAIT and age >= GIFT_WAIT_SECONDS - 1e-8:
            self._enter(GroundPhase.BACK, self.phase_at + GIFT_WAIT_SECONDS)
        elif self.phase == GroundPhase.BACK:
            duration = ((1 + GIFT_JOIN_FRAMES + GIFT_TAKE_FRAMES) / GIFT_FPS
                        if self.delivered else GIFT_TIMEOUT_SECONDS)
            if age >= duration - 1e-8:
                self._enter(GroundPhase.DONE, now)
        self._position_gift(now, pet)

    def _position_gift(self, now, pet):
        center = gift_orange(self.direction, self._gift_frame(now))
        self.body.position = (pet.x + self.client_offset.x + center.x * self.scale,
                              pet.y + self.client_offset.y + center.y * self.scale)

    def shift_clock(self, delta):
        self.started_at += delta
        self.phase_at += delta
        self.last_at += delta
        self.deadline += delta
        if self.contact_at is not None:
            self.contact_at += delta

    def cancel(self):
        self.body.velocity = (0, 0)
        self.phase = GroundPhase.DONE
