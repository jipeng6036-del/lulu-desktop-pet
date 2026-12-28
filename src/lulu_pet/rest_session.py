"""An explicit, non-stacking rest invitation and user-controlled companion session."""

from enum import Enum


class RestPhase(str, Enum):
    IDLE = "idle"
    OFFER = "offer"
    RESTING = "resting"
    FINISH = "finish"


class RestSession:
    prepare_seconds = 5.4
    response_seconds = 12.0

    def __init__(self):
        self.phase = RestPhase.IDLE
        self.started_at = 0.0
        self.rest_until = None
        self.snooze_until = None
        self.suspended_at = None
        self.settled = False
        self.settle_after = 3.0
        self.work_break = True

    def invite(self, now):
        if self.phase != RestPhase.IDLE or self.suspended_at is not None:
            return False
        self.phase = RestPhase.OFFER
        self.started_at = now
        self.snooze_until = None
        return True

    def prompt_visible(self, now):
        return (self.phase == RestPhase.OFFER and self.suspended_at is None
                and self.prepare_seconds <= now - self.started_at < self.prepare_seconds + self.response_seconds)

    def choose(self, choice, now, minutes=2):
        if not self.prompt_visible(now):
            return None
        if choice == "start":
            self.start(now, minutes, prepare_seconds=3.9)
        elif choice == "later":
            self.cancel()
            self.snooze_until = now + 600
        elif choice == "skip":
            self.cancel()
        else:
            raise ValueError("Unknown rest response")
        return choice

    def start(self, now, minutes, prepare_seconds=3.0, *, work_break=True):
        if type(minutes) is not int or not 1 <= minutes <= 30:
            raise ValueError("Rest duration must be 1 to 30 minutes")
        if self.phase in {RestPhase.RESTING, RestPhase.FINISH} or self.suspended_at is not None:
            return False
        self.phase = RestPhase.RESTING
        self.work_break = work_break
        self.started_at = now
        self.rest_until = now + minutes * 60
        self.snooze_until = None
        self.settled = False
        self.settle_after = prepare_seconds
        return True

    def should_settle(self, now):
        return (self.phase == RestPhase.RESTING and not self.settled and self.suspended_at is None
                and now - self.started_at >= self.settle_after)

    def remaining(self, now):
        if self.rest_until is None:
            return 0
        return max(0, self.rest_until - (self.suspended_at if self.suspended_at is not None else now))

    def advance(self, now, can_finish=True):
        if self.suspended_at is not None:
            return None
        if self.phase == RestPhase.OFFER and now - self.started_at >= self.prepare_seconds + self.response_seconds:
            self.cancel()
            return "offer_expired"
        if self.phase == RestPhase.RESTING and now >= self.rest_until:
            self.phase = RestPhase.FINISH
        if self.phase == RestPhase.FINISH and can_finish:
            self.cancel()
            return "rest_finished"
        return None

    def suspend(self, now):
        # Once expired, only presentation can be pending. Freezing FINISH
        # would also block unrelated reminders indefinitely.
        if self.suspended_at is not None or self.phase == RestPhase.FINISH:
            return
        if self.phase == RestPhase.RESTING and now >= self.rest_until:
            self.phase = RestPhase.FINISH
            return
        self.suspended_at = now

    def resume(self, now):
        if self.suspended_at is None:
            return 0
        delta = max(0, now - self.suspended_at)
        self.suspended_at = None
        self.shift_clock(delta)
        return delta

    def shift_clock(self, delta):
        self.started_at += delta
        if self.rest_until is not None:
            self.rest_until += delta
        if self.snooze_until is not None:
            self.snooze_until += delta
        if self.suspended_at is not None:
            self.suspended_at += delta

    def cancel(self):
        self.phase = RestPhase.IDLE
        self.rest_until = None
        self.snooze_until = None
        self.suspended_at = None
        self.settled = False
