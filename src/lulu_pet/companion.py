"""Short-lived gestures and habits, independent of Tk and long-lived moods."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from math import atan2, exp, hypot, pi

from lulu_pet.pouch_invite import DURATION as POUCH_INVITE_SECONDS


class Action(str, Enum):
    NONE = "none"
    PET = "pet"
    BRUSH = "brush"
    BRUSH_EXIT = "brush-exit"
    RELEASE = "release"
    CUDDLE = "cuddle"
    WORK_CUDDLE = "work_cuddle"
    BOOP = "boop"
    BODY_TAP = "body_tap"
    FEED = "feed"
    FULL = "full"
    SLEEP = "sleep"
    WAKE = "wake"
    HIGHFIVE = "highfive"
    CONTACT = "contact"
    HAT = "hat"
    PROTECT = "protect"
    BAG = "bag"
    WAVE = "wave"
    TICKLE = "tickle"
    DANCE = "dance"
    INVITE_DANCE = "invite_dance"
    NUZZLE = "nuzzle"
    BELLY_GUARD = "belly_guard"
    PEEK = "peek"
    NOD = "nod"
    MIRROR_NOD = "mirror_nod"
    HAT_TILT = "hat_tilt"
    BAG_SEARCH = "bag_search"
    WRONG_ITEM = "wrong_item"
    STOW = "stow"
    INVITE_PLAY = "invite_play"
    POUCH_INVITE = "pouch_invite"
    GREET = "greet"
    WORK_BREATHE = "work_breathe"
    WORK_NAP = "work_nap"
    WORK_STRETCH = "work_stretch"
    WORK_BEGIN = "work_begin"
    WORK_END = "work_end"
    IDLE_LOOK = "idle_look"
    IDLE_DOZE = "idle_doze"
    IDLE_POUCH = "idle_pouch"
    IDLE_STRETCH = "idle_stretch"
    IDLE_FULL_STRETCH = "idle_full_stretch"
    IDLE_CHEEK = "idle_cheek"
    BALANCE = "balance"
    CAP_GUARD = "cap_guard"
    BREAK_STRETCH = "break_stretch"
    REST_OFFER = "rest_offer"
    REST_CLOSE = "rest_close"
    REST_START = "rest_start"
    REST_STRETCH = "rest_stretch"
    WATER_OFFER = "water_offer"
    TOILET_OFFER = "toilet_offer"
    LOOK_FAR_OFFER = "look_far_offer"
    WATER_THANKS = "drink-thanks"
    WATER_SIP = "drink-sip"
    CUP_ENTER = "story-cup-enter"
    CUP_STEADY = "story-cup-steady"
    CUP_WAIT = "story-cup-wait"
    GIFT_INVITE = "story-gift-invite"
    HAPPY_WIGGLE = "happy_wiggle"
    SHY_GLANCE = "shy_glance"
    PROUD_ORANGE = "proud_orange"


FEED_SECONDS = 5.4
FEED_COOLDOWN = 45.0
HABIT_INTERVAL = 35.0
HIGHFIVE_LOWER_AT = 4.4
WORK_CUDDLE_LEAD = 0.3
WORK_NAP_WAKE_AT = 6.3
TICKLE_GUARD_JOIN = 54 / 30
BELLY_GUARD_JOIN = 9 / 30
DURATIONS = {
    Action.PET: 1.4, Action.RELEASE: 0.8, Action.CUDDLE: 1.2, Action.BOOP: 1.2, Action.FEED: FEED_SECONDS,
    Action.BODY_TAP: 1.5,
    Action.BRUSH_EXIT: 1.5,
    Action.WORK_CUDDLE: WORK_CUDDLE_LEAD + 1.2,
    Action.FULL: 1.8, Action.WAKE: 1.6, Action.HIGHFIVE: 5.0,
    Action.CONTACT: 1.1, Action.HAT: 2.7, Action.PROTECT: 1.9,
    Action.BAG: 1.6, Action.WAVE: 1.2,
    Action.TICKLE: 2.2, Action.DANCE: 10.0, Action.INVITE_DANCE: 6.0,
    Action.NUZZLE: 1.2, Action.BELLY_GUARD: 1.2, Action.PEEK: 0.9,
    Action.NOD: 0.9, Action.MIRROR_NOD: 0.9, Action.HAT_TILT: 1.0, Action.BAG_SEARCH: 1.0,
    Action.WRONG_ITEM: 1.2, Action.STOW: 0.8, Action.INVITE_PLAY: 6.0,
    Action.POUCH_INVITE: POUCH_INVITE_SECONDS,
    Action.GREET: 1.2,
    Action.WORK_BREATHE: 4.0, Action.WORK_NAP: 8.0, Action.WORK_STRETCH: 3.0,
    Action.WORK_BEGIN: 2.8, Action.WORK_END: 4.2,
    Action.IDLE_LOOK: 2.65, Action.IDLE_DOZE: 2.9, Action.IDLE_POUCH: 2.15,
    Action.IDLE_STRETCH: 2.15, Action.IDLE_FULL_STRETCH: 3., Action.IDLE_CHEEK: 1.45,
    Action.BALANCE: 3.0, Action.CAP_GUARD: 1.2,
    Action.BREAK_STRETCH: 3.0,
    Action.REST_OFFER: 17.4, Action.REST_CLOSE: 0.9,
    Action.REST_START: 3.9, Action.REST_STRETCH: 3.0,
    Action.WATER_OFFER: 23.0, Action.TOILET_OFFER: 23.0,
    Action.LOOK_FAR_OFFER: 23.0,
    Action.WATER_THANKS: 1.4, Action.WATER_SIP: 3.0,
    Action.CUP_ENTER: 1.2, Action.CUP_STEADY: 2.4, Action.CUP_WAIT: 4.0, Action.GIFT_INVITE: 0.18,
    Action.HAPPY_WIGGLE: 1.8, Action.SHY_GLANCE: 1.2, Action.PROUD_ORANGE: 1.0,
}
HABITS = (Action.BAG, Action.HAT, Action.WAVE, Action.HIGHFIVE)
FRAME_COUNTS = {"petting": 6, "feeding": 8, "gaze": 8, "sleep": 8,
                "highfive": 6, "adjust_hat": 6, "protect_hat": 6, "full": 6, "attention": 4,
                "fetch": 8, "social": 8}
STORY_INTERVAL = 180.0
STORY_IDLE_DELAY = 90.0
BACKGROUND_ACTIONS = {Action.HAT_TILT, Action.BAG_SEARCH, Action.WRONG_ITEM, Action.STOW, Action.INVITE_PLAY,
                      Action.HAPPY_WIGGLE, Action.SHY_GLANCE, Action.PROUD_ORANGE}
BACKGROUND_ACTIONS |= {Action.WORK_BREATHE, Action.WORK_NAP, Action.WORK_STRETCH}
WORK_ACTIONS = {Action.WORK_BEGIN, Action.WORK_END, Action.WORK_BREATHE, Action.WORK_NAP, Action.WORK_STRETCH}
BACKGROUND_ACTIONS |= WORK_ACTIONS
IDLE_PAW_ACTIONS = frozenset({Action.IDLE_STRETCH, Action.IDLE_FULL_STRETCH, Action.IDLE_CHEEK})
IDLE_PERFORMANCES = IDLE_PAW_ACTIONS | {Action.IDLE_LOOK, Action.IDLE_DOZE, Action.IDLE_POUCH}
BACKGROUND_ACTIONS |= IDLE_PERFORMANCES
BACKGROUND_ACTIONS.add(Action.BALANCE)
BACKGROUND_ACTIONS.add(Action.BREAK_STRETCH)
BACKGROUND_ACTIONS.add(Action.INVITE_DANCE)
BACKGROUND_ACTIONS.add(Action.MIRROR_NOD)
BACKGROUND_ACTIONS.add(Action.POUCH_INVITE)
CUP_STORY_ACTIONS = {Action.CUP_ENTER, Action.CUP_STEADY, Action.CUP_WAIT}
BACKGROUND_ACTIONS |= CUP_STORY_ACTIONS
DEFAULT_ENDINGS = {
    Action.CUP_ENTER: (Action.CUP_STEADY, Action.CUP_WAIT, Action.REST_CLOSE),
    Action.HAT: (Action.NOD,),
    Action.BELLY_GUARD: (Action.PEEK,),
    Action.HAT_TILT: (Action.HAT, Action.NOD),
    Action.BAG_SEARCH: (Action.WRONG_ITEM, Action.STOW, Action.NOD),
    Action.BALANCE: (Action.NOD,),
    Action.BREAK_STRETCH: (Action.GREET, Action.WAVE),
}


@dataclass(frozen=True)
class Pose:
    clip: str
    frame: int


@dataclass
class BrushSession:
    """A deliberate brush grip in canonical image pixels."""

    contact: tuple[float, float] | None = None
    axis: int | None = None
    turn: float = 0.0
    direction: int = 0
    strokes: int = 0
    offset: float = 0.0
    offset_at: float | None = None

    @staticmethod
    def on_back(x: float, y: float) -> bool:
        return 104 <= x <= 153 and 122 <= y <= 158

    def press(self, x: float, y: float) -> None:
        self.contact = (x, y)
        self.axis = None
        self.direction = self.strokes = 0

    def move(self, x: float, y: float) -> bool:
        if self.contact is None:
            return False
        start_x, start_y = self.contact
        if hypot(x - start_x, y - start_y) >= 36 or not (91 <= x <= 165 and 112 <= y <= 170):
            return False
        if self.axis is None:
            dx, dy = x - start_x, y - start_y
            if max(abs(dx), abs(dy)) < 7:
                return True
            self.axis = int(abs(dy) > abs(dx))
            self.turn = self.contact[self.axis]
        position = (x, y)[self.axis]
        span = position - self.turn
        if self.direction and span * self.direction > 0:
            self.turn = position
        elif abs(span) >= 7:
            direction = 1 if span > 0 else -1
            self.direction = direction
            self.strokes += 1
            self.turn = position
        return True

    def head_offset(self, now: float, *, calm: bool = False, settling: bool = False) -> float:
        if self.contact is None and not settling:
            return 0.0
        # Mouse reversal is discrete; the body follows it over several
        # presentation frames. Release starts from the current deflection.
        dt=0.0 if self.offset_at is None else max(0.0,min(.2,now-self.offset_at))
        self.offset_at=now
        target = 0.0 if settling else self.direction * (.29 if calm else .72)
        tau = .06 if settling else .09
        self.offset+=(target-self.offset)*(1-exp(-dt/tau))
        return self.offset

    def release(self) -> bool:
        self.contact = None
        return self.strokes > 0


@dataclass(frozen=True)
class Companion:
    action: Action = Action.NONE
    started_at: float = 0.0
    feed_available_at: float = 0.0
    head_clicks: tuple[float, ...] = ()
    touching_head: bool = False
    strokes: int = 0
    last_stroke_at: float = 0.0
    sleep_until: float | None = None
    wake_into: Action = Action.NONE
    next_habit_at: float = 0.0
    habit_index: int = 0
    settled_for: float | None = None
    after: tuple[Action, ...] = ()
    tickle_requests: int = 0
    tickle_guard_early: bool = False
    next_story_at: float = 0.0
    story_index: int = 0
    habit_interval: float = HABIT_INTERVAL
    story_interval: float = STORY_INTERVAL
    blink_period: float = 4.4
    wake_duration: float = DURATIONS[Action.WAKE]
    brush_exit_duration: float = DURATIONS[Action.BRUSH_EXIT]
    peek_from_belly: bool = False
    release_duration: float = DURATIONS[Action.RELEASE]
    # WATER_THANKS and REST_CLOSE are also used by actual reminders.
    cup_outro: bool = False
    wake_touch_at: float | None = None

    @property
    def meal_in_progress(self) -> bool:
        return self.action == Action.FEED or self.action == Action.WAKE and self.wake_into == Action.FEED

    @classmethod
    def new(cls, now: float) -> Companion:
        return cls(started_at=now, next_habit_at=now + HABIT_INTERVAL, next_story_at=now + STORY_IDLE_DELAY)


def begin(state: Companion, action: Action, now: float, after: tuple[Action, ...] | None = None,
          *, cup_outro: bool = False) -> Companion:
    return replace(state, action=action, started_at=now, touching_head=False, cup_outro=cup_outro,
                   sleep_until=None, wake_into=Action.NONE, wake_duration=DURATIONS[Action.WAKE], wake_touch_at=None,
                   release_duration=DURATIONS[Action.RELEASE],
                   after=DEFAULT_ENDINGS.get(action, ()) if after is None else after,
                   tickle_requests=1 if action == Action.TICKLE else 0,
                   tickle_guard_early=False,
                   peek_from_belly=action == Action.PEEK and state.action == Action.BELLY_GUARD)


def wake(state: Companion, now: float, into: Action = Action.NONE) -> Companion:
    return replace(begin(state, Action.WAKE, now), wake_into=into)


def touch_head(state: Companion, now: float, held: bool = True) -> Companion:
    if state.meal_in_progress:
        return state
    if state.action in {Action.WAKE, Action.SLEEP}:
        if state.action == Action.SLEEP:
            state = wake(state, now)
        return replace(state, wake_into=Action.PET, touching_head=held, strokes=0,
                       last_stroke_at=now, wake_touch_at=now if held else None)
    clicks = tuple(t for t in state.head_clicks if now - t <= 1.1) + (now,)
    if len(clicks) >= 3:
        if state.action == Action.PROTECT:
            return replace(state, head_clicks=clicks[-3:])
        return replace(begin(state, Action.PROTECT, now), head_clicks=clicks[-3:])
    if state.action == Action.PET:
        return replace(state, head_clicks=clicks, touching_head=held)
    return replace(begin(state, Action.PET, now), head_clicks=clicks,
                   touching_head=held, strokes=0, last_stroke_at=now)


def stroke_head(state: Companion, now: float) -> Companion:
    if not state.touching_head or state.action not in {Action.PET, Action.WAKE}:
        return state
    if now - state.last_stroke_at < 0.1:
        return state
    return replace(state, strokes=min(6, state.strokes + 1), last_stroke_at=now)


def boop(state: Companion, now: float) -> Companion:
    if state.meal_in_progress or state.action == Action.BOOP:
        return state
    if state.action == Action.SLEEP:
        return wake(state, now, Action.BOOP)
    if state.action == Action.WAKE:
        return replace(state, wake_into=Action.BOOP)
    return begin(state, Action.BOOP, now)


def release_head(state: Companion, now: float, *, work_mode: bool = False,
                 cancelled_press_at: float | None = None) -> Companion:
    if cancelled_press_at is not None:
        clicks = state.head_clicks
        if clicks and clicks[-1] == cancelled_press_at:
            clicks = clicks[:-1]
        state = replace(state, touching_head=False, head_clicks=clicks, strokes=0, wake_touch_at=None)
        if state.action == Action.WAKE and state.wake_into == Action.PET:
            return replace(state, wake_into=Action.NONE)
        return begin(state, Action.RELEASE, now) if state.action == Action.PET else state
    if state.action == Action.WAKE:
        next_action = Action.RELEASE if state.wake_into == Action.PET else state.wake_into
        return replace(state, touching_head=False, wake_into=next_action, wake_touch_at=None)
    if state.action != Action.PET:
        return replace(state, touching_head=False)
    # The touch can begin before the visible PET pose, during the wake film.
    held_for = now - (state.wake_touch_at if state.wake_touch_at is not None else state.started_at)
    comfortable = state.strokes >= 2 or held_for >= 1.5
    if work_mode and held_for < 0:
        # A re-touch released while the previous pose is still unwinding.
        comfortable = False
    action = (Action.WORK_CUDDLE if work_mode else Action.CUDDLE) if comfortable else Action.RELEASE
    return replace(begin(state, action, now), strokes=state.strokes)


def feed(state: Companion, now: float) -> Companion:
    if state.action in {Action.FEED, Action.FULL}:
        return state
    if state.action == Action.WAKE:
        return replace(state, wake_into=Action.FEED)
    if state.action == Action.SLEEP:
        return wake(state, now, Action.FEED)
    if now < state.feed_available_at:
        return begin(state, Action.FULL, now)
    return replace(begin(state, Action.FEED, now),
                   feed_available_at=now + FEED_SECONDS + FEED_COOLDOWN)


def sleep(state: Companion, now: float, seconds: float | None = None) -> Companion:
    if seconds is not None and seconds <= 0:
        raise ValueError("Sleep duration must be positive")
    if state.action == Action.SLEEP:
        return state
    return replace(begin(state, Action.SLEEP, now),
                   sleep_until=None if seconds is None else now + seconds)


def highfive(state: Companion, now: float) -> Companion:
    if state.meal_in_progress or state.action in {Action.HIGHFIVE, Action.CONTACT}:
        return state
    if state.action == Action.WAKE:
        return replace(state, wake_into=Action.HIGHFIVE)
    if state.action == Action.SLEEP:
        return wake(state, now, Action.HIGHFIVE)
    return begin(state, Action.HIGHFIVE, now)


def play(state: Companion, action: Action, now: float) -> Companion:
    if action not in {Action.TICKLE, Action.DANCE}:
        raise ValueError("Unsupported play action")
    if state.action == Action.TICKLE and action == Action.TICKLE:
        if state.tickle_requests == 3:
            return state
        return replace(state, tickle_requests=state.tickle_requests + 1,
                       tickle_guard_early=(state.tickle_requests == 2
                                          and now < state.started_at + TICKLE_GUARD_JOIN))
    if state.meal_in_progress or state.action in {Action.TICKLE, Action.DANCE, Action.BELLY_GUARD, Action.PEEK}:
        return state
    if state.action == Action.WAKE:
        return replace(state, wake_into=action)
    if state.action == Action.SLEEP:
        return wake(state, now, action)
    return begin(state, action, now)


def balance_hat(state: Companion, now: float) -> Companion:
    if state.meal_in_progress or state.action in {Action.BALANCE, Action.CAP_GUARD, Action.PROTECT}:
        return state
    if state.action == Action.WAKE:
        return replace(state, wake_into=Action.BALANCE)
    if state.action == Action.SLEEP:
        return wake(state, now, Action.BALANCE)
    return begin(state, Action.BALANCE, now)


def guard_hat(state: Companion, now: float) -> Companion:
    if state.meal_in_progress or state.action in {Action.CAP_GUARD, Action.PROTECT}:
        return state
    if state.action == Action.WAKE:
        return replace(state, wake_into=Action.CAP_GUARD)
    if state.action == Action.SLEEP:
        return wake(state, now, Action.CAP_GUARD)
    return begin(state, Action.CAP_GUARD, now)


def greet(state: Companion, now: float, favorite: str, variant: int = 0) -> Companion:
    invitation = preferred_invitation(favorite)
    return begin(state, (Action.GREET, Action.WAVE, Action.NOD)[variant % 3], now, (invitation,))


def preferred_invitation(favorite: str) -> Action:
    return {"pet": Action.NUZZLE, "highfive": Action.HIGHFIVE, "fetch": Action.INVITE_PLAY,
            "dance": Action.INVITE_DANCE, "work": Action.WORK_BREATHE}.get(favorite, Action.NUZZLE)


def on_raised_palm(x: float, y: float) -> bool:
    # Allow the fingers to sway between the entrance and the side glance,
    # without including the eye and cheek behind the hand.
    return ((x*192 - 51.5)/15)**2 + ((y*208 - 91)/19)**2 <= 1


def waiting_for_palm(state: Companion, now: float) -> bool:
    return state.action == Action.HIGHFIVE and 0.4 <= now - state.started_at < HIGHFIVE_LOWER_AT


def meet_palm(state: Companion, now: float, x: float, y: float, *, held_palm: bool = False) -> Companion:
    ready = state.action == Action.HIGHFIVE if held_palm else waiting_for_palm(state, now)
    if ready and on_raised_palm(x, y):
        return begin(state, Action.CONTACT, now)
    return state


def action_duration(state: Companion) -> float:
    if state.action == Action.WAKE:
        return state.wake_duration
    if state.action == Action.BRUSH_EXIT:
        return state.brush_exit_duration
    if state.action == Action.RELEASE:
        return state.release_duration
    if state.action == Action.TICKLE and state.tickle_guard_early:
        return TICKLE_GUARD_JOIN
    return DURATIONS[state.action]


def advance(state: Companion, now: float) -> Companion:
    if state.action == Action.SLEEP:
        return wake(state, now) if state.sleep_until is not None and now >= state.sleep_until else state
    if state.action == Action.BRUSH:
        return state
    if state.action == Action.PET and state.touching_head:
        return state
    if state.action == Action.NONE:
        return state
    duration = action_duration(state)
    if now < state.started_at + duration:
        return state
    if state.action == Action.PET:
        return advance(begin(state, Action.RELEASE, state.started_at + DURATIONS[Action.PET]), now)
    if state.action == Action.WAKE:
        if state.wake_into == Action.FEED:
            return feed(begin(state, Action.NONE, now), now)
        if state.wake_into == Action.PET:
            return replace(begin(state, Action.PET, now), touching_head=state.touching_head,
                           wake_touch_at=state.wake_touch_at)
        if state.wake_into != Action.NONE:
            return begin(state, state.wake_into, now)
        return begin(state, Action.WAVE, now)
    if state.action == Action.TICKLE and state.tickle_requests >= 3:
        # The two films share tickle[53] / guard[9]. A late request after
        # the paws have started lowering uses the guard's standing entrance.
        joined_at = state.started_at + duration
        if state.tickle_guard_early:
            joined_at -= BELLY_GUARD_JOIN
        return advance(begin(state, Action.BELLY_GUARD, joined_at), now)
    if state.after:
        ended_at = state.started_at + duration
        closing_cup = state.after[0] == Action.REST_CLOSE and (state.action == Action.CUP_WAIT or state.cup_outro)
        following = begin(state, state.after[0], ended_at, state.after[1:], cup_outro=closing_cup)
        return advance(following, now)
    return begin(state, Action.NONE, now)


def autonomous(state: Companion, now: float, allowed: bool, familiar: bool = False, favorite: str = "pet",
               choice: Action | None = None, story_choice: Action | None = None,
               habit_seconds: float | None = None, story_seconds: float | None = None) -> Companion:
    habit_seconds = state.habit_interval if habit_seconds is None else habit_seconds
    story_seconds = state.story_interval if story_seconds is None else story_seconds
    if not allowed or state.action != Action.NONE or now < state.next_habit_at:
        return state
    if familiar and now >= state.next_story_at:
        invitation = preferred_invitation(favorite)
        action = story_choice or (Action.HAT_TILT, Action.BAG_SEARCH, invitation)[state.story_index % 3]
        return replace(begin(state, action, now), next_story_at=now + story_seconds,
                       next_habit_at=now + habit_seconds, story_index=state.story_index + 1)
    action = choice or HABITS[state.habit_index % len(HABITS)]
    return replace(begin(state, action, now), next_habit_at=now + habit_seconds,
                   habit_index=state.habit_index + 1)


def postpone_habits(state: Companion, now: float) -> Companion:
    return replace(state, next_habit_at=now + state.habit_interval,
                   next_story_at=max(state.next_story_at, now + STORY_IDLE_DELAY))


BLINK_CYCLE_OFFSETS = (0.0, 0.3, -0.4, 0.5, -0.2, 0.1, -0.5, 0.2)


def blink_phase(now: float, period: float, variable: bool) -> float:
    phase = now % period
    if variable:
        phase = now % (period * len(BLINK_CYCLE_OFFSETS))
        for offset in BLINK_CYCLE_OFFSETS:
            duration = period + offset
            if phase < duration:
                break
            phase -= duration
    return phase


def idle_frame(now: float, period: float = 4.4, variable: bool = False) -> int:
    phase = blink_phase(now, period, variable)
    for end, frame in ((0.13, 3), (0.30, 4), (1.2, 5), (period*0.55, 0), (period*0.82, 1), (period, 2)):
        if phase < end:
            return frame
    return 0


def pose_for(state: Companion, now: float) -> Pose | None:
    if state.action in {Action.REST_OFFER, Action.REST_CLOSE, Action.REST_START, Action.REST_STRETCH,
                        Action.WATER_OFFER, Action.TOILET_OFFER, Action.LOOK_FAR_OFFER,
                        Action.WATER_THANKS, Action.WATER_SIP,
                        Action.CUP_ENTER, Action.CUP_STEADY, Action.CUP_WAIT, Action.GIFT_INVITE,
                        Action.WORK_BEGIN, Action.WORK_END, Action.POUCH_INVITE}:
        return Pose("idle", 0)
    age = max(0.0, now - state.started_at)
    action = state.action
    if action == Action.NONE:
        return None
    if action == Action.PET:
        if age < 0.35:
            return Pose("petting", min(2, int(age / 0.14)))
        return Pose("petting", 3 if state.strokes >= 2 else 2)
    if action == Action.RELEASE:
        return Pose("petting", (3, 4, 5)[min(2, int(age / 0.27))])
    if action in {Action.CUDDLE, Action.WORK_CUDDLE}:
        return Pose("petting", 3)
    if action == Action.BRUSH:
        return Pose("petting", 3)
    if action == Action.BRUSH_EXIT:
        return Pose("petting", 5)
    if action in {Action.BOOP, Action.BODY_TAP}:
        return Pose("idle", 0)
    if action == Action.FEED:
        sequence = (0, 1, 2, 3, 4, 5, 4, 5, 6, 7)
        return Pose("feeding", sequence[min(9, int(age / 0.54))])
    if action == Action.SLEEP:
        if age < 1.5:
            return Pose("sleep", min(2, int(age / 0.5)))
        return Pose("sleep", (3, 4, 5, 4)[int((age - 1.5) / 0.6) % 4])
    if action == Action.WAKE:
        return Pose("sleep", 6 if age < 0.75 else 7)
    if action == Action.HIGHFIVE:
        if 1.8 <= age < 2.5:
            return Pose("social", 4)
        return Pose("highfive", 0 if age < 0.3 else 1 if age < 2.5 else 2)
    if action == Action.CONTACT:
        return Pose("highfive", min(5, 3 + int(age / 0.36)))
    if action == Action.BAG:
        return Pose("feeding", (0, 1, 0)[min(2, int(age / 0.54))])
    if action == Action.WAVE:
        return Pose("happy", int(age / 0.15) % 4)
    if action == Action.TICKLE:
        return Pose("petting", 3)
    if action in {Action.DANCE, Action.INVITE_DANCE}:
        return Pose("happy", 1)
    if action == Action.BALANCE:
        return Pose("social", 6)
    if action == Action.CAP_GUARD:
        return Pose("protect_hat", min(5, int(age / 0.2)))
    if action == Action.WORK_BREATHE or action in IDLE_PERFORMANCES:
        return Pose("idle", 0)
    if action == Action.WORK_NAP:
        return Pose("sleep", 2 if age < 0.6 else 3 if age < 7.3 else 7)
    if action in {Action.WORK_STRETCH, Action.BREAK_STRETCH}:
        return Pose("happy", 1 if 0.4 <= age < 2.5 else 0)
    if action == Action.HAPPY_WIGGLE:
        return Pose("happy", int(age/0.3) % 2)
    if action == Action.SHY_GLANCE:
        return Pose("petting", 3 if age < 0.9 else 4)
    if action == Action.PROUD_ORANGE:
        return Pose("petting", 2) if 0.2 <= age < 0.8 else Pose("idle", 0)
    social = {Action.NUZZLE: 1, Action.BELLY_GUARD: 2, Action.PEEK: 3,
              Action.NOD: 5, Action.MIRROR_NOD: 5, Action.HAT_TILT: 6, Action.GREET: 7}
    if action in social:
        return Pose("social", social[action])
    if action in {Action.INVITE_PLAY, Action.WRONG_ITEM}:
        return Pose("fetch", 1)
    if action == Action.BAG_SEARCH:
        return Pose("feeding", 0 if age < 0.4 else 1)
    if action == Action.STOW:
        return Pose("feeding", 1 if age < 0.4 else 0)
    clip = {Action.HAT: "adjust_hat", Action.PROTECT: "protect_hat", Action.FULL: "full"}[action]
    return Pose(clip, min(5, int(age / (DURATIONS[action] / 6))))


@dataclass(frozen=True)
class Gaze:
    x: float = 0.0
    y: float = 0.0
    direction: int | None = None
    last_seen_at: float = 0.0
    head_ready_at: float = 0.0
    eyes: tuple[float, float] | None = None


def follow_near_face(state: Gaze, x: float, y: float, dt: float, now: float) -> Gaze | None:
    """A close pointer moves the eyes, without selecting an eight-way head pose."""
    distance = ((x - 96) / 53) ** 2 + ((y - 76) / 34) ** 2
    if distance > (1.16 if state.eyes is not None else 1.0):
        return None
    target = (max(-2.6, min(2.6, (x - 96) * 0.062)),
              max(-1.7, min(2.0, (y - 60) * 0.070)))
    eyes = target
    if state.eyes is not None:
        weight = 1 - exp(-max(0.0, min(dt, 0.1)) / 0.022)
        eyes = tuple(a + (b - a) * weight for a, b in zip(state.eyes, target))
    return Gaze(last_seen_at=now, eyes=eyes)


def follow_gaze(state: Gaze, dx: float, dy: float, dt: float, now: float, *, responsive: bool = True) -> Gaze:
    near = hypot(dx, dy) <= 330.0
    target_x = max(-1.0, min(1.0, dx / 150.0)) if near else 0.0
    target_y = max(-1.0, min(1.0, dy / 130.0)) if near else 0.0
    # A slower return prevents the gaze snapping back as the pointer leaves.
    follow_tau, return_tau = (0.075, 0.32) if responsive else (0.22, 0.42)
    weight = 1.0 - exp(-max(0.0, min(dt, 0.1)) / (follow_tau if near else return_tau))
    x = state.x + (target_x - state.x) * weight
    y = state.y + (target_y - state.y) * weight
    magnitude = hypot(x, y)
    angle = atan2(x, -y) * 4 / pi
    direction = None if magnitude < (0.16 if state.direction is not None else 0.26) else round(angle) % 8
    if state.direction is not None and direction is not None:
        distance = abs((angle - state.direction + 4) % 8 - 4)
        if distance <= 0.68:
            direction = state.direction
    ready = state.head_ready_at
    if direction != state.direction:
        if not responsive:
            ready = now + 0.22
        elif state.direction is None and direction is not None and direction % 2 == 0:
            ready = now + 0.07
        else:
            ready = now
    return Gaze(x=x, y=y, direction=direction, last_seen_at=now if near else state.last_seen_at,
                head_ready_at=ready)


@dataclass(frozen=True)
class Tease:
    side: int = 0
    turns: tuple[float, ...] = ()
    available_at: float = 0.0


def follow_tease(state: Tease, dx: float, dy: float, now: float, allowed: bool) -> tuple[Tease, bool]:
    if not allowed or not (-75 <= dy <= 100) or abs(dx) > 210 or now < state.available_at:
        return replace(state, side=0, turns=()), False
    side = 1 if dx > 30 else -1 if dx < -30 else state.side
    turns = tuple(t for t in state.turns if now - t <= 1.4)
    if side != state.side and state.side != 0:
        turns += (now,)
    if len(turns) >= 3:
        return Tease(available_at=now + 30.0), True
    return replace(state, side=side, turns=turns), False
