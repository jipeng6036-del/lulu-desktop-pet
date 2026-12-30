"""Opt-in bounded body tosses using the existing Pymunk fixed-step engine."""

from collections import deque
from math import hypot, sqrt, tanh

import pymunk

from lulu_pet.displays import Rect
from lulu_pet.movement import Point


class PointerTrail:
    MIN_SECONDS = .025
    MIN_SPEED = 500
    EDGE_REST_SECONDS = .06

    def __init__(self):
        self.samples = deque(maxlen=128)
        self.last_moved = float("-inf")
        self.last_hold = None

    def add(self, now, point):
        if self.samples and hypot(point.x-self.samples[-1][1].x, point.y-self.samples[-1][1].y) >= 1:
            self.last_moved = now
        # Keep the newest sample and at least 160 ms of history even for
        # high polling rates. This never delays the actual HWND movement.
        if len(self.samples) > 1 and self.samples[-1][0] - self.samples[-2][0] < .002 - 1e-9:
            self.samples.pop()
        self.samples.append((now, point))
        while self.samples and now-self.samples[0][0] > .2:
            self.samples.popleft()

    def hold(self, now, distance):
        """Move the launch time forward until the window actually lifts."""
        if self.samples:
            # There is only the press origin before the first lifted sample.
            # Counting a stream of stationary events would dilute a fast flick.
            self.samples[-1] = now, self.samples[-1][1]
            self.last_hold = now, distance

    def _resting_at_edge(self, points, axis, limits, scale):
        released, end = points[-1]
        value = getattr(end, axis)
        edge = min(limits, key=lambda limit: abs(value-limit))
        tolerance = 5*scale + sqrt(2)
        if abs(value-edge) > tolerance:
            return False
        for t, p in reversed(points[:-1]):
            position = getattr(p, axis)
            if abs(position-edge) > tolerance:
                break
            if position == edge and released-t >= self.EDGE_REST_SECONDS - 1e-9:
                return True
        return False

    def _flick_start(self, points, scale):
        """Walk back to the last deliberate reversal, ignoring small recoil."""
        # A slow pull-back below throwing speed still cancels the outbound
        # swing. Ignore up to five pixels of recoil plus diagonal rounding.
        recoil = 5*scale + sqrt(2)
        minimum = self.MIN_SPEED * scale
        released, end = points[-1]
        turn_index = len(points)-1
        distance = 0.
        for index in range(len(points)-2, -1, -1):
            at, point = points[index]
            turn_at, turn = points[turn_index]
            span = hypot(end.x-point.x, end.y-point.y)
            if distance > recoil:
                # The previous stroke must head substantially against the
                # last one. A sideways bend alone isn't a new throw.
                dx, dy = point.x-turn.x, point.y-turn.y
                along = dx*(end.x-turn.x) + dy*(end.y-turn.y)
                if along >= distance * max(self.MIN_SECONDS*minimum, .5*hypot(dx, dy)):
                    # A coarse report can straddle the turn. Use the next
                    # point only if the remaining stroke independently meets
                    # the time and speed limits with room for rounding.
                    if distance < minimum*(released-turn_at):
                        at, after = points[turn_index+1]
                        dt = released-at
                        tail = (end.x-after.x)*(end.x-turn.x) + (end.y-after.y)*(end.y-turn.y)
                        if dt >= self.MIN_SECONDS and tail > distance * max(.6*distance, minimum*dt+sqrt(2)):
                            return at, after
                    return points[turn_index]
            elif (distance > 5*scale and span <= recoil
                  and released-turn_at >= self.MIN_SECONDS and turn_at-at >= self.MIN_SECONDS):
                # At small scales the last few pixels could be rounding.
                # Two slow intervals around the same spot confirm a setdown.
                return at, point
            if span > distance:
                distance, turn_index = span, index
        return points[0]

    def release(self, now, scale, *, limits=None):
        points = [(t, p) for t, p in self.samples if now-t <= .16]
        if len(points) < 2 or now-self.last_moved > .13:
            return None
        if limits is not None:
            # A quick flick can bounce. After a sustained stop at an edge,
            # only motion along that edge should influence the final stroke.
            stop_x = self._resting_at_edge(points, "x", limits[0], scale)
            stop_y = self._resting_at_edge(points, "y", limits[1], scale)
            if stop_x or stop_y:
                end = points[-1][1]
                points = [(t, Point(end.x if stop_x else p.x, end.y if stop_y else p.y)) for t, p in points]
        at, start = self._flick_start(points, scale)
        released, end = points[-1]
        elapsed = released-at
        if elapsed < self.MIN_SECONDS:
            return None
        dx, dy = end.x-start.x, end.y-start.y
        distance = hypot(dx, dy)
        speed = distance/elapsed
        if self.last_hold is not None and at <= self.last_hold[0]:
            # Crossing the grip threshold catches the window up to the hand
            # in one step. Do not turn that catch-up distance into velocity.
            held_at, offset = self.last_hold
            speed = min(speed, (distance-offset)/max(self.MIN_SECONDS, released-held_at))
        if speed < self.MIN_SPEED*scale:
            return None
        capped = 1200*scale*tanh(speed/(1200*scale))
        return dx/distance*capped, dy/distance*capped


class PetToss:
    fixed_step=1/120

    def __init__(self,origin,velocity,area: Rect,size,now,scale,*,lift_started_at=None):
        self.width,self.height=size
        self.area=area
        self.started_at=self.last_at=now
        self.lift_started_at = now if lift_started_at is None else lift_started_at
        self.deadline=now+3.2
        self.accumulator=0.0
        self.physics_steps=0
        self.active=True
        self.landed=False
        self.space=pymunk.Space()
        self.space.gravity=(0,1400*scale)
        self.space.damping=0.75
        self.body=pymunk.Body(1,float("inf"))
        origin=area.clamp(origin,*size)
        self.body.position=(origin.x+self.width/2,origin.y+self.height/2)
        self.body.velocity=velocity
        shape=pymunk.Poly.create_box(self.body,size)
        shape.elasticity=0.4
        shape.friction=0.95
        self.space.add(self.body,shape)
        corners=[(area.x,area.y),(area.right,area.y),(area.right,area.bottom),(area.x,area.bottom)]
        for a,b in zip(corners,corners[1:]+corners[:1]):
            wall=pymunk.Segment(self.space.static_body,a,b,0)
            wall.elasticity=0.5
            wall.friction=0.95
            self.space.add(wall)

    @property
    def position(self):
        point=Point(round(self.body.position.x-self.width/2),round(self.body.position.y-self.height/2))
        return self.area.clamp(point,self.width,self.height)

    def advance(self,now):
        if not self.active:return
        dt=max(0,min(0.1,now-self.last_at))
        self.last_at=now
        self.accumulator+=dt
        while self.accumulator+1e-9>=self.fixed_step:
            self.space.step(self.fixed_step)
            self.accumulator-=self.fixed_step
            self.physics_steps+=1
        near_floor=self.position.y+self.height>=self.area.bottom-2
        self.landed=self.landed or near_floor
        if now>=self.deadline or near_floor and self.body.velocity.length<20:
            self.cancel()

    def shift_clock(self,delta):
        self.started_at+=delta
        self.lift_started_at+=delta
        self.last_at+=delta
        self.deadline+=delta

    def cancel(self):
        self.active=False
        self.body.velocity=(0,0)
