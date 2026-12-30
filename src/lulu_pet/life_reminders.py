"""Local reminder timing, independent of animation, Tk, and application monitoring."""

from dataclasses import dataclass, fields, replace
from datetime import date, datetime, time, timedelta
from math import isfinite


INTERVAL_KINDS = ("water", "toilet", "rest", "look_far", "move")
CALENDAR_KINDS = ("meal", "work_end")
KINDS = INTERVAL_KINDS + CALENDAR_KINDS
SNOOZE_SECONDS = {"later": 600, "later5": 300, "later15": 900}
CALENDAR_WAITING = {"deferred", "game"}


def day_label(local, offset):
    day = local.weekday() + offset
    return ("今天" if offset == 0 else "明天" if offset == 1
            else ("下周" if day >= 7 else "周") + "一二三四五六日"[day % 7])


def _wall_deadline(wall, local, target):
    # datetime represents microseconds. Resolve the civil boundary itself
    # instead of subtracting a rounded fraction from the incoming timestamp.
    # Keep any offset between the supplied local and wall clocks.
    return target.timestamp() + round(wall - local.timestamp(), 6)


def _next_midnight(wall, local):
    midnight = datetime.combine(local.date()+timedelta(days=1), time.min, tzinfo=local.tzinfo)
    return _wall_deadline(wall, local, midnight)


@dataclass(frozen=True)
class ReminderOptions:
    water_enabled: bool = True
    water_minutes: int = 60
    toilet_enabled: bool = True
    toilet_minutes: int = 90
    schedule_enabled: bool = False
    start_minute: int = 540
    end_minute: int = 1080
    weekdays_only: bool = False
    private_toilet: bool = False
    standard_window: bool = False
    display_size: str = "prominent"
    display_position: str = "top_center"
    look_far_enabled: bool = False
    look_far_minutes: int = 30
    move_enabled: bool = False
    move_minutes: int = 60
    meal_enabled: bool = False
    meal_minute: int = 720
    meal_days: tuple[int, ...] = tuple(range(7))
    work_end_enabled: bool = False
    work_end_minute: int = 1080
    work_end_days: tuple[int, ...] = (0, 1, 2, 3, 4)

    def __post_init__(self):
        for name in ("water_enabled", "toilet_enabled", "schedule_enabled", "weekdays_only", "private_toilet",
                     "standard_window", "look_far_enabled", "move_enabled", "meal_enabled", "work_end_enabled"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be a boolean")
        for name in ("water_minutes", "toilet_minutes", "look_far_minutes", "move_minutes"):
            if type(getattr(self, name)) is not int or not 1 <= getattr(self, name) <= 240:
                raise ValueError(f"{name} must be 1 to 240 minutes")
        for name in ("start_minute", "end_minute", "meal_minute", "work_end_minute"):
            if type(getattr(self, name)) is not int or not 0 <= getattr(self, name) < 1440:
                raise ValueError(f"{name} must be a minute of the day")
        if self.display_size not in ("compact", "prominent", "large"):
            raise ValueError("Unknown reminder display size")
        if self.display_position not in ("top_center", "top_right", "pet", "center"):
            raise ValueError("Unknown reminder display position")
        for kind in CALENDAR_KINDS:
            days = getattr(self, kind + "_days")
            if (not isinstance(days, (tuple, list))
                    or any(type(day) is not int or not 0 <= day <= 6 for day in days)
                    or len(set(days)) != len(days)
                    or (not days and getattr(self, kind + "_enabled"))):
                raise ValueError(f"Invalid reminder weekdays: {kind}")
            object.__setattr__(self, kind + "_days", tuple(sorted(days)))

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("Reminder options must be an object")
        return cls(**{field.name: data[field.name] for field in fields(cls) if field.name in data})

    def _interval_window(self, local: datetime):
        """Return the current or next uninterrupted [start, end) in local time."""
        if not self.schedule_enabled or self.start_minute == self.end_minute:
            if not self.weekdays_only:
                return None, None
            monday = local.replace(hour=0, minute=0, second=0, microsecond=0)
            monday += timedelta(days=(7 if local.weekday() >= 5 else 0) - local.weekday())
            return monday, monday + timedelta(days=5)

        span = timedelta(minutes=(self.end_minute - self.start_minute) % 1440)
        start = local.replace(hour=self.start_minute // 60, minute=self.start_minute % 60,
                              second=0, microsecond=0)
        if start > local:
            start -= timedelta(days=1)
        # An overnight period belongs to its starting day, even on Saturday.
        while start + span <= local or (self.weekdays_only and start.weekday() >= 5):
            start += timedelta(days=1)
        return start, start + span

    def is_active(self, local: datetime):
        start, _ = self._interval_window(local)
        return start is None or start <= local

    def interval_forecast(self, local, remaining, period):
        """Predict an uninterrupted countdown or a fresh cycle on re-entry."""
        start, end = self._interval_window(local)
        if start is None or start <= local:
            due = datetime.fromtimestamp(local.timestamp() + remaining, local.tzinfo)
            if end is None or due < end:
                return due, False
            start, end = self._interval_window(end)
        due = datetime.fromtimestamp(start.timestamp() + period, start.tzinfo)
        return (due if due < end else None), True


@dataclass(frozen=True)
class CalendarReminderState:
    day: str
    state: str
    snoozed: bool = False
    deadline: float | None = None

    def __post_init__(self):
        if type(self.day) is not str or date.fromisoformat(self.day).isoformat() != self.day:
            raise ValueError("Invalid calendar reminder day")
        if (not isinstance(self.state, str)
                or self.state not in CALENDAR_WAITING | {"offered", "shown", "done", "skipped", "snoozed"}
                or type(self.snoozed) is not bool):
            raise ValueError("Invalid calendar reminder state")
        if self.state in CALENDAR_WAITING | {"snoozed"} or self.state == "offered" and self.deadline is not None:
            if type(self.deadline) not in (int, float) or not isfinite(self.deadline) or not 0 <= self.deadline < 1e12:
                raise ValueError("Invalid calendar reminder deadline")
        elif self.deadline is not None:
            raise ValueError("Unexpected calendar reminder deadline")


@dataclass(frozen=True)
class ReminderSnapshot:
    water_due: float | None = None
    toilet_due: float | None = None
    rest_due: float | None = None
    saved_at: float | None = None
    mute_until: float | None = None
    look_far_due: float | None = None
    move_due: float | None = None
    meal_calendar: CalendarReminderState | None = None
    work_end_calendar: CalendarReminderState | None = None

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name.endswith("_calendar"):
                if isinstance(value, dict):
                    try:
                        value = CalendarReminderState(**value)
                    except TypeError as error:
                        raise ValueError("Invalid calendar reminder snapshot") from error
                    object.__setattr__(self, field.name, value)
                if value is not None and not isinstance(value, CalendarReminderState):
                    raise ValueError("Invalid calendar reminder snapshot")
                continue
            if value is not None and (type(value) not in (float, int) or not isfinite(value) or not 0 <= value < 1e12):
                raise ValueError(f"Invalid reminder timestamp: {field.name}")

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("Reminder state must be an object")
        return cls(**{field.name: data[field.name] for field in fields(cls) if field.name in data})


def _occurrence_changed(kind, state, before, after):
    # Adding a Saturday must not cancel Monday's five-minute snooze.
    weekday = date.fromisoformat(state.day).weekday()
    return (getattr(before, kind+"_enabled") != getattr(after, kind+"_enabled")
            or getattr(before, kind+"_minute") != getattr(after, kind+"_minute")
            or (weekday in getattr(before, kind+"_days")) != (weekday in getattr(after, kind+"_days")))


def _after_calendar_edit(kind, state, local, before, after):
    # A new time later today is a new occurrence. Toggling the same clock
    # or changing the weekdays must not replay a reminder already handled.
    minute = getattr(after, kind + "_minute")
    if (local is not None and state.day == local.date().isoformat()
            and minute != getattr(before, kind + "_minute")
            and minute > local.hour*60 + local.minute):
        return None
    if state.state in CALENDAR_WAITING | {"offered", "shown", "snoozed"}:
        return CalendarReminderState(state.day, "skipped", state.snoozed)
    return state


@dataclass(frozen=True)
class _ClockStep:
    elapsed: float
    drift: float
    gap: bool
    mute_until: float | None
    mute_ended: bool


@dataclass(frozen=True)
class _ManualRecord:
    kind: str
    previous_due: float
    recorded_at: float
    recorded_due: float


class ReminderScheduler:
    display_seconds = 15
    preparation_limit = 8
    notice_cooldown = 120
    recovery_seconds = 30
    sleep_gap = 60
    snooze_seconds = 600
    max_snooze_seconds = 900
    presentation_grace_seconds = 600
    undo_seconds = 10

    def __init__(self, now, wall, options, snapshot=None, *, rest_minutes=0, rest_enabled=False):
        if not isinstance(options, ReminderOptions) or snapshot is not None and not isinstance(snapshot, ReminderSnapshot):
            raise ValueError("Invalid reminder configuration or state")
        self.options = options
        self.rest_minutes = 0
        self.rest_enabled = False
        self._due = {}
        self._manual_record = None
        self.pending = ()
        self.offer_token = 0
        self.expires_at = None
        self.presented_at = None
        self._paused_at = None
        self._inside = True
        self.interval_cycle = 0
        self._next_offer_at = now + self.recovery_seconds
        self.last_tick, self.last_wall = now, wall
        self.last_local = None
        self.muted_until = None
        self._was_muted = False
        self.revision = 0
        self._calendar = {}
        self.configure(options, now, rest_minutes=rest_minutes, rest_enabled=rest_enabled)
        snapshot = snapshot or ReminderSnapshot()
        self._restored_at = snapshot.saved_at
        self._calendar = {kind: getattr(snapshot, kind + "_calendar") for kind in CALENDAR_KINDS}
        if snapshot.saved_at is not None and wall >= snapshot.saved_at:
            away = wall - snapshot.saved_at
            # A long absence freezes remaining time, rather than producing missed events.
            base = snapshot.saved_at if away >= self.sleep_gap else wall
            for kind, period in self.periods().items():
                saved = getattr(snapshot, kind + "_due")
                if period is not None and saved is not None:
                    limit = max(period, self.max_snooze_seconds)
                    self._due[kind] = now + min(limit, max(self.recovery_seconds, saved - base))
        self.muted_until = snapshot.mute_until
        if self.muted_until is not None:
            if snapshot.saved_at is not None and wall < snapshot.saved_at:
                self.muted_until = wall + min(86400, max(0, self.muted_until-snapshot.saved_at))
            else:
                self.muted_until = min(self.muted_until, wall+86400)
        self._was_muted = bool(snapshot.mute_until)

    def periods(self):
        periods = {
            kind: getattr(self.options, kind + "_minutes")*60 if getattr(self.options, kind + "_enabled") else None
            for kind in INTERVAL_KINDS if kind != "rest"
        }
        periods["rest"] = self.rest_minutes*60 if self.rest_enabled and self.rest_minutes else None
        return periods

    def configure(self, options, now, *, rest_minutes=None, rest_enabled=None):
        if not isinstance(options, ReminderOptions):
            raise ValueError("Invalid reminder options")
        if rest_minutes is not None and (type(rest_minutes) is not int or not 0 <= rest_minutes <= 180):
            raise ValueError("Rest interval must be 0 to 180 minutes")
        if rest_enabled is not None and type(rest_enabled) is not bool:
            raise ValueError("Rest enabled must be a boolean")
        old = self.periods()
        old_options = self.options
        if (options == self.options and (rest_minutes is None or rest_minutes == self.rest_minutes)
                and (rest_enabled is None or rest_enabled == self.rest_enabled)
                and all(kind in self._due for kind, period in old.items() if period is not None)):
            return
        self.options = options
        if rest_minutes is not None:
            self.rest_minutes = rest_minutes
        if rest_enabled is not None:
            self.rest_enabled = rest_enabled
        base = self.interval_time(now)
        for kind, period in self.periods().items():
            if self._manual_record and self._manual_record.kind == kind and old[kind] != period:
                self._manual_record = None
            if period is None:
                self._due.pop(kind, None)
            elif old[kind] != period or kind not in self._due:
                self._due[kind] = base + period
        for kind in CALENDAR_KINDS:
            state = self._calendar.get(kind)
            if not state or not _occurrence_changed(kind, state, old_options, options):
                continue
            self.pending = tuple(item for item in self.pending if item != kind)
            updated = _after_calendar_edit(kind, state, self.last_local, old_options, options)
            if updated is None:
                self._calendar.pop(kind)
            elif updated is not state:
                self._calendar[kind] = updated
                self.revision += 1
        self.pending = tuple(kind for kind in self.pending if kind in self._due or kind in CALENDAR_KINDS)
        # Settings are saved immediately, before the next scheduler tick.
        if self.last_local is not None and not options.is_active(self.last_local):
            self._leave_interval_window()
        self.revision += 1

    def next_due(self, kind):
        return self._due.get(kind)

    @property
    def paused(self):
        return self._paused_at is not None

    @property
    def interval_restart_pending(self):
        """The previous countdown will be discarded on the next active tick."""
        return not self._inside or self._was_muted

    def interval_time(self, now):
        """The clock used by interval deadlines, including edits during a freeze."""
        return self._paused_at if self._paused_at is not None else now

    def align_rest_deadline(self, deadline):
        if "rest" in self._due and deadline is not None and isfinite(deadline):
            self._due["rest"] = deadline
            self.revision += 1

    def remaining(self, kind, now):
        due = self.next_due(kind)
        if due is None:
            return None
        if self.interval_restart_pending:
            return self.periods()[kind]
        base = self.interval_time(now)
        seconds = max(0, due-base)
        # Across a change in clock precision, (base + 3000) - base can
        # round just above 3000 and show 50:01. Restore whole seconds only
        # when adding them back gives the exact same scheduled deadline.
        whole = round(seconds)
        return whole if whole > 0 and base + whole == due else seconds

    def _shift(self, delta):
        self._due = {kind: due+delta for kind, due in self._due.items()}
        record = self._manual_record
        if record:
            self._manual_record = replace(record, previous_due=record.previous_due+delta,
                                          recorded_due=record.recorded_due+delta)
        self._next_offer_at += delta
        self.revision += 1

    def _reset_cycles(self, now):
        self._manual_record = None
        self._due = {kind: now+period for kind, period in self.periods().items() if period is not None}
        self.interval_cycle += 1
        self.revision += 1

    def _leave_interval_window(self):
        self.pending = tuple(kind for kind in self.pending if kind in CALENDAR_KINDS)
        if self._inside:
            self._inside = False
            # The saved snapshot no longer includes interval deadlines.
            self.revision += 1

    def _interval_status(self, wall, local):
        """Whether we are inside a window and whether a new one has begun."""
        start, _ = self.options._interval_window(local)
        if start is None:
            return True, False
        if local < start:
            return False, False
        # The app can sleep through every outside-hours tick. Only retain
        # a countdown from the same uninterrupted period, including a night
        # shift which started yesterday. A snapshot stores wall time only.
        if self.last_local is None:
            crossed = self._restored_at is not None and self._restored_at < _wall_deadline(wall, local, start)
        else:
            crossed = self.last_local.replace(tzinfo=None) < start.replace(tzinfo=None)
        return True, crossed

    def interrupt(self, *, defer_calendar=True):
        if self.pending:
            for kind in self.pending:
                state = self._calendar.get(kind)
                if (defer_calendar and state and state.state == "offered" and state.deadline is not None
                        and self.last_wall <= state.deadline):
                    self._set_calendar(kind, state.day, "deferred", state.snoozed, state.deadline)
                else:
                    self._skip_unshown(kind)
            self.revision += 1
        self.pending = ()
        self.expires_at = self.presented_at = None

    def _set_calendar(self, kind, day, state, snoozed=False, deadline=None):
        self._calendar[kind] = CalendarReminderState(day, state, snoozed, deadline)
        self.revision += 1

    def _skip_unshown(self, kind):
        state = self._calendar.get(kind)
        if state and state.state == "offered":
            self._set_calendar(kind, state.day, "skipped", state.snoozed)

    def _calendar_due(self, kind, wall, local, *, unavailable, available_from, blocked, game_active, gap):
        day = local.date().isoformat()
        state = self._calendar.get(kind)
        if state and state.day > day:
            return False
        if state and state.day < day and state.state in CALENDAR_WAITING | {"snoozed"}:
            self._set_calendar(kind, state.day, "skipped", state.snoozed)
        second = local.hour*3600 + local.minute*60 + local.second + local.microsecond/1e6
        if not getattr(self.options, kind + "_enabled") or local.weekday() not in getattr(self.options, kind + "_days"):
            return False
        startup = self.last_local is None
        snoozed = bool(state and state.day == day and state.snoozed)
        waiting = "game" if game_active else "deferred"
        if state and state.day == day:
            if state.state not in CALENDAR_WAITING | {"snoozed"}:
                if startup and state.state == "offered":
                    self._skip_unshown(kind)
                return False
            if state.state in CALENDAR_WAITING:
                if startup or gap or unavailable or wall > state.deadline:
                    self._set_calendar(kind, day, "skipped", snoozed)
                elif not blocked:
                    self._set_calendar(kind, day, "offered", snoozed, state.deadline)
                    return True
                elif state.state != waiting:
                    self._set_calendar(kind, day, waiting, snoozed, state.deadline)
                return False
            scheduled_wall = state.deadline
            if wall < scheduled_wall:
                return False
            late = startup
        else:
            minute = getattr(self.options, kind + "_minute")
            target = minute * 60
            if second < target:
                return False
            slot = local.replace(hour=minute//60, minute=minute%60, second=0, microsecond=0)
            scheduled_wall = _wall_deadline(wall, local, slot)
            late = second >= target+60 or (startup and second >= target+1)
        deadline = scheduled_wall+self.presentation_grace_seconds
        if unavailable or gap or late or (available_from is not None and scheduled_wall < available_from):
            self._set_calendar(kind, day, "skipped", snoozed)
        elif blocked:
            self._set_calendar(kind, day, waiting, snoozed, deadline)
        else:
            self._set_calendar(kind, day, "offered", snoozed, deadline)
            return True
        return False

    def _clock_step(self, now, wall):
        delta, wall_delta = max(0, now-self.last_tick), wall-self.last_wall
        drift = wall_delta - delta
        until = self.muted_until
        if until is not None and abs(drift) > self.sleep_gap:
            until += drift
        ended = self._was_muted and (until is None or wall >= until)
        return _ClockStep(delta, drift, max(delta, wall_delta) > self.sleep_gap, until, ended)

    def recovery_due(self, now, wall):
        step = self._clock_step(now, wall)
        return step.gap or abs(step.drift) > self.sleep_gap or step.mute_ended

    def local_at(self, wall):
        """Extend the most recent local clock sample to an input or save event."""
        if self.last_local is None:
            return datetime.fromtimestamp(wall)
        sample = wall - round(self.last_wall - self.last_local.timestamp(), 6)
        return datetime.fromtimestamp(sample, self.last_local.tzinfo)

    def advance(self, now, wall, local, *, blocked=False, paused=False, game_active=False):
        blocked = blocked or game_active
        had_offer = bool(self.pending)
        step = self._clock_step(now, wall)
        self.last_tick, self.last_wall = now, wall
        if self.muted_until != step.mute_until:
            self.muted_until = step.mute_until
            self.revision += 1
        if step.gap:
            if self._paused_at is None:
                self._shift(step.elapsed)
            self.interrupt(defer_calendar=False)
            self._next_offer_at = max(self._next_offer_at, now+self.recovery_seconds)
        # A pause or an early end to Do Not Disturb takes effect now. An
        # occurrence at that instant is eligible. Do not replay an earlier one.
        resumed = (self.paused and not paused) or (self._was_muted and self.muted_until is None)
        available_from = wall if resumed else self.muted_until
        if step.mute_ended:
            self._was_muted = False
            self.muted_until = None
            self._reset_cycles(self.interval_time(now))
        muted = self.muted_until is not None and wall < self.muted_until
        day = local.date().isoformat()
        for kind in self.pending:
            state = self._calendar.get(kind)
            if (state and (state.day != day or state.state == "offered"
                           and state.deadline is not None and wall > state.deadline)):
                self._skip_unshown(kind)
                self.pending = tuple(item for item in self.pending if item != kind)
        inside, crossed = self._interval_status(wall, local)
        if not inside or crossed:
            self._leave_interval_window()
        # The controller must finish an answered row (e.g. going away) before
        # another offer can take its place. Preserve a coincident calendar
        # reminder's original grace deadline until the next tick.
        finishing = had_offer and (not self.pending or now >= self.expires_at)
        # A row added after the prompt mapped would inherit whatever little
        # time the previous batch has left. Only merge during preparation.
        displayed = bool(self.pending) and self.presented_at is not None
        calendar = tuple(kind for kind in CALENDAR_KINDS if self._calendar_due(
            kind, wall, local, unavailable=paused or muted, available_from=available_from,
            blocked=blocked or finishing or displayed, game_active=game_active,
            gap=step.gap or abs(step.drift) > 5,
        ))
        self.last_local = local
        if paused:
            if self._paused_at is None:
                self._paused_at = now
                self.interrupt(defer_calendar=False)
            return None
        if self._paused_at is not None:
            self._shift(max(0, now-self._paused_at))
            self._paused_at = None
            self._next_offer_at = max(self._next_offer_at, now+self.recovery_seconds)
        if muted:
            self._was_muted = True
            self.interrupt(defer_calendar=False)
            return None
        if inside and not self._inside:
            self._inside = True
            self._reset_cycles(now)
        if blocked:
            self.interrupt()
            if not game_active:
                self._next_offer_at = max(self._next_offer_at, now+2)
            return None
        if finishing:
            self.interrupt(defer_calendar=False)
            return None
        if self.pending:
            self.pending += calendar
            return None
        interval = ()
        if inside and (calendar or now >= self._next_offer_at):
            interval = tuple(kind for kind in INTERVAL_KINDS if kind in self._due and now >= self._due[kind])
        due = interval + calendar
        if not due:
            return None
        periods = self.periods()
        for kind in interval:
            self._due[kind] = now + periods[kind]
        self.pending = due
        self.offer_token += 1
        self.expires_at = now + self.preparation_limit + self.display_seconds
        self.presented_at = None
        self._next_offer_at = now + self.notice_cooldown
        self.revision += 1
        return due

    def presented(self, now):
        if self.pending and now >= self.expires_at:
            self.interrupt(defer_calendar=False)
            return False
        if self.pending:
            if self.presented_at is None:
                self.presented_at = now
                self.expires_at = now + self.display_seconds
            for kind in self.pending:
                state = self._calendar.get(kind)
                if state and state.state == "offered":
                    self._set_calendar(kind, state.day, "shown", state.snoozed)
        return bool(self.pending)

    def mark_done(self, kind, now, *, manual=False):
        period = self.periods().get(kind)
        if period is None:
            return False
        previous = self._due.get(kind)
        base = self.interval_time(now)
        self._due[kind] = base + period
        self.pending = tuple(item for item in self.pending if item != kind)
        self.revision += 1
        if manual and previous is not None and not self.interval_restart_pending:
            self._manual_record = _ManualRecord(kind, previous, now, self._due[kind])
        elif self._manual_record and self._manual_record.kind == kind:
            self._manual_record = None
        return True

    def undoable(self, now):
        record = self._manual_record
        # An unrelated calendar reminder may be deferred while the overview
        # is open. Only a change to this timer invalidates its old deadline.
        if (record and record.recorded_due == self._due.get(record.kind) and not self.interval_restart_pending
                and 0 <= now-record.recorded_at < self.undo_seconds):
            return record.kind
        return None

    def undo_manual(self, kind, now):
        # Only the last overview action in this session can be reversed.
        # Restoring an absolute deadline preserves snoozes and elapsed time.
        if kind is None or self.undoable(now) != kind:
            return False
        self._due[kind] = self._manual_record.previous_due
        self._manual_record = None
        self.revision += 1
        return True

    def respond(self, kind, response, now, token=None):
        if response not in {"done", "later", "later5", "later15", "skip"}:
            raise ValueError("Unknown reminder response")
        if token is not None and token != self.offer_token:
            return False
        if kind not in self.pending or now >= self.expires_at:
            return False
        if kind in CALENDAR_KINDS:
            state = self._calendar[kind]
            if response in SNOOZE_SECONDS:
                if state.snoozed:
                    return False
                if response in self.snooze_choices(kind, now):
                    deadline = self.last_wall + max(0, now-self.last_tick) + SNOOZE_SECONDS[response]
                    self._set_calendar(kind, state.day, "snoozed", True, deadline)
                else:
                    self._set_calendar(kind, state.day, "skipped")
            else:
                self._set_calendar(kind, state.day, "done" if response == "done" else "skipped", state.snoozed)
            self.pending = tuple(item for item in self.pending if item != kind)
            return True
        self.mark_done(kind, now)
        if response in SNOOZE_SECONDS:
            self._due[kind] = now + SNOOZE_SECONDS[response]
        return True

    def snooze_choices(self, kind, now):
        """Only a fixed-time reminder must return on the same local day."""
        state = self._calendar.get(kind)
        if state and state.snoozed:
            return ()
        if kind not in CALENDAR_KINDS or self.last_local is None:
            return tuple(SNOOZE_SECONDS)
        midnight = _next_midnight(self.last_wall, self.last_local)
        reply = self.last_wall + max(0, now-self.last_tick)
        return tuple(action for action, delay in SNOOZE_SECONDS.items() if reply + delay < midnight)

    def snooze_available(self, kind):
        return bool(self.snooze_choices(kind, self.last_tick))

    def calendar_remaining(self, kind, local, *, show_next=False, draft=None, include_time=True):
        options = self.options if draft is None else draft
        if not getattr(options, kind + "_enabled"):
            return "关闭"
        state = self._calendar.get(kind)
        if state and draft is not None and _occurrence_changed(kind, state, self.options, draft):
            state = _after_calendar_edit(kind, state, local, self.options, draft)
        today = local.date().isoformat()
        handled = False
        if state and state.day == today:
            if state.state == "snoozed":
                if not show_next:
                    return "已延后"
                if self.muted_until is not None and state.deadline < self.muted_until:
                    handled = True
                else:
                    try:
                        due = datetime.fromtimestamp(state.deadline, local.tzinfo)
                    except (ValueError, OverflowError, OSError):
                        return "已延后"
                    return "延后至 " + due.strftime("%H:%M")
            if state.state == "game":
                return "游戏结束后提醒"
            if state.state == "deferred":
                return "当前操作结束后提醒"
            if state.state in {"done", "shown", "skipped"}:
                if not show_next:
                    return "今天已处理"
                handled = True
        minute = getattr(options, kind + "_minute")
        clock = f"{minute//60:02d}:{minute%60:02d}"
        weekdays = getattr(options, kind + "_days")
        if not show_next:
            return clock if local.weekday() in weekdays else "今天不提醒"
        if state and state.day > today:
            return "等待日期恢复"
        # Advance by local calendar days. Adding a day in seconds would shift
        # the displayed hour across daylight-saving transitions.
        start = 1 if handled or local.hour*60 + local.minute > minute else 0
        for offset in range(start, 9):
            day = local.weekday() + offset
            if day % 7 in weekdays:
                if self.muted_until is not None:
                    slot = local.replace(hour=minute//60, minute=minute%60, second=0, microsecond=0)
                    slot += timedelta(days=offset)
                    if slot.timestamp() < self.muted_until:
                        continue
                    if day >= 14:
                        date_label = f"{slot.month}月{slot.day}日"
                        return f"{date_label} {clock}" if include_time else date_label
                label = day_label(local, offset)
                return f"{label} {clock}" if include_time else label
        return "免打扰中" if self.muted_until is not None else "关闭"

    def mute_until(self, until):
        if until is not None and (type(until) not in (int, float) or not isfinite(until) or not 0 <= until < 1e12):
            raise ValueError("Invalid mute deadline")
        if until == self.muted_until:
            return
        self.muted_until = until
        self._was_muted = True
        self.interrupt(defer_calendar=False)
        self.revision += 1

    def mute_today(self, wall, local):
        end = _next_midnight(wall, local)
        self.mute_until(end)
        return end

    def _snapshot_deadlines(self, now, wall, step, paused_rest):
        # A tray quit can be the first event after wake, before advance().
        # Project interval recovery without consuming any calendar reminders.
        waiting = not self._inside
        if self.options.schedule_enabled or self.options.weekdays_only:
            inside, crossed = self._interval_status(wall, self.local_at(wall))
            if not inside:
                return {}
            waiting = waiting or crossed
        muted = step.mute_until is not None and not step.mute_ended
        if waiting and (self.paused or muted):
            return {}
        restart = waiting or step.mute_ended
        if restart:
            due = {kind+"_due": wall+seconds for kind, seconds in self.periods().items() if seconds}
        else:
            base = self.interval_time(self.last_tick if step.gap else now)
            due = {kind+"_due": wall+max(0, deadline-base) for kind, deadline in self._due.items()}
        if paused_rest is not None and self.rest_minutes and not self.rest_enabled:
            # Pausing this one timer is session-local. Persist only its
            # countdown, including an explicit snooze, like a global pause.
            due["rest_due"] = wall + (self.rest_minutes*60 if restart else paused_rest)
        return due

    def snapshot(self, now, wall, *, paused_rest=None):
        step = self._clock_step(now, wall)
        due = self._snapshot_deadlines(now, wall, step, paused_rest)
        calendar = {kind+"_calendar": state for kind, state in self._calendar.items()}
        if step.mute_ended:
            self._save_muted_slot(calendar, wall, step.mute_until)
        return ReminderSnapshot(**due, **calendar, saved_at=wall, mute_until=None if step.mute_ended else step.mute_until)

    def _save_muted_slot(self, calendar, wall, until):
        # Startup accepts the first second of a fixed-time slot. If mute
        # ended partway through that second, dropping the expired deadline
        # must not cause a quick restart to offer the suppressed occurrence.
        local = self.local_at(wall)
        if local.second != 0:
            return
        slot = _wall_deadline(wall, local, local.replace(microsecond=0))
        if slot >= (wall if until is None else until):
            return
        day = local.date().isoformat()
        for kind in CALENDAR_KINDS:
            state = self._calendar.get(kind)
            if (not state or state.day < day) and getattr(self.options, kind+"_enabled") and (
                    local.weekday() in getattr(self.options, kind+"_days")
                    and local.hour*60 + local.minute == getattr(self.options, kind+"_minute")):
                calendar[kind+"_calendar"] = CalendarReminderState(day, "skipped")
