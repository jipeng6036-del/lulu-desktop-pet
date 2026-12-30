"""Coordinate reminder timing, presentation, and explicit user responses."""

from dataclasses import replace
from datetime import datetime
from math import ceil
import logging
import time
import tkinter as tk

from lulu_pet.companion import IDLE_PERFORMANCES, Action, begin, postpone_habits, sleep, wake
from lulu_pet.companion_policy import CompanionPolicy
from lulu_pet.life_reminders import CALENDAR_KINDS, INTERVAL_KINDS, SNOOZE_SECONDS, ReminderScheduler, day_label
from lulu_pet.pet_state import PetMood, record_interaction
from lulu_pet.rest_session import RestPhase
from lulu_pet.session_presence import SessionPresence

LOGGER = logging.getLogger(__name__)
PREVIEW_ERROR = "预览暂时无法显示，请点击「预览提醒」重试"


def _countdown(seconds):
    # Shifting a deadline across sleep can add a sub-microsecond residue.
    # Match datetime precision for display only. A live timer stays above 0.
    shown = max(1, ceil(round(seconds, 6))) if seconds > 0 else 0
    minutes, seconds = divmod(shown, 60)
    return f"{minutes:02d}:{seconds:02d}"


def _interval_label(options, local, seconds, period, *, muted, frozen, active):
    if seconds is None:
        return "关闭"
    if muted:
        return "免打扰中"
    if frozen:
        return _countdown(seconds) if active else "时段外"
    if active and seconds <= 0:
        return "已到时间"
    due, restarted = options.interval_forecast(local, seconds, period)
    if due is None:
        return "间隔过长"
    clock = due.strftime("%H:%M")
    offset = (due.date() - local.date()).days
    if restarted:
        return f"{day_label(local, offset)} · 约 {clock}"
    when = f"明天 {clock}" if offset else f"约 {clock}"
    return f"{_countdown(seconds)} · {when}"


class LifeReminderController:
    def __init__(self, owner, now, wall, presence=None, *, clock=None):
        self.owner = owner
        self._clock = clock if clock is not None else lambda: time.monotonic()
        self.model = ReminderScheduler(now, wall, owner.preferences.life_reminders, owner.preferences.reminder_state,
                                       rest_minutes=owner.work_buddy.break_minutes, rest_enabled=owner.state.work_mode)
        self.presence = presence or SessionPresence()
        self.prompt = self.panel = None
        self.preview = None
        self.offering = False
        self.offer_action = None
        self.prepare_seconds = 0
        self.has_cup = False
        self.water_reply = None
        self.water_replies = 0
        self.away = self.away_settled = False
        self.next_checkpoint = now + 60
        self.saved_revision = self.model.revision
        self.prompt_retry_at = float("-inf")
        self.manual_until = now
        self.confirmation = None
        self._last_record_click = None
        self.requested_rest = None
        self.requested_away = False
        self._paused_rest_remaining = None
        self.rest_resumed_until = float("-inf")

    def panel_visible(self):
        return bool(self.panel and self.panel.window.winfo_exists() and self.panel.window.winfo_viewable())

    def snapshot(self, now, wall):
        paused_rest = self._paused_rest_remaining if self.owner.state.work_mode else None
        return self.model.snapshot(now, wall, paused_rest=paused_rest)

    def _clock_paused(self, now):
        owner = self.owner
        return CompanionPolicy.reminder_clock_paused(
            paused=owner.state.paused, quiet_mode=owner.state.quiet_mode,
            hidden=owner.hidden, away=self.away, session_available=self.presence.available(now))

    def recover_clock(self, now, wall=None, local=None):
        # User input may arrive before the first timer after sleep. Account
        # for that gap while the old deadlines still own it.
        wall = time.time() if wall is None else wall
        if self.model.recovery_due(now, wall):
            local = datetime.fromtimestamp(wall) if local is None else local
            self._advance_clock(now, wall, local, blocked=True, paused=self._clock_paused(now))

    def sync_rest(self, now, *, wall=None, local=None):
        owner = self.owner
        minutes = owner.work_buddy.break_minutes
        enabled = owner.state.work_mode and not owner.rest_pause_var.get()
        changed = minutes != self.model.rest_minutes or enabled != self.model.rest_enabled
        if changed:
            self.recover_clock(now, wall, local)
        due = owner.work_buddy.next_break_at
        # A local pause suppresses just this reminder. Retain a duration so
        # a concurrent quiet, away or global pause cannot shift it twice.
        if not owner.state.work_mode or not minutes:
            self._paused_rest_remaining = None
        elif self._paused_rest_remaining is not None and self.model.interval_restart_pending:
            # Locally paused rest is absent from the scheduler's due list.
            # It must observe the same fresh cycle as the other reminders.
            self._paused_rest_remaining = minutes * 60
        elif not enabled and (changed or self._paused_rest_remaining is None):
            remaining = self.model.remaining("rest", now) if minutes == self.model.rest_minutes else None
            self._paused_rest_remaining = minutes * 60 if remaining is None else remaining
        self.model.configure(self.model.options, now, rest_minutes=minutes, rest_enabled=enabled)
        if changed and enabled:
            if self._paused_rest_remaining is not None:
                self.model.align_rest_deadline(self.model.interval_time(now) + self._paused_rest_remaining)
                self._paused_rest_remaining = None
            elif not self.model.paused:
                self.model.align_rest_deadline(due)
            owner.work_buddy = replace(owner.work_buddy, next_break_at=self.model.next_due("rest"))
        # Either settings or the right-click menu can remove the last row.
        # Settle the answers now, before another reminder can take its place.
        if self.offering and not self.model.pending:
            self._resolve_offer(now, interrupted=self.model.paused or self._clock_paused(now))

    def _advance_clock(self, now, wall, local, **flags):
        cycle = self.model.interval_cycle
        issued = self.model.advance(now, wall, local, **flags)
        # A locally paused break has no deadline in the scheduler. Rebase
        # it even if a whole closed period elapsed between two samples.
        if self._paused_rest_remaining is not None and (
                self.model.interval_restart_pending or cycle != self.model.interval_cycle):
            self._paused_rest_remaining = self.model.rest_minutes * 60
        return issued

    def _awaiting_response(self):
        return bool(self.offering and self.model.pending and self.model.presented_at is not None)

    def _publish_offer(self, token):
        publish = getattr(getattr(self.owner, "tray", None), "set_reminder_offer", None)
        if publish is not None:
            publish(token)

    def cover_prompt(self):
        """Hide controls, retaining only a batch that has actually been shown."""
        if not self._awaiting_response():
            return False
        if self.prompt is not None and self.prompt.visible:
            self.prompt.hide()
        return True

    def _advance_editor_clock(self, now, wall):
        # Input can run before the first timer after expiry, midnight or
        # the end of a work period. Honour answers before an early return
        # or the next tick could mistake a completed batch for an interruption.
        paused = self._clock_paused(now)
        self._advance_clock(now, wall, self.model.local_at(wall), blocked=not self._awaiting_response(),
                            paused=paused)
        if self.offering and not self.model.pending:
            self._resolve_offer(now, interrupted=paused)

    def tick(self, now, wall=None, local=None):
        owner = self.owner
        wall = time.time() if wall is None else wall
        local = datetime.fromtimestamp(wall) if local is None else local
        self.sync_rest(now, wall=wall, local=local)
        paused = self._clock_paused(now)
        own_action = self.offering and (owner.companion.action == self.offer_action or
                                      owner.companion.action == Action.WAKE and owner.companion.wake_into == self.offer_action)
        idle = (owner.companion.action in IDLE_PERFORMANCES or owner.companion.action in {Action.NONE, Action.POUCH_INVITE}
                or owner.companion.action == Action.SLEEP and owner.companion.sleep_until is None)
        game_active = getattr(owner, "game_busy", owner.fetch_game is not None)
        blocked = CompanionPolicy.reminder_presentation_blocked(
            interacting=owner.drag_offset is not None or game_active or owner.pet_toss is not None,
            settings_visible=owner._settings_visible(), panel_visible=self.panel_visible(),
            menu_open=owner.menu.winfo_ismapped(), rest_idle=owner.rest_session.phase == RestPhase.IDLE,
            returning=owner.return_target is not None, manual_waiting=now < self.manual_until,
            action_available=idle or own_action, already_shown=self._awaiting_response())
        issued = self._advance_clock(now, wall, local, blocked=blocked, paused=paused, game_active=game_active)
        if paused or self.model.pending or self._preview_busy(now):
            self.close_preview()
        if self.model.rest_enabled:
            owner.work_buddy = replace(owner.work_buddy, next_break_at=self.model.next_due("rest"))
        if self.offering and not self.model.pending:
            self._resolve_offer(now, interrupted=paused or blocked)
        if issued:
            self._start_offer(issued, now)
        if self.offering and not paused and not blocked:
            if (self._awaiting_response() or self.offer_action is None
                    or owner.companion.action == self.offer_action
                    and now-owner.companion.started_at >= self.prepare_seconds):
                self._show_prompt(now)
        if self.away and not self.away_settled and owner.companion.action == Action.NONE:
            self.away_settled = True
            if owner.nest_enabled and owner.nest_position is not None:
                owner._begin_nest_rest(now, None)
            else:
                owner.companion = sleep(owner.companion, now)
        self.refresh_panel(now, wall, local)
        if self.model.revision != self.saved_revision or now >= self.next_checkpoint:
            self.persist(now)

    def persist(self, now):
        self.owner._persist_preferences()
        self.saved_revision = self.model.revision
        self.next_checkpoint = now + 60

    def _start_offer(self, kinds, now):
        owner = self.owner
        self.water_reply = None
        self.requested_rest = None
        self.requested_away = False
        offers = {
            "water": (Action.WATER_OFFER, 1.2),
            "move": (Action.TOILET_OFFER, 3.0),
            "toilet": (Action.TOILET_OFFER, 3.0),
            "look_far": (Action.LOOK_FAR_OFFER, 1.2),
            "rest": (Action.REST_OFFER, 5.4),
        }
        self.offer_action, self.prepare_seconds = next((offer for kind, offer in offers.items() if kind in kinds), (None, 0))
        self.has_cup = self.offer_action in {Action.WATER_OFFER, Action.REST_OFFER}
        self.offering = True
        if self.offer_action is None:
            return
        owner._show_interaction(now, keep_life=True, paint=False)
        owner.state = replace(record_interaction(owner.state, now), mood=PetMood.IDLE)
        owner.happy_until = 0
        owner.companion = wake(owner.companion, now, self.offer_action) if owner.companion.action == Action.SLEEP else begin(owner.companion, self.offer_action, now)

    def _show_prompt(self, now):
        if not self.model.pending or now < self.prompt_retry_at:
            return
        if now >= self.model.expires_at:
            self.model.presented(now)
            return
        # The tray can also answer part of a batch between timer ticks.
        # Do not redraw the unanswered rows over an open menu or editor.
        if self.owner.menu.winfo_ismapped() or self.owner._settings_visible() or self.panel_visible():
            self.cover_prompt()
            return
        try:
            options = self.model.options
            if self.prompt is not None and (self.prompt.standard != options.standard_window
                                             or self.prompt.display_size != options.display_size
                                             or self.prompt.display_position != options.display_position):
                self.prompt.close()
                self.prompt = None
            if self.prompt is None:
                from lulu_pet.reminder_window import ReminderWindow
                self.prompt = ReminderWindow(self.owner.root, self.respond, standard=options.standard_window,
                                             display_size=options.display_size,
                                             display_position=options.display_position,
                                             asset_root=self.owner.asset_root, on_dismiss=self._dismiss_prompt)
            self.prompt.show(self.model.pending, self.model.offer_token,
                             self.owner.region.display(self.owner.display_id).work, self.model.options.private_toilet,
                             snooze_choices={kind: self.model.snooze_choices(kind, now)
                                             for kind in self.model.pending if kind in CALENDAR_KINDS})
            if self.model.presented(now):
                self._publish_offer(self.model.offer_token)
        except (OSError, tk.TclError) as error:
            # Keep the same pending offer and its expiry. Only a successful
            # show may start the user's response time.
            self.prompt_retry_at = now + 2
            if self.prompt is not None:
                self.prompt.close()
                self.prompt = None
            LOGGER.warning("Will retry the reminder window: %s", error)

    def _finish_offer(self, now, interrupted=False, after=()):
        owner = self.owner
        self._publish_offer(None)
        if self.prompt:
            self.prompt.hide()
        if self.offering:
            if owner.companion.action == self.offer_action:
                if self.has_cup and not interrupted and now-owner.companion.started_at >= self.prepare_seconds:
                    if self.water_reply:
                        owner.companion = begin(owner.companion, self.water_reply, now, (Action.REST_CLOSE, *after))
                    else:
                        owner.companion = begin(owner.companion, Action.REST_CLOSE, now, after)
                else:
                    if owner.animator:
                        owner.animator.finish_ground(now)
                    owner.companion = begin(owner.companion, after[0] if after else Action.NONE, now, after[1:])
            elif owner.companion.action == Action.WAKE and owner.companion.wake_into == self.offer_action:
                owner.companion = replace(owner.companion, wake_into=Action.NONE)
            # Dismissing a reminder is not a manual interaction. In
            # particular, the pause command that interrupted it still owns
            # the frozen presentation clock.
            owner.state = replace(owner.state, mood=PetMood.IDLE, last_interaction_at=now, rest_until=None)
            owner.companion = replace(postpone_habits(owner.companion, now), settled_for=owner.state.last_interaction_at)
        self.offering = False
        self.water_reply = None
        self.requested_rest = None
        self.requested_away = False

    def _resolve_offer(self, now, interrupted=False):
        owner = self.owner
        rest = None if interrupted else self.requested_rest
        away = self.requested_away and not rest and not interrupted
        cup_ready = (self.has_cup and owner.companion.action == self.offer_action
                     and now-owner.companion.started_at >= self.prepare_seconds)
        self._finish_offer(now, interrupted, after=(Action.WAVE,) if away else ())
        if away:
            self.away, self.away_settled = True, False
        if rest and owner.rest_session.phase == RestPhase.IDLE:
            rest_due = self.model.next_due("rest")
            if rest == "move":
                owner._start_rest_now(work_break=False)
            else:
                owner._start_rest_now()
            if rest_due is not None:
                self.model.align_rest_deadline(rest_due)
                owner.work_buddy = replace(owner.work_buddy, next_break_at=rest_due)
            if cup_ready:
                owner.companion = begin(owner.companion, Action.REST_START, now)
                owner.rest_session.settle_after = 3.9

    def on_manual_interaction(self, now):
        self.close_preview()
        self.model.interrupt()
        self._finish_offer(now, interrupted=True)
        if self.owner.companion.action in {Action.WATER_THANKS, Action.WATER_SIP, Action.REST_CLOSE}:
            if self.owner.animator:
                self.owner.animator.finish_ground(now)
            self.owner.companion = begin(self.owner.companion, Action.NONE, now)
        self.away = self.away_settled = False
        self.manual_until = now + 2
        if self.model.paused:
            wall = time.time()
            self._advance_clock(now, wall, datetime.fromtimestamp(wall), blocked=True,
                                paused=self.owner.state.quiet_mode or self.owner.hidden or not self.presence.available(now))

    def respond(self, kind, response, token):
        return self._respond_many((kind,), response, token)

    def _dismiss_prompt(self, kinds, token):
        self._respond_many(kinds, "skip", token)

    def respond_all(self, response, *, token=None):
        if token is not None and not self._awaiting_response():
            return False
        return self._respond_many(self.model.pending, response, self.model.offer_token if token is None else token)

    def _respond_many(self, kinds, response, token):
        # Resolve an entire window close before repainting. A failed redraw
        # between rows must not undo the user's decision to skip them all.
        now = self._clock()
        if token != self.model.offer_token or not self.model.pending:
            return False
        # A date change can retire only part of the displayed batch. Sample
        # both clocks before checking snoozes, without painting between rows.
        wall = time.time()
        paused = self._clock_paused(now)
        self._advance_clock(now, wall, self.model.local_at(wall), paused=paused)
        if not self.model.pending:
            if self.offering:
                self._resolve_offer(now, interrupted=paused)
            self.persist(now)
            return False
        if response in SNOOZE_SECONDS:
            # The tray can answer several rows at once. A calendar snooze
            # can also become unavailable between mouse-down and release.
            kinds = tuple(kind for kind in kinds if response in self.model.snooze_choices(kind, now))
        accepted = tuple(kind for kind in kinds if self.model.respond(kind, response, now, token))
        if not accepted:
            if self.model.presented_at is not None:
                self._show_prompt(now)
            if self.model.revision != self.saved_revision:
                self.persist(now)
            return False
        water_done = response == "done" and "water" in accepted
        if water_done:
            self.water_replies += 1
            self.water_reply = Action.WATER_SIP if self.water_replies % 3 == 0 else Action.WATER_THANKS
        if response == "done":
            # An explicit work break wins regardless of response order. A
            # movement-only session leaves the independent work timer alone.
            if "rest" in accepted:
                self.requested_rest = "rest"
            elif "move" in accepted and self.requested_rest is None:
                self.requested_rest = "move"
            self.requested_away |= "toilet" in accepted
        if not self.model.pending:
            self._resolve_offer(now)
        else:
            self._show_prompt(now)
        self.persist(now)
        if water_done:
            self.owner._speech_event("water_done", now, token=token)
        return True

    def _manual_cooldown(self, now):
        if self._last_record_click and now < self._last_record_click[1]:
            return self._last_record_click[0]
        return None

    def manual_done(self, kind, *, undo=False):
        now, wall = self._clock(), time.time()
        if self._manual_cooldown(now) == kind:
            return
        # Closing time can fall between pointer down and release. The
        # overview already defers prompts, but its clock continues to run.
        if self.panel_visible():
            self._advance_editor_clock(now, wall)
        else:
            self.recover_clock(now, wall)
        if self.model.interval_restart_pending:
            self.refresh_panel(now, wall)
            return
        if undo:
            if not self.model.undo_manual(kind, now):
                self.refresh_panel(now)
                return
        elif not self.model.mark_done(kind, now, manual=True):
            return
        if kind == "rest":
            self.owner.work_buddy = replace(self.owner.work_buddy, next_break_at=self.model.next_due("rest"))
        if self.offering and not self.model.pending:
            if self.requested_rest or self.requested_away:
                self._resolve_offer(now)
            else:
                self._finish_offer(now, after=(Action.NOD,))
        self.confirmation = kind, now, undo
        self._last_record_click = kind, now + .75
        self.persist(now)
        self.refresh_panel(now)

    def resume_rest(self):
        if self._paused_rest_remaining is None or not self.owner.rest_pause_var.get():
            return
        self.owner.rest_pause_var.set(False)
        self.owner._toggle_rest_pause()
        now = self._clock()
        # The manual-completion button occupies the same location. Do not
        # turn the second click of a double-click into a new full interval.
        self.rest_resumed_until = now + .75
        self.persist(now)
        self.refresh_panel(now)

    def set_mute(self, value):
        if value is None and self.model.muted_until is None:
            return
        now, wall = self._clock(), time.time()
        self.recover_clock(now, wall)
        if value == "today":
            self.model.mute_today(wall, datetime.fromtimestamp(wall))
        elif value in (30, 60):
            self.model.mute_until(wall+value*60)
        elif value is None:
            if self.model.muted_until is None or self.model.muted_until <= wall:
                return
            self.model.mute_until(None)
        else:
            raise ValueError("Unknown mute duration")
        self._finish_offer(now)
        self.tick(now, wall)

    def return_from_away(self):
        now = self._clock()
        self.owner._show_interaction(now, keep_return=True, paint=False)
        self.owner.companion = self.owner._wake_or_begin(Action.WAVE, now)
        self.owner._show_current_frame()
        self.refresh_panel(now)

    def open_panel(self, *, edit_rest=False):
        now = self._clock()
        self.owner._open_settings("reminders")
        if self.panel is None:
            return
        self.panel.select_section(edit_rest=edit_rest)
        self.refresh_panel(now)

    def _preview_busy(self, now):
        owner = self.owner
        idle = owner.companion.action == Action.NONE or (owner.companion.action == Action.SLEEP and owner.companion.sleep_until is None)
        # The work transition is held at frame zero until settings closes.
        waiting_for_settings = (owner.companion.action in (Action.WORK_BEGIN, Action.WORK_END)
                                and owner._settings_visible())
        return (owner.drag_offset is not None or getattr(owner, "game_busy", owner.fetch_game is not None)
                or owner.pet_toss is not None
                or owner.rest_session.phase != RestPhase.IDLE or owner.return_target is not None
                or (not waiting_for_settings and (now < self.manual_until or not idle)))

    def _preview_blocker(self, now):
        owner = self.owner
        if self.away:
            return "回来后，先点「我回来啦」再预览"
        if self.model.pending:
            if self._awaiting_response() and self.panel_visible():
                return "关闭设置可继续处理当前提醒，结束后即可预览"
            return "请先处理当前提醒"
        if owner.state.paused or owner.state.quiet_mode:
            return "取消暂停动作后即可预览" if owner.state.paused else "关闭安静模式后即可预览"
        if owner.hidden or not self.presence.available(now):
            return "回到当前桌面并显示噜噜后即可预览"
        if self._preview_busy(now):
            return "等噜噜结束这次互动，再点预览"
        return ""

    def open_preview(self):
        now = self._clock()
        owner = self.owner
        visible = self.panel_visible()
        if visible and self._awaiting_response():
            self._advance_editor_clock(now, time.time())
        blocker = self._preview_blocker(now)
        if visible:
            self.panel.preview_status.set(blocker)
        if blocker:
            return False
        self.close_preview()
        from lulu_pet.reminder_preview import ReminderPreview
        options = self.panel.preview_options() if visible else self.model.options
        extras = tuple(kind for kind in ("look_far", "move", *CALENDAR_KINDS) if getattr(options, kind+"_enabled"))
        return_to = None
        if visible:
            return_to = self.panel.preview_button
            focus = str(owner.root.tk.call("focus"))
            for button in self.panel.size_buttons.values():
                if focus == str(button):
                    return_to = button
                    break
        try:
            self.preview = ReminderPreview(owner.root, owner.region.display(owner.display_id).work,
                                           options.private_toilet, options.display_size,
                                           options.display_position, owner.asset_root, ("water", "toilet", "rest", *extras),
                                           on_close=self._preview_closed, return_to=return_to)
        except (OSError, tk.TclError) as error:
            LOGGER.warning("Reminder preview unavailable: %s", error)
            if visible:
                self.panel.preview_status.set(PREVIEW_ERROR)
            return False
        return True

    def _preview_closed(self, preview):
        if self.preview is preview:
            self.preview = None
            if preview.failed and self.panel_visible():
                self.panel.preview_status.set(PREVIEW_ERROR)

    def close_preview(self):
        if self.preview:
            self.preview.close()

    def calendar_preview(self, kind, draft):
        local = self.model.last_local or datetime.now().astimezone()
        return self.model.calendar_remaining(kind, local, show_next=True, draft=draft, include_time=False)

    def apply_options(self, options, interval, minutes):
        self.close_preview()
        self.confirmation = None
        now, wall = self._clock(), time.time()
        local = datetime.fromtimestamp(wall)
        self._advance_editor_clock(now, wall)
        self.model.configure(options, now)
        if (interval, minutes) != (self.owner.work_buddy.break_minutes, self.owner.rest_minutes):
            self.owner._apply_rest_settings(interval, minutes)
        self.sync_rest(now)
        self.persist(now)
        self.refresh_panel(now, wall, local)

    def refresh_panel(self, now, wall=None, local=None):
        if not self.panel_visible():
            return
        if self.panel.preview_status.get() not in ("", PREVIEW_ERROR):
            blocker = self._preview_blocker(now)
            if blocker != self.panel.preview_status.get():
                self.panel.preview_status.set(blocker)
        wall = time.time() if wall is None else wall
        local = datetime.fromtimestamp(wall) if local is None else local
        remaining = {}
        frozen = (self.away or self.owner.state.quiet_mode or self.owner.state.paused or self.owner.hidden
                  or not self.presence.value or self.model.paused)
        active = self.model.options.is_active(local)
        muted = self.model.muted_until is not None and self.model.muted_until > wall
        periods = self.model.periods()
        for kind in INTERVAL_KINDS:
            remaining[kind] = _interval_label(self.model.options, local, self.model.remaining(kind, now),
                                              periods[kind], muted=muted, frozen=frozen, active=active)
        if self._paused_rest_remaining is not None:
            remaining["rest"] = ("免打扰中" if muted else "暂停 · 时段外" if not active
                                 else "暂停 · " + _countdown(self._paused_rest_remaining))
        for kind in CALENDAR_KINDS:
            remaining[kind] = self.model.calendar_remaining(kind, local, show_next=True)
        awaiting = (self._awaiting_response() and not frozen and not muted and now < self.model.expires_at)
        if awaiting:
            # The next interval is already running, but the displayed batch
            # can still be answered. Do not show tomorrow's meal in its place.
            seconds = ceil(self.model.expires_at - now)
            for kind in self.model.pending:
                remaining[kind] = f"待处理 · 剩 {seconds} 秒"
        if self.away:
            status = "噜噜在等你回来"
        elif self.owner.state.quiet_mode or self.owner.state.paused or self.owner.hidden:
            status = "提醒已暂停"
        elif muted:
            status = "免打扰至 " + datetime.fromtimestamp(self.model.muted_until).strftime("%H:%M")
        elif awaiting:
            status = "关闭设置可继续处理，倒计时结束后提醒收起"
        elif not active:
            status = "当前不在提醒时段"
        elif not self.presence.value:
            status = "会话不可用，计时已暂停"
        elif self.owner._settings_visible():
            status = "设置已打开，计时继续，到期后暂缓展示"
        elif self._preview_busy(now) or self.owner.menu.winfo_ismapped():
            status = "等待当前互动结束，计时继续"
        else:
            status = "提醒已开启"
        can_record = active and not self.model.interval_restart_pending
        undo_kind = self.model.undoable(now) if can_record else None
        if self.confirmation:
            kind, at, undone = self.confirmation
            if now-at >= 5 or not periods[kind] or not can_record or (not undone and undo_kind != kind):
                self.confirmation = None
            elif awaiting or status in {"提醒已开启", "设置已打开，计时继续，到期后暂缓展示", "等待当前互动结束，计时继续"}:
                name = {"water": "喝水", "toilet": "起身休息", "rest": "工作休息",
                        "look_far": "远眺", "move": "起来活动"}[kind]
                status = f"已恢复{name}计时" if undone else f"已记录{name}"
        self.panel.update_status(status, remaining, self.away,
                                 muted=muted,
                                 can_record=can_record, undo_kind=undo_kind, cooldown=self._manual_cooldown(now),
                                 rest_paused=self._paused_rest_remaining is not None,
                                 rest_resumed=now < self.rest_resumed_until and self.model.rest_enabled)
        settings = self.owner.settings_window
        if settings and settings.window.winfo_exists():
            if settings.mode_status.get() != status:
                settings.mode_status.set(status)
            settings.sync_live(self.model.options, self.owner.work_buddy.break_minutes, self.owner.rest_minutes,
                               self.owner.interaction_frequency, self.owner._current_modes(), self.owner.preferences.behavior)

    def close(self):
        self.close_preview()
        if self.prompt:
            self.prompt.close()
        if self.panel:
            self.panel.close()
