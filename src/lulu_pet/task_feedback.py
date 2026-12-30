"""Read only small, local phase markers published by an explicitly connected workflow."""

from dataclasses import dataclass
from pathlib import Path
import re
import time


MARKER = re.compile(r"(\d{13})-([0-9a-f]{32})-(\d{8})-(thinking|talking|done|failed)\.evt")
TERMINAL = {"done", "failed"}
MARKER_AGE_MS = 30_000
FUTURE_TOLERANCE_MS = 2_000
REPLY_SECONDS = .9
RESULT_SECONDS = 3.
MAX_RESULT_DELAY = 8.


@dataclass
class Feedback:
    phase: str
    visible_from: float
    expires: float
    reply_until: float
    sequence: int
    emitted_ms: int
    latest_start: float | None

    def follow_work_end(self, now, starts):
        # A nap can be replaced by a shorter exit, or vice versa. Move
        # only a queued presentation and keep the original delay bound.
        if self.latest_start is None:
            return
        # Crossing a forecast between ticks is not a presentation. A
        # replacement gesture may already own that exact interval.
        if now >= self.latest_start:
            self.latest_start = None
            return
        if starts <= now:
            when = min(self.visible_from, now)
            self.latest_start = None
        else:
            when = min(starts, self.latest_start)
        delta = when - self.visible_from
        self.visible_from = when
        self.expires += delta
        if self.reply_until:
            self.reply_until += delta

    def priority(self, now):
        # A result gets a brief turn even when another session is still
        # busy. For simultaneous markers, never let file order decide.
        return (self.phase in TERMINAL, self.emitted_ms, self.phase == "failed",
                self.phase == "talking" or now < self.reply_until, self.visible_from)


class TaskFeedback:
    def __init__(self, profile: Path, *, started_ms=None):
        self.inbox = profile / "task-events"
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.started_ms = int(time.time() * 1000) if started_ms is None else started_ms
        self.next_poll = 0.0
        self.sessions: dict[str, Feedback] = {}

    def poll(self, now: float, *, wall_ms=None, result_delay=0.) -> None:
        # Recheck the live action on every tick, independently of file I/O.
        starts = now + min(MAX_RESULT_DELAY, max(0., result_delay))
        for item in self.sessions.values():
            item.follow_work_end(now, starts)
        if now < self.next_poll:
            return
        self.next_poll = now + 0.35
        millis = int(time.time() * 1000) if wall_ms is None else wall_ms
        # Keep the sequence of a finished turn for the lifetime of a marker.
        # A publisher may have held an earlier file open across several polls.
        retention = (MARKER_AGE_MS + FUTURE_TOLERANCE_MS) / 1000
        self.sessions = {key: item for key, item in self.sessions.items()
                         if item.expires > now or item.visible_from + retention >= now}
        try:
            entries = sorted(self.inbox.glob("*.evt"))
        except OSError:
            return
        for file in entries:
            match = MARKER.fullmatch(file.name)
            if not match:
                continue
            try:
                file.unlink()
            except OSError:
                continue
            stamp, session, counter, phase = match.groups()
            stamp, counter = int(stamp), int(counter)
            if not self.started_ms <= stamp <= millis + FUTURE_TOLERANCE_MS or millis - stamp > MARKER_AGE_MS:
                continue
            prior = self.sessions.get(session)
            if prior is not None and counter <= prior.sequence:
                continue
            reply_until = (min(prior.reply_until, starts+REPLY_SECONDS)
                           if prior and prior.phase not in TERMINAL and phase != "failed"
                           and prior.reply_until > starts else 0.)
            if phase == "talking" and not reply_until:
                reply_until = starts + REPLY_SECONDS
            expires = starts + (RESULT_SECONDS if phase in TERMINAL else 900.)
            self.sessions[session] = Feedback(phase, starts, expires, reply_until, counter, stamp,
                                              now + MAX_RESULT_DELAY if starts > now else None)

    def pending(self, now: float) -> bool:
        return any(item.expires > now for item in self.sessions.values())

    def pose(self, now: float) -> tuple[str, int] | None:
        if not self.sessions:
            return None
        current = max((item for item in self.sessions.values() if item.visible_from <= now < item.expires),
                      key=lambda v: v.priority(now), default=None)
        if current is None:
            return None
        replying = now < current.reply_until
        phase = "talking" if replying else current.phase
        start = (current.reply_until - REPLY_SECONDS if phase == "talking" and current.reply_until
                 else max(current.reply_until, current.visible_from))
        clip = "happy" if phase == "done" else phase
        frames = {"happy": 4, "thinking": 6, "talking": 6, "failed": 8}
        return clip, int(max(0.0, now-start) / 0.16) % frames[clip]
