"""Bounded orange games with fixed-step flight and ground rolls, independent of Tk."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import ceil, hypot, sqrt
import random

import pymunk

from lulu_pet.movement import Motion, Point, WALK_SPEED, distance, ease_toward, is_near
from lulu_pet.displays import Rect
from lulu_pet.ground_geometry import GROUND_Y, ORANGE_RADIUS, PUSH_START, ROLL_PUSH_TRAVEL
from lulu_pet.minigames import BasketGame


BALL_RADIUS = 14
# Color-keyed orange artwork reaches up to 20 canonical pixels from the center.
BALL_VISIBLE_RADIUS = 20
WAIT_SECONDS = 24
HOLD_SECONDS = 60
PICKUP_BRAKE_SECONDS = .14
MAX_RECOVERY_SECONDS = 45
MAX_RUN_SPEED = 1000.0
TRAVEL_MARGIN = 1.5
ROLL_DECELERATION = 210
ROLL_HANDOFF_SECONDS = 8
ROLL_RELEASE_SECONDS = 15 / 30  # Last frame of the empty-paws handoff.
HANDOFF_SECONDS = 3.
REACH_WINDOW = .6
REACH_DWELL = .12
REACH_GRACE = .8


@dataclass
class Handoff:
    """One bounded chance to take a returned orange, in offer time."""

    outside: bool = False
    entered_at: float | None = None
    confirmed: bool = False

    def waiting(self, age: float, over: bool | None) -> bool:
        if age >= HANDOFF_SECONDS + REACH_GRACE:
            return False
        if self.confirmed:
            return True
        if not over:
            # No sample is not evidence that the pointer moved in.
            self.outside = over is False
            self.entered_at = None
        elif self.outside:
            self.outside = False
            if HANDOFF_SECONDS - REACH_WINDOW <= age < HANDOFF_SECONDS:
                self.entered_at = age
        if age < HANDOFF_SECONDS:
            return True
        if self.entered_at is None:
            return False
        # A last-instant arrival can finish the dwell across the deadline.
        # Leaving before that ends the offer on the very next sample.
        self.confirmed = age - self.entered_at >= REACH_DWELL
        return True


@dataclass(frozen=True)
class Bounds:
    left: int
    top: int
    right: int
    bottom: int

    def __post_init__(self) -> None:
        if self.right - self.left < 64 or self.bottom - self.top < 64:
            raise ValueError("Play area is too small")

    def clamp(self, point: Point, radius: float = BALL_RADIUS) -> Point:
        margin = ceil(radius)
        return Point(max(self.left + margin, min(point.x, self.right - margin)),
                     max(self.top + margin, min(point.y, self.bottom - margin)))

    def contains(self, point: Point, radius: float = BALL_RADIUS, tolerance: float = 0) -> bool:
        return (self.left + radius - tolerance <= point.x <= self.right - radius + tolerance
                and self.top + radius - tolerance <= point.y <= self.bottom - radius + tolerance)

    @classmethod
    def around_pet(cls, origin: Point, screen_width: int, screen_height: int) -> Bounds:
        return cls(max(82, origin.x - 300), max(20, origin.y - 220),
                   min(screen_width - 82, origin.x + 492),
                   min(screen_height - 80, origin.y + 230))

    @classmethod
    def on_display(cls, origin: Point, area: Rect, scale: float) -> Bounds:
        return cls(round(max(area.x+82*scale,origin.x-380*scale)),
                   round(max(area.y+20*scale,origin.y-220*scale)),
                   round(min(area.right-82*scale,origin.x+572*scale)),
                   round(min(area.bottom-8*scale,origin.y+230*scale)))

    @classmethod
    def for_work_area(cls, area: Rect, scale: float) -> Bounds:
        # The collision radius still determines the bounce. Pad the walls just
        # enough for the visible pixels beyond that radius and integer rounding.
        padding = min(ceil((BALL_VISIBLE_RADIUS - BALL_RADIUS) * scale) + 1,
                      max(0, (min(area.width, area.height) - 64) // 2))
        return cls(area.x + padding, area.y + padding, area.right - padding, area.bottom - padding)


class FetchPhase(str, Enum):
    OFFER = "offer"
    READY = "ready"
    ROLL_LOOK = "roll_look"
    ROLL_REACH = "roll_reach"
    ROLL_PUSH = "roll_push"
    DRAGGING = "dragging"
    FLIGHT = "flight"
    INSPECT = "inspect"
    CHASE = "chase"
    EDGE_ROLL = "edge_roll"
    PICKUP = "pickup"
    FUMBLE = "fumble"
    CARRY = "carry"
    DELIVER = "deliver"
    DONE = "done"


@dataclass(frozen=True)
class _HeldBall:
    phase: FetchPhase
    age: float
    position: tuple[float, float]
    velocity: tuple[float, float]
    angle: float
    angular_velocity: float
    lowering: tuple[float, float] | None


def choose_variant(previous: str, allow_flair: bool = True) -> str:
    if not allow_flair:
        return "plain"
    choices = ["plain"] * 5 + [name for name in ("inspect", "inspect", "fumble") if name != previous]
    return random.choice(choices)


class FetchGame:
    radius = BALL_RADIUS
    fixed_step = 1 / 120

    @staticmethod
    def window_size(scale: float, client_offset: Point) -> tuple[int, int]:
        border = max(0, client_offset.x)
        return (round(192*scale) + 2*border, round(208*scale) + max(0, client_offset.y) + border)

    def __init__(self, origin: Point, bounds: Bounds, now: float, offered: bool = False,
                 client_offset: Point = Point(0, 0), variant: str = "plain", scale: float = 1.0,
                 pet_area: Rect | None = None, mode: str = "fetch", *, basket: BasketGame | None = None,
                 recovery=None, roll_direction: int = 1, offered_from: Point | None = None) -> None:
        if mode not in {"fetch", "roll"}:
            raise ValueError("Unknown orange game mode")
        if variant not in {"plain", "inspect", "fumble"}:
            raise ValueError("Unknown fetch variation")
        self.variant = variant
        self.basket = basket
        self.recovery = recovery
        self.pickup_offset = (0.0,0.0)
        self.settled_at = None
        self.mode = mode
        self.scale=scale
        self.radius = (ORANGE_RADIUS if mode == "roll" else BALL_RADIUS) * scale
        self.pet_area=pet_area
        self.free_range = mode == "fetch" and pet_area is not None
        self.flair_used = False
        self.client_offset = client_offset
        self.pet_size = self.window_size(scale, client_offset)
        # The work area may have shrunk since the last placement. Use one
        # reachable home for the launch, ground contact and return trip.
        if pet_area is not None:
            origin = pet_area.clamp(origin, *self.pet_size)
        self.origin = self.return_from = origin
        # The canvas has unused pixels below the feet. At the bottom edge,
        # advance the character inside the window while keeping the HWND on screen.
        self.canvas_gutter=round(16*scale) if recovery is not None and pet_area and mode != "roll" else 0
        self.pickup_height = 169 if self.free_range else 173
        if recovery is not None:
            self.pickup_height = recovery["pickup"][0][1]
        self.walk_speed = WALK_SPEED * scale
        self.travel_speed = self.walk_speed
        self.bounds = bounds
        self.round_index = 0
        self.handoff = Handoff()
        self.relay_offer_age: float | None = None
        self.drag_start = Point(0, 0)
        self.tracking_at = now if mode == "fetch" else None
        self.roll_lower_from = None
        self._held_ball: _HeldBall | None = None
        self.drag_origin = Point(0, 0)
        self.drag_distance = 0.0
        self.started_at = now
        self.flight_at = now
        self.phase_at = now
        self.last_at = now
        self.deadline = now + WAIT_SECONDS
        self.hold_deadline: float | None = None
        self.basket_aim = False
        self.phase = FetchPhase.READY if offered else FetchPhase.OFFER
        self.delivered = False
        self.success = False
        self.last_pet = origin
        self.pickup_start = Point(0, 0)
        self.edge_target = Point(0, 0)
        self.edge_duration = 0.0
        self.drag_offset = Point(0, 0)
        self.samples: list[tuple[float, Point]] = []
        self.accumulator = 0.0
        self.physics_steps = 0
        self.space = pymunk.Space()
        self.space.gravity = (0, 900*scale)
        self.space.damping = 0.65
        self.space.sleep_time_threshold = 0.4
        self.body = pymunk.Body(1, pymunk.moment_for_circle(1, 0, self.radius))
        offer_track = recovery.get("offer") if recovery else None
        hand_x, hand_y = offer_track[-1] if offer_track else (96, 130)
        initial = self.bounds.clamp(offered_from or Point(round(origin.x + client_offset.x + hand_x * scale),
                                                          round(origin.y + client_offset.y + hand_y * scale)), self.radius)
        if mode == "roll":
            initial = self._setup_roll(roll_direction)
        self.initial_ball = initial
        self.body.position = initial.x, initial.y
        self.shape = pymunk.Circle(self.body, self.radius)
        self.shape.elasticity = 0.55
        self.shape.friction = 0.9
        self.space.add(self.body, self.shape)
        corners = [(bounds.left, bounds.top), (bounds.right, bounds.top),
                   (bounds.right, bounds.bottom), (bounds.left, bounds.bottom)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            wall = pymunk.Segment(self.space.static_body, a, b, 0)
            wall.elasticity = 0.55
            wall.friction = 0.9
            self.space.add(wall)

    def _setup_roll(self, direction: int) -> Point:
        actor_x = self.origin.x + self.client_offset.x
        self.roll_y = round(self.origin.y + self.client_offset.y + GROUND_Y * self.scale - self.radius)
        self.roll_paw_x = self.recovery["pickup"][0][0] if self.recovery else 96
        left, right = self.bounds.left + ceil(self.radius), self.bounds.right - ceil(self.radius)
        if self.pet_area is not None:
            paw_offset = self.client_offset.x + round(self.roll_paw_x * self.scale)
            # Keep the planted pickup pose inside the display at both ends.
            left = max(left, self.pet_area.x + paw_offset)
            right = min(right, self.pet_area.right - self.pet_size[0] + paw_offset)
        self.roll_left, self.roll_right = left, max(left, right)
        starts = {side: round(actor_x + x * self.scale) for side, x in PUSH_START.items()}
        room = {-1: starts[-1] - self.roll_left, 1: self.roll_right - starts[1]}
        for side, start in starts.items():
            if not self.roll_left <= start <= self.roll_right:
                room[side] = -1
        direction = -1 if direction < 0 else 1
        self.roll_direction = direction if room[direction] >= 100 * self.scale else max(room, key=room.get)
        self.roll_start = starts[self.roll_direction]
        self.roll_distance = min(180 * self.scale, room[self.roll_direction])
        self.roll_auto = False
        if self.roll_distance >= 20 * self.scale:
            self.phase = FetchPhase.ROLL_LOOK
            return Point(self.roll_start, self.roll_y)
        self.phase = FetchPhase.READY
        return Point(self._clamp_roll_x(round(actor_x + self.roll_paw_x * self.scale)), self.roll_y)

    def _clamp_roll_x(self, x):
        return max(self.roll_left, min(self.roll_right, x))

    def roll_presentation(self):
        timing = {FetchPhase.ROLL_LOOK: ("look", 11), FetchPhase.ROLL_REACH: ("reach", 15),
                  FetchPhase.ROLL_PUSH: ("push", 9), FetchPhase.FLIGHT: ("rise", 19)}
        if self.phase not in timing or (self.phase == FetchPhase.FLIGHT and not self.roll_auto):
            return None
        name, frames = timing[self.phase]
        side = "right" if self.roll_direction > 0 else "left"
        return f"ground-roll-{side}-{name}", max(0, min(self.last_at - self.phase_at, frames / 30))

    def tracking_age(self, now):
        # An orange already on the floor never needs to leave the paws.
        return ROLL_RELEASE_SECONDS if self.tracking_at is None else max(0., now-self.tracking_at)

    @property
    def active(self) -> bool:
        return self.phase != FetchPhase.DONE

    @property
    def speed(self) -> float:
        return self.body.velocity.length

    def pickup_adjustment(self):
        track=self.recovery["pickup"]
        index=min(len(track)-1,max(0,int((self.last_at-self.phase_at)*30+1e-6)))
        # Keep the fruit at its physical landing point until the paws meet it.
        contact=self.recovery.get("contact",18)
        w=1-min(1,max(0,(index-contact)/(len(track)-1-contact)))
        w=w*w*(3-2*w)
        x,y=track[index]
        dx,dy=self.pickup_offset
        if index<=contact:
            dx+=track[0][0]-x
            dy+=track[0][1]-y
        return (x,y),(dx*w,dy*w)

    @property
    def ball_position(self) -> Point:
        if self.mode == "roll":
            if self.phase not in {FetchPhase.PICKUP, FetchPhase.CARRY, FetchPhase.DELIVER}:
                return Point(round(self.body.position.x), round(self.body.position.y))
        if self.recovery is not None and self.phase in {FetchPhase.PICKUP,FetchPhase.CARRY,FetchPhase.DELIVER}:
            track = self.recovery["offer" if self.phase == FetchPhase.DELIVER else "pickup"]
            age = max(0,self.last_at-self.phase_at)
            i = len(track)-1 if self.phase == FetchPhase.CARRY else min(len(track)-1,int(age*30+1e-6))
            x,y = track[i]
            if self.phase==FetchPhase.PICKUP:
                _,(dx,dy)=self.pickup_adjustment()
                x+=dx
                y+=dy
            return Point(round(self.last_pet.x+self.client_offset.x+x*self.scale),
                         round(self.last_pet.y+self.client_offset.y+y*self.scale))
        if self.phase == FetchPhase.CARRY or self.phase == FetchPhase.DELIVER:
            lift = min(1,max(0,(self.last_at-self.phase_at-0.3)/0.6))*14 if self.phase==FetchPhase.DELIVER else 0
            return Point(round(self.last_pet.x+self.client_offset.x+96*self.scale),
                         round(self.last_pet.y+self.client_offset.y+(126-lift)*self.scale))
        if self.phase == FetchPhase.FUMBLE:
            t = min(1, max(0, (self.last_at - self.phase_at) / 0.75))
            direction = -1 if self.pickup_start.x > (self.bounds.left + self.bounds.right) / 2 else 1
            return self.bounds.clamp(Point(round(self.pickup_start.x+direction*20*t*self.scale),self.pickup_start.y),self.radius)
        if self.phase == FetchPhase.PICKUP:
            # The authored pose reaches the orange before the paws lift it.
            hold = 0.3 if self.free_range or self.mode == "roll" else 0.0
            t = min(1.0, max(0.0, (self.last_at - self.phase_at - hold) / (0.8 - hold)))
            t = t * t * (3 - 2 * t)
            hand = Point(round(self.last_pet.x+self.client_offset.x+96*self.scale),
                         round(self.last_pet.y+self.client_offset.y+126*self.scale))
            return Point(round(self.pickup_start.x + (hand.x - self.pickup_start.x) * t),
                         round(self.pickup_start.y + (hand.y - self.pickup_start.y) * t))
        return self.bounds.clamp(Point(round(self.body.position.x),round(self.body.position.y)),self.radius)

    @property
    def target(self) -> Point:
        if self.phase == FetchPhase.CARRY:
            return self.origin
        ball = Point(round(self.body.position.x), round(self.body.position.y))
        if self.mode == "roll":
            point = Point(ball.x - round(self.roll_paw_x * self.scale) - self.client_offset.x, self.origin.y)
            return self.pet_area.clamp(point, *self.pet_size) if self.pet_area else point
        return self._pickup_target(ball)

    def _pickup_target(self, ball: Point) -> Point:
        point=Point(round(ball.x-96*self.scale-self.client_offset.x),
                    round(ball.y-self.pickup_height*self.scale-self.client_offset.y))
        if self.pet_area is not None:
            return self.pet_area.clamp(point,self.pet_size[0],self.pet_size[1]-self.canvas_gutter)
        return Point(max(0,point.x),max(20,point.y))

    def move_pet(self, motion: Motion, dt: float) -> Motion:
        target = self.target
        speed = self.travel_speed
        if self.recovery is not None and self.phase == FetchPhase.CARRY:
            # Secure the orange before pushing off. A slight arc gives the
            # turn room, diminishing to zero as the pet arrives at the player.
            if self.last_at-self.phase_at < .23:
                return Motion(motion.x,motion.y)
            dx,dy=target.x-self.return_from.x,target.y-self.return_from.y
            length=hypot(dx,dy)
            if length>72*self.scale and self.mode != "roll":
                progress=max(0.0,min(1.0,((motion.x-self.return_from.x)*dx+(motion.y-self.return_from.y)*dy)/length**2))
                offset=4*min(24*self.scale,.075*length)*(1-progress)**2
                target=Point(round(target.x-dy/length*offset),round(target.y+dx/length*offset))
                if self.pet_area is not None:
                    target=self.pet_area.clamp(target,*self.pet_size)
            speed=max(.82*self.walk_speed,.87*self.travel_speed)
        moved = ease_toward(motion, target, dt, self.scale, speed_limit=speed)
        if self.pet_area is None:
            return moved
        # During pursuit, a moving ball can change the target before inertia
        # has decayed. Keep the full window inside its display's work area.
        area = self.pet_area
        width, height = self.pet_size
        x = max(area.x, min(moved.x, area.right - width))
        y = max(area.y, min(moved.y, area.bottom - height + self.canvas_gutter))
        return Motion(x, y, moved.vx if x == moved.x else 0, moved.vy if y == moved.y else 0)

    def window_position(self, actor):
        return self.pet_area.clamp(actor,*self.pet_size) if self.canvas_gutter else actor

    def _reserve_recovery(self, now: float, *, airborne=False) -> None:
        if not self.free_range and self.mode != "roll":
            return
        target = self.target
        route = distance(self.last_pet, target) + distance(target, self.origin)
        if airborne and self.free_range:
            # On tall displays the chase can start before the first bounce.
            # Keep the ordinary pace if the remaining descent still fits
            # within the travel allowance.
            floor = self._pickup_target(Point(round(self.body.position.x), round(self.bounds.bottom-self.radius)))
            landing_route = distance(self.last_pet, floor) + distance(floor, self.origin)
            route = max(route, landing_route / TRAVEL_MARGIN)
        self.travel_speed = max(self.walk_speed, min(MAX_RUN_SPEED, route / 9.0))
        self._allow_travel(now, route)

    def _allow_travel(self, now: float, route: float) -> None:
        # Allow flight, the approach at either edge, pickup, and the delivery
        # pause in addition to travel. A stalled recovery still ends by itself.
        limit = self.flight_at + MAX_RECOVERY_SECONDS
        budget = 8.0 + TRAVEL_MARGIN * route / self.travel_speed
        self.deadline = max(self.deadline, min(limit, now + budget))

    def _prepare_pickup(self, now: float) -> None:
        pet = self.last_pet
        if self.free_range:
            # A diagonal throw can keep drifting sideways during pursuit.
            # Reserve the actual return once, without changing the gait.
            self._allow_travel(now, distance(pet, self.origin))
        reach = Point(round(pet.x + self.client_offset.x + 96 * self.scale),
                      round(pet.y + self.client_offset.y + self.pickup_height * self.scale))
        if self.recovery:
            # At the bottom wall the feet must stay on screen. Bend the paws
            # to the ball instead of rolling the ball vertically into the paws.
            dx=max(-12*self.scale,min(12*self.scale,self.pickup_start.x-reach.x))
            dy=max(-40*self.scale,min(21*self.scale,self.pickup_start.y-reach.y))
            self.pickup_offset=(dx/self.scale,dy/self.scale)
            reach=Point(round(reach.x+dx),round(reach.y+dy))
        gap = distance(self.pickup_start, reach)
        if self.free_range and gap > 4 * self.scale:
            self.edge_target = self.bounds.clamp(reach, self.radius)
            self.edge_duration = min(0.6, max(0.24, gap / (180 * self.scale)))
            self._enter(FetchPhase.EDGE_ROLL, now)
        else:
            self._enter(FetchPhase.PICKUP, now)

    def _enter(self, phase: FetchPhase, now: float) -> None:
        self.phase, self.phase_at = phase, now
        if self.mode == "roll" and phase in {FetchPhase.READY, FetchPhase.DELIVER}:
            # Waiting and carried fruit are drawn upright. A fresh grip must
            # start from that orientation, not the spin of the previous roll.
            self.body.angle = 0.
        if phase == FetchPhase.FLIGHT:
            self.flight_at = now
            self.handoff = Handoff()
        if phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
            self.settled_at = None
        if phase==FetchPhase.CARRY:
            self.return_from=self.last_pet

    def _move_rolling_ball(self, x):
        x = self._clamp_roll_x(x)
        self.body.angle += (x - self.body.position.x) / self.radius
        self.body.position = x, self.roll_y

    def _lower_held_orange(self, now):
        if self.roll_lower_from is None:
            return
        started, y = self.roll_lower_from
        progress = min(1.0, max(0.0, (now - started) / .22))
        blend = progress * progress * (3 - 2 * progress)
        self.body.position = self.body.position.x, y + (self.roll_y - y) * blend
        if progress == 1:
            self.roll_lower_from = None

    def _step_roll(self, dt):
        self.accumulator += dt
        while self.accumulator + 1e-9 >= self.fixed_step and self.body.velocity.x:
            velocity = self.body.velocity.x
            direction = 1 if velocity > 0 else -1
            speed = max(0, abs(velocity) - ROLL_DECELERATION * self.scale * self.fixed_step)
            x = self.body.position.x + direction * (abs(velocity) + speed) * self.fixed_step / 2
            self._move_rolling_ball(x)
            self.body.velocity = (direction * speed if self.roll_left < x < self.roll_right else 0, 0)
            self.accumulator -= self.fixed_step
            self.physics_steps += 1

    def _start_roll(self, now, velocity, *, automatic=False):
        self.body.velocity = (velocity, 0)
        self.roll_auto = automatic
        self.last_at, self.accumulator = now, 0.0
        self._enter(FetchPhase.FLIGHT, now)
        self._reserve_recovery(now)

    def _advance_roll(self, now, pet, age, dt):
        # Match the fixed-step tolerance at frame boundaries. Shifting the
        # clock for a held orange can otherwise delay the chase by one tick.
        elapsed = age + 1e-9
        if self.phase == FetchPhase.ROLL_LOOK and elapsed >= 12 / 30:
            self._enter(FetchPhase.ROLL_REACH, now)
        elif self.phase == FetchPhase.ROLL_REACH and elapsed >= 16 / 30:
            self._enter(FetchPhase.ROLL_PUSH, now)
        elif self.phase == FetchPhase.ROLL_PUSH:
            t = min(1.0, age / (9 / 30))
            touch_travel = min(ROLL_PUSH_TRAVEL * self.scale, self.roll_distance / 4)
            self._move_rolling_ball(self.roll_start + self.roll_direction * touch_travel * t)
            if elapsed >= 10 / 30:
                speed = sqrt(2 * ROLL_DECELERATION * self.scale * (self.roll_distance - touch_travel))
                self._start_roll(now, self.roll_direction * speed, automatic=True)
        elif self.phase in {FetchPhase.FLIGHT, FetchPhase.CHASE}:
            self._step_roll(dt)
            if (self.phase == FetchPhase.FLIGHT and elapsed >= (20 / 30 if self.roll_auto else .25)
                    and self.tracking_age(now) + 1e-9 >= ROLL_RELEASE_SECONDS):
                self._enter(FetchPhase.CHASE, now)
            elif self.phase == FetchPhase.CHASE:
                if self.speed or pet != self.target:
                    self.settled_at = None
                elif self.settled_at is None:
                    self.settled_at = now
                elif now - self.settled_at + 1e-9 >= .12:
                    self.pickup_start = self.ball_position
                    self._prepare_pickup(now)


    def _step_physics(self, dt: float) -> None:
        self.accumulator += dt
        while self.accumulator + 1e-9 >= self.fixed_step:
            before = self.body.position if self.basket is not None else None
            self.space.step(self.fixed_step)
            if self.basket is not None:
                self.basket.sample(before, self.body.position, BALL_VISIBLE_RADIUS * self.scale)
            self.accumulator -= self.fixed_step
            self.physics_steps += 1

    def expire(self, now: float) -> bool:
        """An accepted hold replaces the shorter wait until the hand lets go."""
        deadline = self.hold_deadline if self.hold_deadline is not None else self.deadline
        if self.active and now >= deadline:
            self.cancel()
        return not self.active

    def aim_basket(self, now: float, dx: int, dy: int) -> bool:
        if self.basket is None or self.phase != FetchPhase.READY or self.expire(now):
            return False
        ball = self.ball_position
        step = max(1, round(18 * self.scale))
        target = self.bounds.clamp(Point(ball.x + dx*step, ball.y + dy*step), self.radius)
        if target == ball:
            return False
        if not self.basket_aim:
            self.hold_deadline = now + HOLD_SECONDS
        self.basket_aim = True
        self.body.position = target.x, target.y
        return True

    def drop_basket(self, now: float) -> bool:
        if (self.basket is None or self.phase != FetchPhase.READY or self.expire(now)
                or not self.basket_aim or not self.basket.throw()):
            return False
        # Arrow repeats should not become a fling. Gravity, rim crossing and
        # the recovery animation all follow the normal pointer release path.
        self.basket_aim = False
        self.hold_deadline = None
        self._fly(now, 0.0, 0.0)
        return True

    @property
    def over_basket(self) -> bool:
        if self.basket is None:
            return False
        x, y = self.body.position
        hoop = self.basket.hoop
        return y < hoop.y and hoop.clears_rim(x, BALL_VISIBLE_RADIUS * self.scale)

    def grab(self, now: float, point: Point) -> None:
        if self.expire(now):
            return
        if self.basket is not None and self.phase != FetchPhase.READY:
            return
        if self.phase == FetchPhase.DELIVER:
            # Save the pose the player saw, not wall time while they drag.
            # The age also survives a pause without shifting another clock.
            self.relay_offer_age = max(0., self.last_at-self.phase_at)
            self.deadline = now + WAIT_SECONDS
        elif self.phase not in {FetchPhase.READY, FetchPhase.FLIGHT, FetchPhase.CHASE,
                               FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH, FetchPhase.ROLL_PUSH}:
            return
        if self.phase not in (FetchPhase.READY, FetchPhase.DELIVER):
            # Suspend the current motion before rounding to the pointer's
            # pixel grid. A cancelled grip is neither a throw nor a reset.
            lowering = None
            if self.roll_lower_from is not None:
                started, y = self.roll_lower_from
                lowering = self.last_at-started, y
            self._held_ball = _HeldBall(self.phase, self.last_at-self.phase_at, tuple(self.body.position),
                                        tuple(self.body.velocity), self.body.angle,
                                        self.body.angular_velocity, lowering)
        ball = self.ball_position
        self.drag_start = ball
        if self.phase == FetchPhase.DELIVER or self.mode == "fetch" and self.phase == FetchPhase.READY:
            self.tracking_at = now
        self.body.position = ball.x, ball.y
        if self.mode == "roll":
            self.roll_lower_from = (now, ball.y) if ball.y != self.roll_y else None
        self.drag_origin, self.drag_distance = point, 0.0
        self.drag_offset = Point(point.x - ball.x, point.y - ball.y)
        self.samples = [(now, point)]
        self.body.velocity = (0, 0)
        if (self.free_range or self.mode == "roll") and not self.basket_aim:
            self.hold_deadline = now + HOLD_SECONDS
        self._enter(FetchPhase.DRAGGING, now)

    def drag(self, now: float, point: Point) -> None:
        if self.phase != FetchPhase.DRAGGING or self.expire(now):
            return
        if self.mode == "roll":
            self._move_rolling_ball(point.x - self.drag_offset.x)
            self._lower_held_orange(now)
        else:
            center = self.bounds.clamp(Point(point.x-self.drag_offset.x,point.y-self.drag_offset.y),self.radius)
            self.body.position = center.x, center.y
        self.drag_distance = max(self.drag_distance, hypot(point.x - self.drag_origin.x, point.y - self.drag_origin.y))
        self.samples.append((now, point))
        self.samples = [(t, p) for t, p in self.samples if now - t <= 0.16][-8:]

    def release(self, now: float, point: Point) -> None:
        if self.phase != FetchPhase.DRAGGING:
            return
        self.drag(now, point)
        if not self.active:
            return
        if self.basket is not None:
            if self.drag_distance < 6 * self.scale:
                self.abort_drag(now)
                return
            if not self.basket.throw():
                return
            self.basket_aim = False
        self.hold_deadline = None
        self._held_ball = None
        if self.relay_offer_age is not None:
            self.relay_offer_age = None
            if self.drag_distance < 6 * self.scale:
                self._enter(FetchPhase.DELIVER, now)
                self.accept(now)
                return
            self.round_index += 1
            self.variant = "plain"
            self.started_at = self.phase_at
            self.delivered = self.success = self.flair_used = False
        first_at, first = self.samples[0]
        elapsed = max(0.025, now - first_at)
        vx = max(-650*self.scale,min(650*self.scale,(point.x-first.x)/elapsed))
        vy = max(-500*self.scale,min(500*self.scale,(point.y-first.y)/elapsed))
        if self.mode == "roll":
            if self.drag_distance < 6 * self.scale:
                ball_x = self.body.position.x
                direction = 1 if self.roll_right - ball_x >= ball_x - self.roll_left else -1
                vx = direction * 100 * self.scale
            self._start_roll(now, max(-340 * self.scale, min(340 * self.scale, vx)))
            return
        if self.mode == "fetch" and self.basket is None and hypot(vx, vy) < 70*self.scale:
            # Keep the near-hand tap's original short arc on both sides of the
            # desktop, independent of the newly enlarged arena midpoint.
            if self.pet_area is not None:
                near_left = round(max(self.pet_area.x + 82 * self.scale, self.origin.x - 380 * self.scale))
                near_right = round(min(self.pet_area.right - 82 * self.scale, self.origin.x + 572 * self.scale))
            else:
                near_left, near_right = self.bounds.left, self.bounds.right
            vx = (-260 if self.body.position.x > (near_left + near_right) / 2 else 260) * self.scale
            vy = -210*self.scale
        if self.over_basket:
            # Deliberate drops inside the open rim preserve the horizontal
            # aim. Outside it the normal throw still uses the drag velocity.
            vx = 0
        self._fly(now, vx, vy)

    def _fly(self, now: float, vx: float, vy: float) -> None:
        self.body.velocity = vx, vy
        self.body.angular_velocity = vx / 70
        self.body.activate()
        self.space.reindex_shapes_for_body(self.body)
        self.last_at, self.accumulator = now, 0.0
        self._enter(FetchPhase.FLIGHT, now)
        self._reserve_recovery(now)

    def abort_drag(self, now: float) -> None:
        if self.phase != FetchPhase.DRAGGING or self.expire(now):
            return
        held, self._held_ball = self._held_ball, None
        if held is not None:
            grabbed_at = self.phase_at
            self.samples.clear()
            self.hold_deadline = None
            self.body.position = held.position
            self.body.velocity = held.velocity
            self.body.angle = held.angle
            self.body.angular_velocity = held.angular_velocity
            if self.mode == "fetch":
                self.space.reindex_shapes_for_body(self.body)
            self.roll_lower_from = None
            if held.lowering is not None:
                age, y = held.lowering
                self.roll_lower_from = grabbed_at-age, y
            # Do not re-enter FLIGHT or CHASE. That would restart the push,
            # the recovery budget or the final pause before picking up.
            self.phase = held.phase
            self.phase_at = grabbed_at-held.age
            self.last_at = grabbed_at
            # The ball stopped during the grip. Lulu's release kept playing,
            # so only a real pause may shift the paw animation's clock.
            self._shift_ball_clock(max(0., now-grabbed_at))
            return
        if not self.basket_aim:
            self.hold_deadline = None
            self.deadline = now + WAIT_SECONDS
        self.roll_lower_from = None
        self.body.position = self.drag_start.x, self.drag_start.y
        self.samples.clear()
        if self.relay_offer_age is not None:
            # A lost capture is neither accepting the fruit nor a new throw.
            self.last_at = now
            self.handoff = Handoff(confirmed=self.handoff.confirmed)
            self._enter(FetchPhase.DELIVER, now-self.relay_offer_age)
            self.relay_offer_age = None
            if self.mode == "roll":
                self.deadline = now + ROLL_HANDOFF_SECONDS
        else:
            self._enter(FetchPhase.READY, now)

    def advance(self, now: float, pet: Point, *, over_orange: bool | None = None) -> None:
        if not self.active:
            return
        dt = max(0.0, min(0.1, now - self.last_at))
        self.last_at, self.last_pet = now, pet
        if self.expire(now):
            return
        age = now - self.phase_at
        if self.mode == "roll" and self.phase in {FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH,
                                                 FetchPhase.ROLL_PUSH, FetchPhase.FLIGHT, FetchPhase.CHASE}:
            self._advance_roll(now, pet, age, dt)
            self._lower_held_orange(now)
        elif self.mode == "roll" and self.phase == FetchPhase.DRAGGING:
            self._lower_held_orange(now)
        elif self.phase == FetchPhase.OFFER and age >= 1.2:
            self._enter(FetchPhase.READY, now)
        elif self.phase in {FetchPhase.FLIGHT, FetchPhase.CHASE}:
            self._step_physics(dt)
            on_floor = self.body.position.y >= self.bounds.bottom - self.radius - 3
            if self.phase == FetchPhase.FLIGHT and age >= 0.65 and ((on_floor and self.speed < 80) or age >= 2):
                inspect = self.variant == "inspect" and not self.flair_used
                self.flair_used = self.flair_used or inspect
                self._reserve_recovery(now, airborne=not on_floor)
                self._enter(FetchPhase.INSPECT if inspect else FetchPhase.CHASE, now)
            elif self.phase == FetchPhase.CHASE:
                if not is_near(pet, self.target, (4 if self.free_range else 12) * self.scale):
                    self.settled_at = None
                    return
                self.body.velocity = (0, 0)
                if self.recovery is not None and self.free_range:
                    if self.settled_at is None:
                        self.settled_at = now
                    if now - self.settled_at < PICKUP_BRAKE_SECONDS:
                        return
                self.pickup_start = self.ball_position
                fumble = self.variant == "fumble" and not self.flair_used
                self.flair_used = self.flair_used or fumble
                if fumble:
                    self._enter(FetchPhase.FUMBLE, now)
                else:
                    self._prepare_pickup(now)
        elif self.phase == FetchPhase.INSPECT and age >= 0.65:
            self._enter(FetchPhase.CHASE, now)
        elif self.phase == FetchPhase.FUMBLE and age >= 0.75:
            self.pickup_start = self.ball_position
            self._prepare_pickup(now)
        elif self.phase == FetchPhase.EDGE_ROLL:
            t = min(1.0, age / self.edge_duration)
            t = t * t * (3 - 2 * t)
            start, end = self.pickup_start, self.edge_target
            self.body.position = (start.x + (end.x - start.x) * t, start.y + (end.y - start.y) * t)
            if t == 1:
                self.pickup_start = self.edge_target
                self._enter(FetchPhase.PICKUP, now)
        elif self.phase == FetchPhase.PICKUP and age >= (len(self.recovery["pickup"])/30 if self.recovery else .8):
            self._enter(FetchPhase.CARRY, now)
        elif self.phase == FetchPhase.CARRY and pet == self.target:
            if self.recovery is not None or self.mode == "roll":
                if self.settled_at is None:
                    self.settled_at = now
                if now - self.settled_at < .35:
                    return
            self.delivered = True
            if self.mode == "roll":
                self.deadline = now + ROLL_HANDOFF_SECONDS
            self._enter(FetchPhase.DELIVER, now)
        elif self.phase == FetchPhase.DELIVER:
            if self.basket is not None and age >= (len(self.recovery["offer"])/30 if self.recovery else .7):
                self.basket.recovered()
                if self.basket.complete:
                    self.accept(now)
                else:
                    self._next_basket_shot(now)
            elif self.basket is None and self.mode == "fetch" and not self.handoff.waiting(age, over_orange):
                self.accept(now)

    def _next_basket_shot(self, now: float) -> None:
        self.round_index += 1
        self.delivered = False
        self.travel_speed = self.walk_speed
        self.body.position = self.initial_ball.x, self.initial_ball.y
        self.body.velocity = (0, 0)
        self.body.angular_velocity = 0
        self.space.reindex_shapes_for_body(self.body)
        self.deadline = now + WAIT_SECONDS
        self._enter(FetchPhase.READY, now)

    def shift_clock(self, delta: float) -> None:
        if self.tracking_at is not None:
            self.tracking_at += delta
        self._shift_ball_clock(delta)

    def _shift_ball_clock(self, delta: float) -> None:
        self.started_at += delta
        self.flight_at += delta
        self.phase_at += delta
        self.last_at += delta
        if self.settled_at is not None:self.settled_at+=delta
        self.deadline += delta
        if self.hold_deadline is not None:
            self.hold_deadline += delta
        if self.roll_lower_from is not None:
            started, y = self.roll_lower_from
            self.roll_lower_from = started + delta, y
        self.samples = [(t + delta, p) for t, p in self.samples]

    def accept(self, now: float) -> None:
        if self.phase == FetchPhase.DELIVER:
            self.success = True
            self._enter(FetchPhase.DONE, now)

    def cancel(self) -> None:
        self.basket_aim = False
        self.relay_offer_age = None
        self._held_ball = None
        if self.mode == "roll":
            self.body.velocity = (0, 0)
        self.success = self.delivered
        self.phase = FetchPhase.DONE
