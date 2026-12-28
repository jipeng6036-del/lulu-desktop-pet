from __future__ import annotations

import logging
from math import exp, hypot
import time
import tkinter as tk
from collections import OrderedDict
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import replace, fields
from datetime import date
from io import BytesIO
from itertools import islice
from pathlib import Path

try:
    from PIL import ImageTk
    from lulu_pet.animation import SpriteAnimator, breath_span
    from lulu_pet.desktop_image import (
        ALPHA_TABLE, DetailLookahead, color_key_image, prepare_actor_frame, resize_sprite, transform_sprite,
    )
except ImportError:
    ImageTk = None
    SpriteAnimator = None

from lulu_pet.asset_loader import MissingFramesError, validate_required_states
from lulu_pet.bond import Bond, award
from lulu_pet.context_menu import PetMenu
from lulu_pet.toy_window import ToyWindow
from lulu_pet.single_instance import DesktopInstance
from lulu_pet.version import APP_TITLE, QA_WINDOW_TITLE
from lulu_pet.ground_geometry import ground_anchor, nest_origin, map_anchor
from lulu_pet.gift_gesture import GIFT_FRUIT_SIZE, GiftHit, gift_foreground, gift_orange
from lulu_pet.interaction_frequency import FREQUENCIES, LABELS
from lulu_pet.dance import DanceSession
from lulu_pet.game_window import ARROW_STEPS, GameCard, GameKeys, HoopWindow, RollTargetWindow
from lulu_pet.minigames import BasketGame, Hoop, RhythmGame, RhythmPhase
from lulu_pet.precision_roll import PrecisionRoll, RollLane, RollPhase
from lulu_pet.rest_session import RestSession, RestPhase
try:
    from lulu_pet.fetch_game import Bounds, FetchGame, FetchPhase, choose_variant
    from lulu_pet.ground_game import GroundGame, GroundPhase
    from lulu_pet.pet_toss import PointerTrail, PetToss
except ImportError:
    Bounds = FetchGame = FetchPhase = None
    GroundGame = GroundPhase = None
    PetToss=PointerTrail=None
from lulu_pet.companion import (
    BACKGROUND_ACTIONS, DURATIONS, FRAME_COUNTS, IDLE_PERFORMANCES, Action, BrushSession, Companion, Gaze, Tease, action_duration, advance, autonomous, begin, feed, follow_gaze,
    follow_near_face, blink_phase,
    balance_hat, guard_hat, boop,
    follow_tease, greet, highfive, idle_frame, meet_palm, play, pose_for, postpone_habits, release_head, sleep,
    stroke_head, touch_head, wake,
)
from lulu_pet.interaction import HitZone, ear_side, hit_zone, is_hat, is_nose
from lulu_pet.movement import Motion, Point, ease_toward, is_near
from lulu_pet.motion_feel import LiveTouch, MotionFeel, MotionStyle, TouchFeel
from lulu_pet.ambient_motion import AmbientMotion, ambient_mode, emotion_frame
from lulu_pet.work_buddy import WorkBuddy
from lulu_pet.window_styles import (
    MACOS, PointerPress, bind_context_menu, bind_escape, capture_flags, desktop_pointer, focus_on_click,
    noactivate_on_hit, overlay_background, sprite_label,
)
from lulu_pet.companion_policy import CompanionPolicy
from lulu_pet.frame_pacing import InteractionTimer, frame_deadline
from lulu_pet.action_director import ActionDirector
from lulu_pet.companion import CUP_STORY_ACTIONS, WORK_ACTIONS
from lulu_pet.speech import SpeechPolicy, SpeechBubble
from lulu_pet.displays import DesktopRegion, Rect, enumerate_displays, enable_dpi_awareness, legacy_displays, map_legacy_position
from lulu_pet.pet_state import (
    PetMood,
    PetState,
    advance_emotion,
    finish_poke,
    is_resting,
    record_interaction,
    set_chase_enabled,
    set_paused,
    set_quiet_mode,
    should_start_chase,
    start_chase,
    start_poke,
    start_rest,
)
from lulu_pet.preferences import (
    Preferences, PreferencesError, default_preferences_path, load_preferences, save_preferences,
)


LOGGER = logging.getLogger(__name__)


REQUIRED_STATES = [
    "idle",
    "waiting",
    "crying",
    "angry",
    "chase",
    "poke",
    "happy",
    "talking",
    "thinking",
    "failed",
]
FRAME_DELAY_MS = 33
INTERACTION_CLIPS = ("touch-relax-enter", "touch-relax-hold", "touch-relax-exit",
                     "touch-nuzzle", "lift-enter", "lift-loop", "land", "brush", "brush-exit")
TIMING_SENSITIVE_TOUCH = {Action.PET, Action.RELEASE, Action.CUDDLE, Action.WORK_CUDDLE, Action.BRUSH,
                          Action.BRUSH_EXIT, Action.BODY_TAP, Action.TICKLE, Action.BELLY_GUARD}
BELLY_CHAIN = {Action.TICKLE, Action.BELLY_GUARD}
# Tk classifies successive presses within 500 ms on the same binding.
BODY_DOUBLE_SECONDS = 0.5
BASE_FRAME_SECONDS = 0.14
STATE_DELAY_MS = 100
MOTION_DELAY_MS = 33
HAPPY_SECONDS = 1.0
REST_SECONDS = 20.0
MAX_CHASE_SECONDS = 8.0
DRAG_THRESHOLD = 6
HEAD_DRAG_THRESHOLD = 18
POUCH_DRAG_THRESHOLD = 10
TRANSPARENT_COLOR = "#f7fbff"
PHOTO_CACHE_LIMIT = 32
PHOTO_CACHE_BYTES = 24 * 1024 * 1024
MEAL_CLIPS = ("feed-open", "feed-eat", "feed-close")
GAME_CHOICES = (("fetch", "玩丢橘子"), ("roll", "玩滚橘子"), ("pass", "把橘子推给你"),
                ("basket", "橘子投篮 · 三投"), ("precision", "橘子滚准 · 三球"), ("rhythm", "节奏击掌"))
SWITCHABLE_GAMES = {"fetch", "roll", "pass", "basket"}
LIVELY_STATES = ["gaze", "petting", "feeding", "sleep", "highfive", "adjust_hat", "protect_hat", "full", "attention", "fetch", "social", "props"]


def _flick_ear(image, side, amount):
    from PIL import Image

    x, y = (46 if side < 0 else 122), 36
    patch = image.crop((x, y, x + 24, y + 22))

    def vertex(px, py):
        if (px, py) == (12, 11):
            return px + side * amount, py + amount
        return px, py

    mesh = []
    for left, right in ((0, 12), (12, 24)):
        for top, bottom in ((0, 11), (11, 22)):
            quad = (*vertex(left, top), *vertex(left, bottom), *vertex(right, bottom), *vertex(right, top))
            mesh.append(((left, top, right, bottom), quad))
    moved = transform_sprite(patch, patch.size, Image.Transform.MESH, mesh, smooth_edges=MACOS)
    result = image.copy()
    result.paste(moved, (x, y))
    return result


class _SourceFrames(Sequence[tk.PhotoImage]):
    """Tk copies for inspecting the original poses when Pillow owns playback."""

    def __init__(self, root, images):
        self.root = root
        self.images = images
        self.photos = [None] * len(images)

    def __len__(self):
        return len(self.images)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(len(self))[index]]
        if self.photos[index] is None:
            # Keep the pixels loaded at startup, even if the portable folder
            # subsequently moves. Tk's PNG reader also retains transparency_get.
            with BytesIO() as data:
                self.images[index].save(data, format="PNG", compress_level=0)
                self.photos[index] = tk.PhotoImage(master=self.root, data=data.getvalue(), format="png")
        return self.photos[index]


class PetWindow:
    @staticmethod
    def _now() -> float:
        return time.monotonic()

    def __init__(self, root: tk.Tk, asset_root: Path, settings_path: Path | None = None,
                 display_provider=None, *, clock: Callable[[], float] | None = None) -> None:
        if clock is not None:
            self._now = clock
        self.root = root
        self.root.title(APP_TITLE)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.asset_root = asset_root
        self.settings_path = settings_path
        self._defer_preference_write = False
        self._preference_write_pending = False
        self._profile_protected = False
        self.task_feedback = None
        self.preferences = Preferences()
        if settings_path is not None:
            try:
                self.preferences = load_preferences(settings_path)
            except PreferencesError as error:
                # Even a short read lock means this session started with
                # defaults. Never write them over a profile we didn't load.
                self._profile_protected = True
                LOGGER.warning("Lulu preferences could not be loaded; using defaults: %s", error)
        self.display_provider=display_provider or (lambda:enumerate_displays(root.winfo_screenwidth(),root.winfo_screenheight()))
        self.region=self.display_provider()
        self.display_id=self.preferences.preferred_display or self.region.primary.id
        saved=self.preferences.position
        if saved is not None:
            if self.preferences.coordinate_space == "legacy":
                saved=map_legacy_position(saved,legacy_displays(),self.region)
                self.preferences=replace(self.preferences,position=saved,coordinate_space="native")
            self.display_id=self.region.for_window(saved,192,208).id
        self.size_percent=self.preferences.size_percent
        self.confine_screen=self.preferences.confine_screen
        self.allow_throw=self.preferences.allow_throw
        self.nest_position = self.preferences.nest_position
        self.nest_color = self.preferences.nest_color
        self.nest_enabled = self.preferences.nest_enabled and self.nest_position is not None
        self.nest_anchor = self.preferences.nest_anchor
        self.nest_display = self.preferences.nest_display or self.display_id
        self.nest_area = self.region.display(self.nest_display).work
        self.interaction_frequency = self.preferences.interaction_frequency
        self.rest_minutes = self.preferences.rest_minutes
        self.rest_session = RestSession()
        self.rest_window = None
        self.rest_ui_retry_at = float("-inf")
        self.nest_phase = None
        self.nest_return_position = None
        self.nest_sleep_seconds = REST_SECONDS
        self.nest_window = None
        self.nest_graphics_failed = False
        self.render_scale=self.region.display(self.display_id).render_scale(self.size_percent) if SpriteAnimator else 1.0
        self.next_display_check=0.0
        self.settings_window=None
        self.tray=None
        self.instance_guard = None
        self.observation = False
        self.hidden=False
        self.paused_before_hide=False
        self.frame_paths = validate_required_states(asset_root, REQUIRED_STATES + LIVELY_STATES)
        for name, expected in FRAME_COUNTS.items():
            if len(self.frame_paths[name]) != expected:
                raise MissingFramesError(f"{name}: expected {expected} frames, found {len(self.frame_paths[name])}")
        if len(self.frame_paths["props"]) != 2:
            raise MissingFramesError("props: expected orange and leaf artwork")
        self.state = PetState.new(now=self._now())
        self.state = replace(self.state, chase_enabled=self.preferences.chase_enabled,
                             quiet_mode=self.preferences.quiet_mode, work_mode=self.preferences.work_mode)
        self.work_buddy = WorkBuddy.new(self.state.last_interaction_at, self.preferences.break_minutes)
        self.work_buddy = replace(self.work_buddy, next_action_at=self.state.last_interaction_at + self.frequency.work)
        self.director=ActionDirector(asset_root, options=self.preferences.behavior)
        self.speech = SpeechPolicy()
        self.speech_window = None
        self.story_manual = self.cup_reply_press = False
        self.bond = award(self.preferences.bond, "visit") if settings_path is not None else self.preferences.bond
        self.bond_awards: dict[str, float] = {}
        self.last_greeting_day = self.preferences.last_greeting_day
        self.work_started_at = self.state.last_interaction_at if self.state.work_mode else None
        self.work_awarded = False
        self.fetch_game = None
        self.fetch_invite_frame = None
        self.toy_window = None
        self.gift_art = None
        self.gift_hit = None
        self.gift_activation = None
        self.basket_game = None
        self.precision_game = self.precision_toy = self.roll_target_window = None
        self.rhythm_game = None
        self.game_card = None
        self.hoop_window = None
        self.pending_fetch = False
        self.pending_fetch_mode = "fetch"
        self.pending_fetch_offered = False
        self.fetch_awarded = False
        self.ground_awarded = 0
        self.dance_session = None
        self.dance_count = 0
        self.dance_clap_press = False
        self.dance_invite_press = False
        self.last_fetch_variant = "plain"
        self.next_fetch_flair_at = 0.0
        self.pet_toss=None
        self.pointer_trail=PointerTrail() if PointerTrail else None
        self.companion = Companion.new(now=self.state.last_interaction_at)
        self.companion = replace(self.companion, habit_interval=self.frequency.habit,
                                 story_interval=self.frequency.story,
                                 next_habit_at=self.state.last_interaction_at + self.frequency.habit)
        self.companion = replace(self.companion, story_index=self.bond.visits % 3,
                                 blink_period=4.4)
        today = date.today().isoformat()
        if (settings_path is not None and self.bond.level >= 2 and not self.state.quiet_mode
                and not self.state.work_mode and self.frequency.invitations
                and (self.last_greeting_day is None or self.last_greeting_day < today)):
            self.companion = greet(self.companion, self.state.last_interaction_at, self.bond.favorite, self.bond.visits - 1)
            self.last_greeting_day = today
        self.animator = (SpriteAnimator(self.frame_paths, self.state.last_interaction_at, smooth_edges=MACOS)
                         if SpriteAnimator else None)
        self.frames = {}
        for state, paths in self.frame_paths.items():
            if self.animator is not None and state != "props":
                poses = [self.animator.images[state, i] for i in range(len(paths))]
                self.frames[state] = _SourceFrames(self.root, poses)
            else:
                self.frames[state] = [tk.PhotoImage(master=self.root, file=str(path)) for path in paths]
        if not MACOS:
            self.root.iconphoto(True, self.frames["idle"][0])
        if self.animator is None:
            LOGGER.warning("Smooth rendering is unavailable. Run Setup-Lulu.cmd to enable it.")
        else:
            self.animator.clips.prepare(INTERACTION_CLIPS)
            self.animator.clips.prepare(("idle-shoulder", "idle-cheek"), frame_limit=238)
        self._source_key: tuple[str, int] | None = None
        self.last_render_request: tuple | None = None
        self.base_frame_at = self.state.last_interaction_at
        self.contact_amount = 1.0
        self.contact_at = self.base_frame_at
        self.presentation_deadline = time.perf_counter()
        self.interaction_timer = InteractionTimer()
        self.gaze = Gaze()
        self.tease = Tease()
        self.crown_hover_at: float | None = None
        self.motion = Motion(0.0, 0.0)
        self.last_motion_at = self.state.last_interaction_at
        self.motion_feel = MotionFeel(self.last_motion_at)
        self.ambient_motion = AmbientMotion(self.last_motion_at,
            self.animator.gait.cycle_distances if self.animator else (50.0,50.0))
        self.touch_feel = TouchFeel(self.last_motion_at)
        self.live_touch = LiveTouch()
        self.brush: BrushSession | None = None
        self.paused_at: float | None = None
        self.head_pointer: Point | None = None
        self.nap_after_return = False
        self.display_frame: tk.PhotoImage | None = None
        self.render_photo=None
        self.render_photo_back=None
        self.photo_cache=OrderedDict()
        self._reused_idle = set()
        self.photo_cache_bytes=0
        self.meal_detail = None
        self.frame_index = 0
        self.drag_offset: tuple[int, int] | None = None
        self.pointer_press = PointerPress()
        self.drag_start: Point | None = None
        self.drag_active = False
        self.press_zone: HitZone | None = None
        self.ear_press = 0
        self.ear_tap: tuple[float, int] | None = None
        self.body_tap_press = False
        self.body_tap_at: float | None = None
        self.pressed_at = 0.0
        self.drag_started_at: float | None = None
        self.chase_origin: Point | None = None
        self.return_target: Point | None = None
        self.closed = False
        self.happy_until = 0.0

        width,height=round(192*self.render_scale),round(208*self.render_scale)

        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        background = overlay_background(self.root, TRANSPARENT_COLOR)
        self.root.geometry(f"{width}x{height}")

        self.label = sprite_label(root, bg=background, borderwidth=0, highlightthickness=0,
                              padx=0, pady=0, width=width, height=height, cursor="hand2")
        self.label.pack()
        self._update_prop_frames()

        self.chase_var = tk.BooleanVar(master=self.root, value=self.state.chase_enabled)
        self.quiet_var = tk.BooleanVar(master=self.root, value=self.state.quiet_mode)
        self.paused_var = tk.BooleanVar(master=self.root, value=self.state.paused)
        self.work_var = tk.BooleanVar(master=self.root, value=self.state.work_mode)
        self.brush_var = tk.BooleanVar(master=self.root, value=False)
        self.gemini_var = tk.BooleanVar(master=self.root, value=True)
        self.break_var = tk.IntVar(master=self.root, value=self.preferences.break_minutes)
        self.nest_var = tk.BooleanVar(master=self.root, value=self.nest_enabled)
        self.nest_color_var = tk.StringVar(master=self.root, value=self.nest_color)
        self.observation_var = tk.BooleanVar(master=self.root, value=False)
        self.frequency_var = tk.StringVar(master=self.root, value=self.interaction_frequency)
        self.rest_pause_var = tk.BooleanVar(master=self.root, value=False)
        from lulu_pet.life_controller import LifeReminderController
        # Restore deadlines against one clock sample after loading the art.
        # The wall clock already includes the time spent building the actor.
        self.life = LifeReminderController(self, self._now(), time.time(), clock=clock)
        if self.life.model.rest_enabled:
            self.work_buddy = replace(self.work_buddy, next_break_at=self.life.model.next_due("rest"))
        self.menu = self._create_context_menu()

        # Tk already delivers child events to the toplevel bindtag.
        self.label.bind("<ButtonPress-1>", self._on_press)
        self.label.bind("<Double-Button-1>", self._on_double_click)
        self.label.bind("<B1-Motion>", self._on_drag)
        self.label.bind("<ButtonRelease-1>", self._on_release)
        bind_context_menu(self.label, self._on_context_menu)
        bind_escape(self.root, self.root, self._on_escape)
        self.game_keys = GameKeys(self.root, self.label, self._game_key, self._refresh_game_hints)
        if self.root.tk.call("tk", "windowingsystem") == "win32":
            self.root.bind("<Shift-F10>", self._menu_shortcut)
            self.root.bind("<App>", self._menu_shortcut)
        self.root.bind("<Command-comma>" if MACOS else "<Control-comma>", self._settings_shortcut)

        self._place_initially(width=width, height=height)
        self.motion = Motion(float(self.root.winfo_x()), float(self.root.winfo_y()))
        self._show_current_frame()
        self._sync_nest_window()
        self._persist_preferences()
        self.frame_job = self.root.after(FRAME_DELAY_MS, self._advance_frame)
        self.state_job = self.root.after(STATE_DELAY_MS, self._advance_state)
        self.motion_job = self.root.after(MOTION_DELAY_MS, self._advance_motion)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.menu.dismiss()
        self._source_key = None
        for job in (self.frame_job, self.state_job, self.motion_job):
            if job is not None:
                self.root.after_cancel(job)
        try:
            self.interaction_timer.set_active(False)
            if self.tray is not None:
                self.tray.stop()
            if self.fetch_game is not None:
                self.fetch_game.cancel()
            self._close_minigames()
            if self.toy_window is not None:
                self.toy_window.close()
            if self.precision_toy is not None:
                self.precision_toy.close()
            if self.pet_toss is not None:
                self.pet_toss.cancel()
            if self.settings_window is not None:
                self.settings_window.close()
            if self.nest_window is not None:
                self.nest_window.close()
            if self.rest_window is not None:
                self.rest_window.close()
            self.life.close()
            if self.speech_window is not None:
                self.speech_window.close()
        finally:
            try:
                self._persist_preferences()
            finally:
                # Leave pending Tcl command deletion to destroy(), including
                # commands registered by a child widget.
                for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                    self.root.tk.call("after", "cancel", job)
                self.photo_cache.clear()
                self._reused_idle.clear()
                self.photo_cache_bytes = 0
                self.render_photo = None
                self.render_photo_back = None
                self.display_frame = None
                if self.meal_detail is not None:
                    self.meal_detail.close()
                    self.meal_detail = None
                if self.animator is not None:
                    self.animator.idle_cache.clear()
                    for clips in (self.animator.clips, self.animator.nuzzle_clips, self.animator.recovery_clips,
                                  self.animator.gait.clips, self.animator.loaded_gait.clips):
                        clips.close()
                self.root.destroy()

    def _place_initially(self, width: int, height: int) -> None:
        area=self.region.display(self.display_id).work
        point=area.clamp(Point(area.right-width-120,area.bottom-height-120),width,height)
        saved = self.preferences.position
        if saved is not None and self.region.contains_window(saved,width,height):
            point=saved
        self.home_position = point
        self._place(point)

    def _cancel_nest_trip(self, *, keep_bedding: bool = False) -> None:
        self.nest_phase = None
        self.nest_return_position = None
        if not keep_bedding and getattr(self, "nest_window", None) is not None:
            self.nest_window.clear_bedding()

    @property
    def frequency(self):
        frequency = FREQUENCIES[getattr(self, "interaction_frequency", "occasional")]
        if self.preferences.behavior.reduced_motion:
            return replace(frequency, habit=max(60, frequency.habit), story=max(240, frequency.story), invitations=False)
        return frequency

    def _client_offset(self):
        self.root.update_idletasks()
        return self._mapped_client_offset()

    def _mapped_client_offset(self):
        if self.root.overrideredirect() or not self.label.winfo_ismapped():
            return Point(self.label.winfo_x(), self.label.winfo_y())
        return Point(self.label.winfo_rootx() - self.root.winfo_x(), self.label.winfo_rooty() - self.root.winfo_y())

    def _ensure_nest_anchor(self):
        if self.nest_anchor is None and self.nest_position is not None:
            self.nest_anchor = ground_anchor(self.nest_position, self.render_scale, self._client_offset())

    def _nest_target(self) -> Point:
        self._ensure_nest_anchor()
        return nest_origin(self.nest_anchor, self.render_scale, self.region.display(self.display_id).work,
                           self._client_offset())

    def _sync_nest_window(self) -> None:
        if not getattr(self, "nest_enabled", False) or self.hidden or self.root.state() != "normal":
            if getattr(self, "nest_window", None) is not None:
                self.nest_window.hide()
            return
        if self.animator is None or self.nest_graphics_failed:
            return
        try:
            if self.nest_window is None:
                from lulu_pet.nest_window import NestWindow
                self.nest_window = NestWindow(self.root, self.asset_root / "nest/cushion.png",
                                              TRANSPARENT_COLOR, on_bedside=self._on_bedside)
            target, offset = self._nest_target(), self._client_offset()
            self.nest_window.show(Point(target.x + offset.x, target.y + offset.y), self.render_scale, self.nest_color)
        except (OSError, tk.TclError) as error:
            self.nest_graphics_failed = True
            LOGGER.warning("Nest cushion unavailable; the saved rest position remains usable: %s", error)

    def _on_bedside(self, action):
        nest = self.nest_window
        if (nest is not None and nest.controls_visible and self.nest_phase == "resting"
                and self.companion.action == Action.SLEEP and not (self.state.paused or self.observation or self.hidden)):
            nest.tap(action, self._now())
            self._show_current_frame()

    def _set_nest(self) -> None:
        self._show_interaction(self._now())
        self.nest_position = Point(self.root.winfo_x(), self.root.winfo_y())
        self.nest_anchor = ground_anchor(self.nest_position, self.render_scale, self._client_offset())
        self.nest_display = self.display_id
        self.nest_area = self.region.display(self.display_id).work
        self.nest_enabled = True
        self.nest_var.set(True)
        self.nest_menu.entryconfigure(1, state="normal")
        self.nest_menu.entryconfigure(2, state="normal")
        self._sync_nest_window()
        self._persist_preferences()

    def _toggle_nest(self) -> None:
        now = self._now()
        self._show_interaction(now)
        self.nest_enabled = bool(self.nest_var.get()) and self.nest_position is not None
        self.nest_var.set(self.nest_enabled)
        if self.companion.action == Action.SLEEP:
            self.companion = wake(self.companion, now)
        self._sync_nest_window()
        self._persist_preferences()

    def _clear_nest(self) -> None:
        self.nest_position = None
        self.nest_anchor = None
        self.nest_var.set(False)
        self._toggle_nest()
        self.nest_menu.entryconfigure(1, state="disabled")
        self.nest_menu.entryconfigure(2, state="disabled")

    def _change_nest_color(self, color=None):
        color = color or self.nest_color_var.get()
        if color not in {"mint", "blue", "pink"}:
            return
        self.nest_color = color
        self.nest_color_var.set(color)
        self._sync_nest_window()
        self._persist_preferences()

    def _begin_nest_rest(self, now: float, seconds: float | None) -> None:
        self.nest_return_position = self.home_position
        self.nest_sleep_seconds = seconds
        self.nest_phase = "going"
        self.return_target = self._nest_target()
        self.nap_after_return = True
        self.motion = Motion(float(self.root.winfo_x()), float(self.root.winfo_y()))
        self.state = replace(self.state, mood=PetMood.IDLE)
        self.companion = begin(self.companion, Action.NONE, now)

    def _place(self, point: Point) -> None:
        # '+-x' means an absolute negative coordinate; '-x' anchors to the right edge.
        self.root.geometry(f"+{point.x}+{point.y}")

    def _update_prop_frames(self) -> None:
        if self.animator is not None:
            from PIL import Image
            side=max(1,round(48*self.render_scale))
            self.prop_frames=[]
            for prop in self.animator.props:
                scaled=prop.resize((side,side),Image.Resampling.LANCZOS)
                scaled.putalpha(scaled.getchannel("A").point(lambda a:255 if a>=96 else 0))
                self.prop_frames.append(ImageTk.PhotoImage(scaled,master=self.root))
        else:
            self.prop_frames=self.frames["props"]

    def _apply_desktop_options(self, percent: int, display_id: str, confined: bool, throwable: bool) -> str | None:
        # A pending presentation can process a monitor change or tray quit.
        # Read all geometry from the resulting, still-live window.
        self.root.update_idletasks()
        if self.closed:
            return None
        self.life.close_preview()
        self._stop_dance(self._now())
        self._stop_brush(self._now())
        self._ensure_nest_anchor()
        offset = self._mapped_client_offset()
        old_floor = ground_anchor(Point(self.root.winfo_x(), self.root.winfo_y()), self.render_scale, offset)
        if self.nest_phase is not None:
            self.return_target = None
            if self.companion.action == Action.SLEEP:
                self.companion = wake(self.companion, self._now())
        self._cancel_nest_trip()
        self._stop_toss()
        self._cancel_fetch(restore=False)
        old=Point(self.root.winfo_x(),self.root.winfo_y())
        old_w,old_h=self.root.winfo_width(),self.root.winfo_height()
        # A display refresh during the idle flush may have removed the
        # requested destination while Lulu's current screen still exists.
        display = next((item for item in self.region.displays if item.id == display_id),
                       self.region.display(self.display_id))
        different = display.id != self.display_id
        self.size_percent=percent
        self.display_id = display.id
        self.confine_screen,self.allow_throw=confined,throwable
        if self.nest_anchor is not None and (different or self.nest_area != display.work):
            self.nest_anchor = map_anchor(self.nest_anchor, self.nest_area, display.work)
            self.nest_display = display.id
            self.nest_area = display.work
        self.render_scale=display.render_scale(percent) if self.animator else 1.0
        width,height=round(192*self.render_scale),round(208*self.render_scale)
        point=(Point(display.work.right-width-120,display.work.bottom-height-120) if different
               else nest_origin(old_floor, self.render_scale, display.work, offset))
        point=self.region.clamp(point,width,height,self.display_id)
        self.root.geometry(f"{width}x{height}")
        self.label.configure(width=width,height=height)
        self._place(point)
        self.motion=Motion(float(point.x),float(point.y))
        self.home_position=point
        if self.toy_window is not None:
            self.toy_window.close()
            self.toy_window=None
        if self.precision_toy is not None:
            self.precision_toy.close()
            self.precision_toy = None
        self._update_prop_frames()
        self.last_render_request=None
        self.photo_cache.clear()
        self._reused_idle.clear()
        self.photo_cache_bytes=0
        self.display_frame=None
        self._show_current_frame()
        self._sync_nest_window()
        self._persist_preferences()
        return self.display_id

    def _refresh_displays(self, now: float) -> None:
        if now < self.next_display_check or self.drag_offset is not None:
            return
        self.next_display_check=now+1
        region=self.display_provider()
        if region.signature != self.region.signature:
            self.region=region
            self._apply_desktop_options(self.size_percent,self.display_id,self.confine_screen,self.allow_throw)
            if self._settings_visible():
                self._sync_settings_displays()

    def _sync_settings_displays(self, *, fit=True):
        settings = self.settings_window
        if (settings is not None and settings.window.winfo_exists()
                and (settings.region != self.region or settings.current_desktop[1] != self.display_id)):
            if settings.window.state() == "withdrawn" and not self.hidden:
                # Windows restores a transient's old geometry when its owner
                # remaps. Remap it before clamping to the remaining work area.
                settings.window.deiconify()
            settings.update_displays(self.region, self.display_id, fit=fit)

    def _settings_visible(self) -> bool:
        settings=getattr(self,"settings_window",None)
        return bool(settings is not None and settings.window.winfo_exists() and settings.window.winfo_viewable()) or bool(
            getattr(self, "life", None) and self.life.panel_visible())

    def _settings_shortcut(self, _event):
        if not self.closed and not self.hidden and not self.observation and self.drag_offset is None:
            self._open_settings()
            self.settings_window.notebook.focus_set()
        return "break"

    def _open_settings(self, page="appearance") -> None:
        from lulu_pet.settings_window import SettingsWindow

        self._cancel_pointer_press()
        if MACOS:
            from lulu_pet.macos import activate_application

            activate_application()
        now = self._now()
        self.life.close_preview()
        self.life.model.interrupt()
        self.life._finish_offer(now)
        if not self.life.away and not self.state.paused:
            self._show_interaction(now, keep_life=True)
        elif self.game_busy or self.pending_fetch:
            self._cancel_fetch(restore=False)
        if self.settings_window is not None and self.settings_window.window.winfo_exists():
            self.settings_window.window.deiconify()
            self.settings_window.window.lift()
            self._sync_settings_displays()
            self.settings_window.select_page(page)
            return
        self.settings_window=SettingsWindow(self.root,self.region,self.size_percent,self.display_id,
                                           self.confine_screen,self.allow_throw,self._apply_desktop_options,
                                           frequency=self.interaction_frequency,on_frequency=self._change_frequency,
                                           quiet=self.state.quiet_mode,work=self.state.work_mode,
                                           break_minutes=self.work_buddy.break_minutes,rest_minutes=self.rest_minutes,
                                           on_rest_settings=self._apply_rest_settings,
                                           reminder_options=self.life.model.options, on_reminders=self.life.apply_options,
                                           on_done=self.life.manual_done, on_mute=self.life.set_mute,
                                           on_resume_rest=self.life.resume_rest,
                                           calendar_preview=self.life.calendar_preview,
                                           on_back=self.life.return_from_away, on_preview=self.life.open_preview,
                                           behavior=self.preferences.behavior, on_behavior=self._apply_behavior,
                                           modes=self._current_modes(), on_modes=self._apply_modes,
                                           bond_label=self._bond_label(), on_close=self._settings_closed,
                                           on_story=self._play_story_from_settings, story_blocker=self._story_blocker,
                                           asset_root=self.asset_root,
                                           on_cancel_preview=self.life.close_preview,
                                           apply_scope=self._settings_batch, initial_page=page)
        self.life.panel = self.settings_window.reminders
        self.settings_window.set_save_pending(self._preference_write_pending, protected=self._profile_protected)
        self.life.refresh_panel(now)

    def _settings_closed(self):
        self.life.close_preview()
        self.life.panel = None
        self.settings_window = None

    def _current_modes(self):
        paused = self.paused_before_hide if self.hidden else self.state.paused
        return {"chase": self.state.chase_enabled, "quiet": self.state.quiet_mode,
                "work": self.state.work_mode, "paused": paused, "observation": self.observation}

    def _apply_modes(self, values):
        if self.hidden and "paused" in values:
            # Keep the hidden window frozen until restore, but remember
            # the user's actual choice if Apply overlapped a tray hide.
            self.paused_before_hide = values["paused"]
        bindings = {"paused": (self.paused_var, self._toggle_paused),
                    "chase": (self.chase_var, self._toggle_chase),
                    "quiet": (self.quiet_var, self._toggle_quiet),
                    "work": (self.work_var, lambda: self._toggle_work(from_settings=True))}
        for name, (variable, callback) in bindings.items():
            if name in values and values[name] != self._current_modes()[name]:
                variable.set(values[name])
                callback()
        if "observation" in values and values["observation"] != self.observation:
            self._set_observation(values["observation"])
        return self._current_modes()

    def _apply_behavior(self, options):
        if self.preferences.behavior == options:
            return
        self.preferences = replace(self.preferences, behavior=options)
        self.director.options = options
        if not options.speech_enabled:
            self._hide_speech()
        self._change_frequency(self.interaction_frequency)
        self.last_render_request = None

    def _toggle_hidden(self) -> None:
        if not self.hidden:
            self.menu.dismiss()
            self._cancel_pointer_press()
            self._stop_toss()
            self._cancel_fetch(restore=False)
            self.paused_before_hide=self.state.paused
            # The following pause is temporary. The settings editor must
            # continue comparing drafts with the pre-hide preference.
            self.hidden = True
            if not self.state.paused:
                self.paused_var.set(True)
                self._toggle_paused()
            self.root.withdraw()
            self._sync_nest_window()
        else:
            self.root.deiconify()
            if MACOS and self.root.overrideredirect():
                self.root.wm_attributes("-topmost", True)
            self.hidden=False
            if not self.paused_before_hide:
                self.paused_var.set(False)
                self._toggle_paused()
            self._sync_nest_window()
            self._sync_settings_displays()

    def _poll_tray(self) -> None:
        feedback = getattr(self, "task_feedback", None)
        if feedback is not None:
            feedback.poll(self._now())
        if self.instance_guard is not None and self.instance_guard.consume_restore():
            self._restore_interaction()
        if self.observation and not (self.tray and self.tray.ready):
            self._restore_interaction()
        if self.tray is None:return
        for command in self.tray.drain():
            self.menu.dismiss()
            if command == "quit":
                self.close()
                return
            if command == "toggle":self._toggle_hidden()
            elif command == "restore":self._restore_interaction()
            elif command == "observe":self._set_observation(True)
            elif command == "cancel_fetch":self._cancel_fetch()
            elif command == "settings":
                self._restore_interaction()
                self._open_settings()
            elif command == "reminders":
                self._restore_interaction()
                self.life.open_panel()
            elif command == "reminder_skip":self.life.respond_all("skip")
            elif command == "reminder_later":self.life.respond_all("later")
            elif command == "reminders_mute":self.life.set_mute(30)
            elif command == "reminders_resume":self.life.set_mute(None)
            elif command == "home":
                self._restore_interaction()
                self._return_to_corner()

    def _task_pose(self, now):
        feedback = getattr(self, "task_feedback", None)
        if feedback is None or self.state.quiet_mode or self.state.paused or self.hidden or self.observation:
            return None
        return feedback.pose(now)

    def _task_is_visible(self, now):
        return self._task_pose(now) is not None

    def _restore_interaction(self) -> None:
        self._set_observation(False)
        if self.hidden:
            self._toggle_hidden()

    def _set_observation(self, enabled: bool) -> None:
        from lulu_pet.window_styles import set_passthrough
        if enabled and not (self.tray and self.tray.ready):
            self.observation_var.set(False)
            return
        if enabled == self.observation:
            self.observation_var.set(enabled)
            return
        self._cancel_pointer_press()
        if not self.state.paused and not self.life.away:
            self._show_interaction(self._now())
        elif enabled and (self.game_busy or self.pending_fetch):
            self._cancel_fetch(restore=False)
        try:
            set_passthrough(self.root, enabled)
        except OSError:
            # Never leave an unreported half-enabled native style behind.
            try:
                set_passthrough(self.root, self.observation)
            except OSError:
                LOGGER.exception("Native input style rollback failed; closing the overlay safely")
                self.close()
                return
            self.observation_var.set(self.observation)
            LOGGER.exception("Could not switch observation mode")
            return
        self.observation = enabled
        self.observation_var.set(enabled)

    def _create_shortcut(self) -> None:
        from tkinter import messagebox
        from lulu_pet.shortcut import create_shortcut
        try:
            path = create_shortcut()
        except (OSError, ValueError, TimeoutError) as error:
            messagebox.showerror("桌面快捷方式", str(error), parent=self.root)
        else:
            messagebox.showinfo("桌面快捷方式", f"已准备好：\n{path}", parent=self.root)

    @contextmanager
    def _settings_batch(self):
        # The same handlers are used by immediate menu actions. When the
        # settings form applies several of them, persist the final state once.
        self._defer_preference_write = True
        try:
            yield
        finally:
            self._defer_preference_write = False
        if self._preference_write_pending and not self.closed:
            self._persist_preferences()
            if self._preference_write_pending:
                raise PreferencesError("Settings changed in memory only")

    def _set_save_pending(self, pending):
        self._preference_write_pending = pending
        if not self.closed and self.settings_window is not None:
            self.settings_window.set_save_pending(pending, protected=self._profile_protected)

    def _persist_preferences(self) -> None:
        if self.settings_path is None:
            return
        if self._defer_preference_write and not self.closed:
            self._preference_write_pending = True
            return
        if getattr(self, "life", None):
            self.preferences = replace(self.preferences, life_reminders=self.life.model.options,
                                       reminder_state=self.life.snapshot(self._now(), time.time()))
        if self._profile_protected:
            self._set_save_pending(True)
            return
        try:
            saved = load_preferences(self.settings_path)
            self.bond = Bond(**{field.name: max(getattr(self.bond, field.name), getattr(saved.bond, field.name))
                                for field in fields(Bond)})
            self.last_greeting_day = max(filter(None, (self.last_greeting_day, saved.last_greeting_day)), default=None)
        except PreferencesError as error:
            # Once the real settings have loaded, transient I/O failures
            # can be retried. An unrecognized document must stay intact.
            self._profile_protected = not isinstance(error.__cause__, OSError)
            self._set_save_pending(True)
            LOGGER.warning("Could not verify existing preferences: %s", error)
            return
        preferences = Preferences(position=self.home_position, chase_enabled=self.state.chase_enabled,
                                  quiet_mode=self.state.quiet_mode, bond=self.bond,
                                  work_mode=self.state.work_mode, break_minutes=self.work_buddy.break_minutes,
                                  size_percent=self.size_percent,preferred_display=self.display_id,
                                  confine_screen=self.confine_screen,allow_throw=self.allow_throw,
                                  nest_position=self.nest_position,nest_enabled=self.nest_enabled)
        preferences = replace(preferences, nest_anchor=self.nest_anchor, nest_display=self.nest_display,
                              interaction_frequency=self.interaction_frequency, rest_minutes=self.rest_minutes,
                              last_greeting_day=self.last_greeting_day,nest_color=self.nest_color,
                              life_reminders=self.preferences.life_reminders,reminder_state=self.preferences.reminder_state,
                              behavior=self.preferences.behavior)
        try:
            save_preferences(self.settings_path, preferences)
        except (OSError, PreferencesError) as error:
            self._profile_protected = isinstance(error, PreferencesError)
            self._set_save_pending(True)
            LOGGER.warning("Lulu preferences could not be saved: %s", error)
        else:
            self._set_save_pending(False)

    def _return_to_corner(self) -> None:
        self._cancel_pointer_press()
        self._show_interaction(self._now())
        area=self.region.display(self.display_id).work
        width,height=self.root.winfo_width(),self.root.winfo_height()
        point=area.clamp(Point(area.right-width-120,area.bottom-height-120),width,height)
        self.home_position = point
        self.motion = Motion(float(point.x),float(point.y))
        self._place(point)
        self._persist_preferences()

    def _create_context_menu(self) -> tk.Menu:
        menu = PetMenu(self.root, tearoff=False)
        self.interaction_menu = tk.Menu(menu, tearoff=False)
        interaction = self.interaction_menu
        interaction.add_command(label="摸摸噜噜", command=self._pat_from_menu)
        interaction.add_command(label="喂噜噜", command=self._feed_from_menu)
        self.feed_menu_index = interaction.index("end")
        interaction.add_command(label="让噜噜休息 20 秒", command=self._rest_from_menu)
        interaction.add_command(label="和噜噜击掌", command=self._highfive_from_menu)
        interaction.add_command(label="逗噜噜追一下", command=self._chase_from_menu)
        self.chase_menu_index = interaction.index("end")
        interaction.configure(postcommand=self._sync_interaction_menu)
        interaction.add_command(label="扶正小橘子", command=self._hat_from_menu)
        interaction.add_command(label="顶小橘子", command=self._balance_from_menu)
        interaction.add_command(label="挠挠小肚子", command=lambda: self._play_from_menu(Action.TICKLE))
        interaction.add_command(label="一起跳个舞", command=lambda: self._play_from_menu(Action.DANCE))
        interaction.add_command(label="扶稳小杯子", command=self._start_cup_story)
        self.cup_menu_index = interaction.index("end")
        interaction.add_command(label="给你一颗小橘子", command=self._start_gift_story,
                                state="normal" if GroundGame is not None else "disabled")
        self.gift_menu_index = interaction.index("end")
        interaction.add_checkbutton(label="梳梳毛", variable=self.brush_var, command=self._toggle_brush)
        self.brush_menu_index = interaction.index("end")
        interaction.add_checkbutton(label="工作模式右向回蹭用 Gemini", variable=self.gemini_var)
        menu.add_cascade(label="互动", menu=interaction)
        self.games_menu = tk.Menu(menu, tearoff=False)
        games = self.games_menu
        for mode, label in GAME_CHOICES:
            games.add_command(label=label, command=lambda choice=mode: self._start_fetch(choice))
            if mode == "precision":
                self.precision_menu_index = games.index("end")
        games.configure(postcommand=self._sync_games_menu)
        self.cancel_fetch_index = games.index("end") + 1
        games.add_command(label="结束橘子游戏", command=self._cancel_fetch, state="disabled")
        menu.add_cascade(label="橘子游戏", menu=games)
        self.reminders_menu = tk.Menu(menu, tearoff=False)
        breaks = self.reminders_menu
        breaks.add_command(label="生活提醒与免打扰", command=self.life.open_panel)
        breaks.add_separator()
        for title, value in (("关闭提醒", 0), ("每 25 分钟", 25), ("每 50 分钟", 50)):
            breaks.add_radiobutton(label=title, value=value, variable=self.break_var, command=self._change_break_interval)
        breaks.add_command(label="自定义提醒与时长…", command=lambda: self.life.open_panel(edit_rest=True))
        breaks.add_command(label="现在一起休息", command=self._start_rest_now)
        breaks.add_checkbutton(label="暂停本次休息陪伴", variable=self.rest_pause_var, command=self._toggle_rest_pause)
        breaks.add_command(label="免打扰30分钟", command=lambda: self.life.set_mute(30))
        breaks.add_command(label="结束免打扰", command=lambda: self.life.set_mute(None))
        menu.add_command(label="生活提醒", command=self.life.open_panel)
        self.modes_menu = tk.Menu(menu, tearoff=False)
        modes = self.modes_menu
        modes.add_checkbutton(label="允许追鼠标", variable=self.chase_var, command=self._toggle_chase)
        modes.add_checkbutton(label="安静模式", variable=self.quiet_var, command=self._toggle_quiet)
        modes.add_checkbutton(label="暂停动作", variable=self.paused_var, command=self._toggle_paused)
        modes.add_checkbutton(label="陪我工作", variable=self.work_var, command=self._toggle_work)
        modes.add_cascade(label="工作休息提醒", menu=breaks)
        frequency_menu = tk.Menu(modes, tearoff=False)
        for key, label in LABELS.items():
            frequency_menu.add_radiobutton(label=label, value=key, variable=self.frequency_var,
                                           command=self._change_frequency)
        modes.add_cascade(label="自主互动频率", menu=frequency_menu)
        recovery_label = "菜单栏" if MACOS else "托盘"
        modes.add_checkbutton(label=f"纯观赏（{recovery_label}可恢复互动）", variable=self.observation_var,
                             command=lambda: self._set_observation(self.observation_var.get()))
        self.bond_menu_index = modes.index("end") + 1
        modes.add_command(label=self._bond_label(), state="disabled")
        menu.add_cascade(label="陪伴模式", menu=modes)
        self.nest_menu = tk.Menu(menu, tearoff=False)
        self.nest_menu.add_command(label="把这里设为小窝", command=self._set_nest)
        self.nest_menu.add_checkbutton(label="休息时回小窝", variable=self.nest_var, command=self._toggle_nest,
                                       state="normal" if self.nest_position is not None else "disabled")
        self.nest_menu.add_command(label="清除小窝", command=self._clear_nest,
                                  state="normal" if self.nest_position is not None else "disabled")
        colors = tk.Menu(self.nest_menu, tearoff=False)
        for key, label in (("mint", "薄荷绿"), ("blue", "浅蓝"), ("pink", "浅粉")):
            colors.add_radiobutton(label=label, value=key, variable=self.nest_color_var, command=self._change_nest_color)
        self.nest_menu.add_cascade(label="坐垫配色", menu=colors)
        menu.add_cascade(label="小窝", menu=self.nest_menu)
        settings = tk.Menu(menu, tearoff=False)
        settings.add_command(label="大小与屏幕设置", command=self._open_settings,
                             accelerator="Command+," if MACOS else "Ctrl+,")
        settings.add_command(label="陪伴设置", command=lambda: self._open_settings("companion"))
        settings.add_command(label="回到桌面右下角", command=self._return_to_corner)
        if not MACOS:
            settings.add_command(label="创建桌面快捷方式", command=self._create_shortcut)
        menu.add_cascade(label="设置", menu=settings)
        menu.add_command(label="关闭噜噜", command=self.close)
        return menu

    def _sync_menu_variables(self) -> None:
        self.chase_var.set(self.state.chase_enabled)
        self.quiet_var.set(self.state.quiet_mode)
        self.paused_var.set(self.state.paused)
        self.work_var.set(self.state.work_mode)

    def _change_frequency(self, value=None):
        value = value or self.frequency_var.get()
        if value not in FREQUENCIES:
            return
        self.interaction_frequency = value
        self.frequency_var.set(value)
        now = self.paused_at if self.state.paused and self.paused_at is not None else self._now()
        self._cancel_idle_performance(now)
        self.companion = replace(self.companion, habit_interval=self.frequency.habit,
                                 story_interval=self.frequency.story, next_habit_at=now + self.frequency.habit,
                                 next_story_at=now + self.frequency.story)
        self.work_buddy = replace(self.work_buddy, next_action_at=now + self.frequency.work)
        self._persist_preferences()

    def _cancel_idle_performance(self, now):
        if self.companion.action in IDLE_PERFORMANCES:
            self.companion = begin(self.companion, Action.NONE, now)
            return True
        return False

    def _show_interaction(self, now: float, duration: float = HAPPY_SECONDS, keep_dance: bool = False,
                          keep_rest: bool = False, keep_life: bool = False, keep_story: bool = False,
                          paint: bool = True, *, keep_brush: bool = False,
                          keep_bedding: bool = True) -> None:
        self.body_tap_at = None
        self._hide_speech()
        if not keep_brush:
            self._stop_brush(now)
        if not keep_story:
            self._cancel_story(now)
        if not keep_life and getattr(self, "life", None):
            self.life.on_manual_interaction(now)
        rest = getattr(self, "rest_session", None)
        if rest is not None and not keep_rest:
            if rest.phase == RestPhase.OFFER:
                self._dismiss_rest_offer(now, interrupted=True)
            elif rest.phase == RestPhase.RESTING:
                rest.settled = True
                if self.companion.action in {Action.REST_START, Action.REST_STRETCH}:
                    if self.animator is not None:
                        self.animator.finish_ground(now)
                    self.companion = begin(self.companion, Action.NONE, now)
        if not keep_dance:
            self._stop_dance(now)
        nest = getattr(self, "nest_window", None)
        self._cancel_nest_trip(keep_bedding=keep_bedding and nest is not None
                               and (getattr(nest, "lower_at", None) is not None or
                                    (self.companion.action in {Action.SLEEP, Action.WAKE}
                                     and (nest.covered_at is not None or nest.blink_frame(now) is not None))))
        if getattr(self,"pet_toss",None) is not None:
            self._stop_toss()
        if self.game_busy or self.pending_fetch:
            self._cancel_fetch(restore=False, paint=False)
        if self.companion.action in BACKGROUND_ACTIONS and not keep_story:
            if (self.companion.action == Action.WORK_NAP
                    and now - self.companion.started_at < 6.3):
                self.companion = sleep(self.companion, self.companion.started_at)
            else:
                # A work nap already standing up can finish its visible clip
                # as the next action's gesture exit. Starting WAKE here
                # would seat Lulu again after that clip has finished.
                if self.companion.action in WORK_ACTIONS and self.animator is not None:
                    self.animator.finish_ground(now)
                self.companion = begin(self.companion, Action.NONE, now)
        self._resume_action_clock(now)
        self.chase_origin = None
        self.return_target = None
        self.nap_after_return = False
        self.state = record_interaction(self.state, now=now)
        self.happy_until = now + duration
        self.frame_index = 0
        self.base_frame_at = now
        self.companion = postpone_habits(self.companion, now)
        self.work_buddy = self.work_buddy.postpone(now)
        self._sync_menu_variables()
        if paint:
            self._show_current_frame()

    def _toggle_brush(self) -> None:
        now = self._now()
        if not self.brush_var.get() or self.closed or self.observation or self.companion.meal_in_progress:
            self._stop_brush(now)
            self.brush_var.set(False)
        else:
            self._show_interaction(now, paint=False)
            # Choosing a tool acknowledges input. Its first performance begins
            # on contact, without an unrelated happy wave before the first stroke.
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.happy_until = 0.0
            self.brush = BrushSession()
            self.brush_var.set(True)
            self.label.configure(cursor="crosshair")
            if self.companion.action == Action.SLEEP:
                self.companion = wake(self.companion, now)
        self._show_current_frame()

    def _stop_brush(self, now, *, handoff=False):
        brush = getattr(self, "brush", None)
        if brush is None:
            return
        self.brush = None
        self.brush_var.set(False)
        self.label.configure(cursor="hand2")
        if brush.contact is not None and not handoff:
            self.drag_start = self.drag_offset = self.press_zone = None
        if self.companion.action in {Action.BRUSH, Action.BRUSH_EXIT}:
            self.companion = begin(self.companion, Action.NONE, now)

    def _bond_label(self) -> str:
        label = "噜噜：" + ("慢慢熟悉中", "有点熟悉了", "熟悉的伙伴", "老朋友了")[self.bond.level]
        milestone = self.bond.next_milestone
        return label + (f" · {self.bond.interactions}/{milestone}次" if milestone is not None
                        else f" · 累计{self.bond.interactions}次")

    def _record_bond(self, kind: str, now: float) -> None:
        if kind != "fetch" and now - self.bond_awards.get(kind, float("-inf")) < 30:
            return
        self.bond_awards[kind] = now
        self.bond = award(self.bond, kind)
        self.modes_menu.entryconfigure(self.bond_menu_index, label=self._bond_label())
        self._persist_preferences()
        if kind in {"highfive", "dance"}:
            self._speech_event("highfive" if kind == "highfive" else "dance_done", now, token=now)

    @property
    def game_busy(self) -> bool:
        return (getattr(self, "fetch_game", None) is not None
                or getattr(self, "basket_game", None) is not None
                or getattr(self, "precision_game", None) is not None
                or getattr(self, "rhythm_game", None) is not None)

    def _can_start_game(self, mode):
        if self.closed or self.companion.meal_in_progress:
            return False
        if mode == "pass" and GroundGame is None:
            return False
        if mode in {"fetch", "roll", "basket"} and FetchGame is None:
            return False
        if self.game_busy or self.pending_fetch:
            return (mode in SWITCHABLE_GAMES and self.pending_fetch_mode in SWITCHABLE_GAMES
                    and self.pending_fetch_mode != mode)
        return mode != "precision" or self._precision_layout()[2] is not None

    def _start_fetch(self, mode: str = "fetch") -> None:
        if not self._can_start_game(mode):
            return
        now = self._now()
        offered = self.companion.action == Action.INVITE_PLAY
        offered_from = None
        if offered and mode == "fetch" and self.animator is not None:
            box = self.animator.invite_orange_box()
            if box is not None and box[2] >= 4:
                x, y, side = box
                offered_from = Point(self.label.winfo_rootx() + round((x + side / 2) * self.render_scale),
                                     self.label.winfo_rooty() + round((y + side / 2) * self.render_scale))
        self._show_interaction(now, paint=False)
        self.pending_fetch_mode = mode
        self.pending_fetch_offered = offered
        if self.companion.action in {Action.SLEEP, Action.WAKE}:
            if self.companion.action == Action.SLEEP:
                self.companion = wake(self.companion, now)
            self.pending_fetch = True
            self._show_fetch_pending(mode)
            return
        if self.animator is not None and not offered:
            until=self.animator.finish_reaction_before("fetch",now,getattr(self,"last_actor_pose",None))
            if until is not None:
                self.companion=begin(self.companion,Action.NONE,now)
                self.pending_fetch=True
                self._show_fetch_pending(mode)
                self._show_current_frame()
                return
        self._begin_fetch(now, offered, mode, offered_from=offered_from)

    def _show_fetch_pending(self, mode: str) -> None:
        if self.rest_window is not None:
            self.rest_window.hide()
        self.games_menu.entryconfigure(self.cancel_fetch_index, state="normal")
        if mode in SWITCHABLE_GAMES:
            self._show_game_hint("噜噜在准备", "醒来或收好手上的东西后开始。", dismiss=True)

    def _cancel_story(self, now):
        action = self.companion.action
        if action == Action.WAKE and self.companion.wake_into in CUP_STORY_ACTIONS | {Action.GIFT_INVITE}:
            self.companion = replace(self.companion, wake_into=Action.NONE)
        elif action in CUP_STORY_ACTIONS or action == Action.GIFT_INVITE:
            if self.animator is not None:
                self.animator.finish_ground(now)
            self.companion = begin(self.companion, Action.NONE, now)
        self.story_manual = False
        self.cup_reply_press = False

    def _story_blocker(self, name):
        if self.closed:
            return "噜噜正在休息"
        if self.observation:
            return "先关闭纯观赏并应用设置，再和噜噜互动"
        if self.companion.meal_in_progress:
            return "噜噜正在吃饭，吃完就能互动了"
        if name == "cup" and (self.companion.action in CUP_STORY_ACTIONS
                              or self.companion.wake_into in CUP_STORY_ACTIONS):
            return "噜噜已经在扶杯子了"
        if name == "gift" and not self._can_start_gift():
            return "暂时不能送橘子"
        return ""

    def _start_cup_story(self):
        if self._story_blocker("cup"):
            return
        now = self._now()
        self._show_interaction(now, duration=0, paint=False)
        self.state = replace(self.state, mood=PetMood.IDLE)
        self.story_manual = True
        now = self._now()
        start = max(now, self.animator.exit_finishes_at) if self.animator is not None and self.animator.exit_segments else now
        self.companion = self._wake_or_begin(Action.CUP_ENTER, start)
        self._show_current_frame()

    def _play_story_from_settings(self, name):
        if name not in {"cup", "gift"}:
            return
        # The pet can start eating between two settings refreshes. A rejected
        # request must not discard an editor full of unapplied changes.
        if self._story_blocker(name):
            if self.settings_window is not None:
                self.settings_window.refresh_stories()
            return
        if self.settings_window is not None:
            self.settings_window.close()
        self._start_cup_story() if name == "cup" else self._start_gift_story()

    def _can_start_gift(self):
        return (not self.closed and GroundGame is not None and getattr(self.fetch_game, "mode", None) != "gift"
                and not self.companion.meal_in_progress and self.companion.action != Action.GIFT_INVITE
                and self.companion.wake_into != Action.GIFT_INVITE)

    def _start_gift_story(self):
        if not self._can_start_gift():
            return
        now = self._now()
        self._show_interaction(now, paint=False)
        self.story_manual = True
        start = max(now, self.animator.exit_finishes_at) if self.animator is not None and self.animator.exit_segments else now
        self.companion = self._wake_or_begin(Action.GIFT_INVITE, start)
        self._show_current_frame()

    def _speech_blocked(self):
        life = getattr(self, "life", None)
        return (self.closed or self.hidden or self.observation or self.state.paused or self.state.quiet_mode
                or self.drag_offset is not None or self.fetch_game is not None or self._settings_visible()
                or self.menu.winfo_ismapped() or self.rest_session.phase != RestPhase.IDLE
                or life and (life.away or not life.presence.value or life.model.pending or life.prompt and life.prompt.visible
                             or life.preview and not life.preview.closed))

    def _speech_event(self, event, now, token=None):
        speech = getattr(self, "speech", None)
        return bool(speech and speech.emit(event, now, enabled=self.preferences.behavior.speech_enabled,
                                           blocked=bool(self._speech_blocked()), token=token))

    def _hide_speech(self):
        if getattr(self, "speech", None):
            self.speech.clear()
        if getattr(self, "speech_window", None):
            self.speech_window.hide()

    def _tick_speech(self, now):
        if not getattr(self, "speech", None):
            return
        text = self.speech.tick(now, blocked=not self.preferences.behavior.speech_enabled or bool(self._speech_blocked()))
        if text:
            if self.speech_window is None:
                self.speech_window = SpeechBubble(self.root, self._hide_speech)
            actor = Rect(self.label.winfo_rootx(), self.label.winfo_rooty(),
                         self.label.winfo_width(), self.label.winfo_height())
            self.speech_window.show(text, self.region.display(self.display_id).work, anchor=actor)
        elif self.speech_window is not None and self.speech_window.visible:
            self.speech_window.hide()

    def _begin_fetch(self, now: float, offered: bool = False, mode: str = "fetch", *,
                     offered_from: Point | None = None) -> None:
        if self.rest_window is not None:
            self.rest_window.hide()
        self.pending_fetch_mode = mode
        if self.pending_fetch and self.game_card is not None:
            self.game_card.close()
            self.game_card = None
        self.pending_fetch = False
        self.pending_fetch_offered = False
        if mode == "precision":
            self._begin_precision(now)
            return
        self.fetch_invite_frame = self.animator.dense_token[1] if offered_from is not None else None
        offset = self._client_offset()
        origin = Point(self.root.winfo_x(), self.root.winfo_y())
        display=self.region.for_window(origin,self.root.winfo_width(),self.root.winfo_height())
        if mode in {"basket", "rhythm"}:
            actor = Rect(origin.x, origin.y, self.root.winfo_width(), self.root.winfo_height())
            try:
                self.game_card = GameCard(self.root, display.work, actor, stable_layout=True)
            except (OSError, tk.TclError):
                LOGGER.exception("Could not open the game card")
                self._cancel_fetch(restore=False)
                return
            if mode == "basket":
                self.basket_game = BasketGame(Hoop.on_display(display.work, origin, self.render_scale))
                try:
                    self.hoop_window = HoopWindow(self.root, self.basket_game.hoop, TRANSPARENT_COLOR)
                except (ImportError, OSError, tk.TclError):
                    LOGGER.exception("Could not open a click-through hoop")
                    self._cancel_fetch(restore=False)
                    return
            else:
                self.rhythm_game = RhythmGame(now)
                self.game_card.targets = (self.rhythm_game.palm_bounds(actor),)
                self.companion = begin(self.companion, Action.NONE, now)
                self.games_menu.entryconfigure(self.cancel_fetch_index, label="结束节奏击掌", state="normal")
                self._sync_minigames(now)
                self._show_current_frame()
                return
        free_drag = mode in {"fetch", "basket", "roll"}
        direction = -1 if self.root.winfo_pointerx() < origin.x + 96 * self.render_scale else 1
        variant = choose_variant(self.last_fetch_variant, now >= self.next_fetch_flair_at) if mode == "fetch" else "plain"
        steady = mode == "pass" and now >= self.next_fetch_flair_at and self.director.rng.random() < 0.2
        self.fetch_game = (FetchGame(origin,Bounds.for_work_area(display.work,self.render_scale),
                                      now,True,offset,variant,self.render_scale,
                                      display.work, mode="roll" if mode == "roll" else "fetch",
                                      basket=self.basket_game, roll_direction=direction, offered_from=offered_from,
                                      recovery=(self.animator.prepare_recovery() if self.animator is not None
                                                and not self.preferences.behavior.reduced_motion else None))
                           if free_drag else GroundGame(origin, display.work, now, self.render_scale, offset, mode,
                                                        direction, steady=steady))
        self.ground_awarded = 0
        self.last_fetch_variant = variant
        if variant != "plain" or steady:
            self.next_fetch_flair_at = now + 60
        self.fetch_awarded = False
        self.companion = begin(self.companion, Action.NONE, now)
        self.motion = Motion(float(origin.x), float(origin.y))
        self.last_motion_at = now
        fruit = self.prop_frames[0]
        gift = mode == "gift"
        side = fruit.width()
        if gift and self.gift_activation is None:
            try:
                self.gift_activation = noactivate_on_hit(self.root, self.label, self._gift_at)
            except OSError:
                LOGGER.exception("Could not preserve focus when taking the gift")
        if self.toy_window is not None and (gift or self.toy_window.free_drag != free_drag
                                            or self.toy_window.image.width() != side):
            self.toy_window.close()
            self.toy_window = None
        if gift and self.animator is not None:
            from PIL import Image, ImageOps

            size = round(GIFT_FRUIT_SIZE * self.render_scale)
            image = self.animator.props[0].resize((size, size), Image.Resampling.LANCZOS)
            # Point the leaf into the hand so the fruit emerges flesh first.
            if direction > 0:
                image = ImageOps.mirror(image)
            self.gift_art = image if MACOS else color_key_image(image)
        if not gift and self.toy_window is None:
            rotation_frames = None
            if self.animator is not None:
                from PIL import Image
                rotation_frames = [fruit]
                for angle in range(20, 360, 20):
                    image = self.animator.props[0].rotate(-angle, resample=Image.Resampling.BICUBIC)
                    image = image.resize((side, side), Image.Resampling.LANCZOS)
                    image.putalpha(image.getchannel("A").point(lambda a: 255 if a >= 96 else 0))
                    rotation_frames.append(ImageTk.PhotoImage(image, master=self.root))
            self.toy_window = ToyWindow(self.root, fruit, TRANSPARENT_COLOR,
                                        self._grab_toy, self._drag_toy, self._release_toy, self._cancel_fetch,
                                        rotation_frames, free_drag=free_drag, owned=True,
                                        on_drag_cancel=self._abort_toy_drag)
        if self.basket_game is not None:
            hoop = self.basket_game.hoop
            center = self.fetch_game.initial_ball
            half = side // 2
            self.game_card.targets = (
                Rect(center.x - half, center.y - half, side, side),
                Rect(hoop.x - hoop.width // 2, hoop.y - hoop.width // 2, hoop.width, hoop.width),
                Rect(hoop.x - half, hoop.y - round(35*self.render_scale) - half, side, side),
            )
        self.games_menu.entryconfigure(self.cancel_fetch_index, state="normal")
        self._sync_minigames(now)
        self._show_current_frame()
        if not gift and self.fetch_game is not None:
            game = self.fetch_game
            floor = (round(game.roll_y + game.radius) if mode in {"roll", "pass"} else None)
            self.toy_window.show(game.ball_position, floor=floor)

    def _settle_game(self, now):
        self.state = replace(self.state, mood=PetMood.IDLE, last_interaction_at=now)
        self.happy_until = 0.0
        self.companion = postpone_habits(begin(self.companion, Action.NONE, now), now)
        self.work_buddy = self.work_buddy.postpone(now)

    def _discard_cancelled_pose(self, now):
        if self.animator is not None:
            self.animator.discard_cancelled_pose(now)
        self.last_render_request = self.display_frame = None

    def _cancel_fetch(self, restore: bool = True, *, paint: bool = True) -> None:
        preparing = self.pending_fetch
        self.pending_fetch = False
        self.pending_fetch_offered = False
        self.fetch_invite_frame = None
        self.story_manual = False
        game = self.fetch_game
        minigame = self._close_minigames()
        self.games_menu.entryconfigure(self.cancel_fetch_index, label="结束橘子游戏", state="disabled")
        # The resume path advances animation timestamps by the entire pause.
        # Any new timestamps created while frozen must use that same clock.
        now = self.paused_at if self.paused_at is not None else self._now()
        if minigame or game is not None or (preparing and self.companion.action == Action.NONE):
            self._settle_game(now)
        if game is None:
            return
        ground = GroundGame is not None and isinstance(game, GroundGame)
        gift = ground and game.mode == "gift"
        if self.animator is not None and not (gift and not game.active):
            self.animator.finish_ground(now)
        game.cancel()
        self.fetch_game = None
        self.gift_art = None
        if self.toy_window is not None:
            if ground and game.mode == "pass" and not restore:
                self.toy_window.retire()
            else:
                self.toy_window.hide()
        if restore:
            self.return_target = game.origin
            self.ambient_motion.returning_home = not is_near(
                Point(round(self.motion.x), round(self.motion.y)), game.origin, radius=2)
        if self.state.paused or (gift and self.gift_hit is not None):
            # Removing a game must also remove its painted prop while paused.
            self.gift_hit = None
            self.last_render_request = None
            if self.state.paused:
                self._discard_cancelled_pose(now)
            if paint:
                self._show_current_frame()

    def _close_minigames(self) -> bool:
        has_minigame = any(getattr(self, name, None) is not None
                           for name in ("basket_game", "rhythm_game", "precision_game"))
        for name in ("game_card", "hoop_window", "roll_target_window"):
            window = getattr(self, name, None)
            if window is not None:
                window.close()
                setattr(self, name, None)
        self.basket_game = self.rhythm_game = None
        if getattr(self, "precision_toy", None) is not None:
            self.precision_toy.hide()
        if getattr(self, "precision_game", None) is not None:
            self.gaze = Gaze()
        self.precision_game = None
        return has_minigame

    def _precision_layout(self):
        origin = Point(self.root.winfo_x(), self.root.winfo_y())
        actor = Rect(origin.x, origin.y, self.root.winfo_width(), self.root.winfo_height())
        work = self.region.for_window(origin, actor.width, actor.height).work
        offset = Point(self.label.winfo_rootx() - origin.x, self.label.winfo_rooty() - origin.y)
        floor = ground_anchor(origin, self.render_scale, offset).y
        return work, actor, RollLane.on_display(work, actor, floor, self.render_scale)

    def _sync_games_menu(self) -> None:
        busy = self.game_busy or self.pending_fetch
        for index, (mode, label) in enumerate(GAME_CHOICES):
            selected = busy and self.pending_fetch_mode == mode
            if selected:
                label += "（准备中）" if self.pending_fetch else "（进行中）"
            self.games_menu.entryconfigure(index, label=label,
                                           state="normal" if self._can_start_game(mode) else "disabled")
        self.games_menu.entryconfigure(self.cancel_fetch_index, state="normal" if busy else "disabled")

    def _begin_precision(self, now: float) -> None:
        self.pending_fetch = False
        work, actor, lane = self._precision_layout()
        if lane is None:
            return
        self.precision_game = PrecisionRoll(lane, now)
        self.gaze = Gaze()
        try:
            self.game_card = GameCard(self.root, work, actor, stable_layout=True)
            first = lane.start.x - lane.direction * lane.pull_limit
            last = lane.start.x + lane.direction * lane.distance
            pad = round(lane.radius + 4)
            self.game_card.targets = (Rect(round(min(first, last)) - pad, lane.start.y - pad,
                                           round(abs(first - last)) + 2*pad, 2*pad),)
            self.roll_target_window = RollTargetWindow(self.root, TRANSPARENT_COLOR)
            if self.precision_toy is None:
                fruit = self.prop_frames[0]
                rotation = [fruit]
                if self.animator is not None:
                    from PIL import Image
                    size = fruit.width(), fruit.height()
                    for angle in range(20, 360, 20):
                        image = self.animator.props[0].rotate(-angle, resample=Image.Resampling.BICUBIC)
                        rotation.append(ImageTk.PhotoImage(color_key_image(image.resize(size, Image.Resampling.LANCZOS)),
                                                           master=self.root))
                self.precision_toy = ToyWindow(self.root, fruit, TRANSPARENT_COLOR, self._grab_precision,
                                               self._aim_precision, self._release_precision, self._cancel_fetch,
                                               rotation, free_drag=True, on_drag_cancel=self._cancel_precision_aim)
            self.games_menu.entryconfigure(self.cancel_fetch_index, state="normal")
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.companion = begin(self.companion, Action.NONE, now)
            self._paint_precision()
            self._sync_minigames(now)
        except (OSError, tk.TclError):
            LOGGER.exception("Could not open the precision roll game")
            self._cancel_fetch(restore=False)

    def _grab_precision(self, point: Point) -> bool:
        game = self.precision_game
        if game is None:
            return False
        now = self._now()
        grabbed = game.grab(now, point)
        self._sync_minigames(now)
        return grabbed and self.precision_game is game

    def _aim_precision(self, point: Point) -> None:
        if self.precision_game is not None:
            self.precision_game.drag(point)
            self.precision_toy.follow_drag(self.precision_game.ball_position)
            if self.game_card is not None:
                game = self.precision_game
                self.game_card.power(game.power, game.minimum_pull/game.lane.pull_limit)

    def _cancel_precision_aim(self) -> None:
        game = self.precision_game
        if game is not None and game.phase == RollPhase.AIM:
            now = self._now()
            game.cancel_aim(now)
            self._paint_precision()
            self._sync_minigames(now)

    def _release_precision(self, point: Point) -> None:
        game = self.precision_game
        if game is not None:
            now = self._now()
            previous = game.phase
            game.release(now, point)
            if game.phase != previous:
                self._paint_precision()
                self._sync_minigames(now)

    def _paint_precision(self) -> None:
        game = self.precision_game
        if game.phase == RollPhase.CLOSED:
            return
        center, half = game.target
        self.roll_target_window.show(center, half, game.lane.start.y, game.lane.radius,
                                     game.phase == RollPhase.FEEDBACK and game.hit)
        angle = 0 if self.preferences.behavior.reduced_motion else game.angle
        self.precision_toy.show(game.ball_position, angle)

    def _advance_precision(self, now: float) -> None:
        game = self.precision_game
        previous = game.phase
        game.advance(now)
        if game.phase == RollPhase.CLOSED:
            self._cancel_fetch(restore=False)
        elif game.phase == RollPhase.RESULTS:
            if previous != game.phase:
                self.precision_toy.hide()
                self.roll_target_window.window.withdraw()
        else:
            if (previous == RollPhase.ROLL and game.phase == RollPhase.FEEDBACK and game.hit
                    and not self.state.quiet_mode and not self.preferences.behavior.reduced_motion):
                self.companion = begin(self.companion, Action.NOD, now)
            self._paint_precision()
        if game.phase != previous and game.phase != RollPhase.CLOSED:
            self._sync_minigames(now)

    def _show_game_hint(self, title: str, detail: str, *, dismiss: bool = False) -> None:
        try:
            if self.game_card is None:
                origin = Point(self.root.winfo_x(), self.root.winfo_y())
                actor = Rect(origin.x, origin.y, self.root.winfo_width(), self.root.winfo_height())
                work = self.region.for_window(origin, actor.width, actor.height).work
                self.game_card = GameCard(self.root, work, actor)
            self.game_card.show(title, detail, (("结束", self._cancel_fetch),) if dismiss else ())
        except (OSError, tk.TclError):
            LOGGER.exception("Could not show the game hint")
            self._cancel_fetch(restore=False)

    def _sync_orange_hint(self, now: float) -> None:
        game = self.fetch_game
        if self.basket_game is not None or self.pending_fetch or game is None:
            return
        if isinstance(game, FetchGame) and game.mode == "fetch":
            keyboard = self.game_keys.focused() and not self.state.paused
            if game.phase == FetchPhase.READY and now - game.phase_at < 4:
                detail = ("拖动橘子甩出去，或按空格轻抛。" if keyboard
                          else "拖住橘子，甩动后松手。噜噜会捡回来。")
                self._show_game_hint("玩丢橘子", detail)
                return
            if game.phase == FetchPhase.DELIVER and keyboard:
                self._show_game_hint("橘子捡回来啦", "按空格收下，或拖动橘子再丢。")
                return
        elif self._passing_orange() and game.phase == GroundPhase.WAIT:
            if self.state.paused:
                detail = "已暂停。点橘子可继续并推回。"
            elif self.game_keys.focused():
                detail = "点橘子或按空格，推回给噜噜。"
            else:
                detail = "点一下橘子，推回给噜噜。"
            self._show_game_hint(f"把橘子推给你 · {game.round_index+1}/3", detail)
            return
        if self.game_card is not None:
            self.game_card.close()
            self.game_card = None

    def _replay_minigame(self) -> None:
        """Return and the card button must honor the same displayed result and deadline."""
        card = self.game_card
        if card is None or not card.replay_action or self.drag_offset is not None:
            return
        now = self._now()
        self._sync_minigames(now)
        if self.game_card is not card or not card.replay_action:
            return
        if self.precision_game is not None:
            self._cancel_fetch(restore=False)
            self._start_fetch("precision")
        elif self.basket_game is not None:
            self._cancel_fetch(restore=False)
            if self.animator is not None:
                self.animator.finish_ground(now)
            self._begin_fetch(now, mode="basket")
        elif self.rhythm_game is not None:
            if not self.rhythm_game.retry(now):
                self._settle_game(now)
                self.rhythm_game = RhythmGame(now)
            self._sync_minigames(now)
            self._show_current_frame()

    def _rhythm_input(self, now, point=None):
        game = self.rhythm_game
        previous = game.phase
        hit = game.beat(now) if point is None else game.press(now, *point)
        if hit or previous != game.phase:
            self._sync_minigames(now)
            self._show_current_frame()

    def _passing_orange(self):
        return GroundGame is not None and isinstance(self.fetch_game, GroundGame) and self.fetch_game.mode == "pass"

    def _hand_game(self):
        return self.basket_game is None and getattr(self.fetch_game, "mode", None) in {"fetch", "pass"}

    def _orange_space(self):
        if self.pending_fetch:
            return self.pending_fetch_mode in {"fetch", "pass"}
        if not self._hand_game():
            return False
        # Consume early presses too. A held key must not act on the next
        # waiting pose, the returned fruit, or the end of a mouse drag.
        if self.state.paused or self.drag_offset is not None:
            return True
        game = self.fetch_game
        if self._passing_orange():
            if game.phase == GroundPhase.WAIT:
                self._grab_toy(game.ball_position)
        elif game.phase in {FetchPhase.READY, FetchPhase.DELIVER}:
            # Reuse the same zero-travel tap as a click. No pointer capture
            # is needed for either the short throw or the handoff.
            ball = game.ball_position
            if self._grab_toy(ball):
                self._release_toy(ball)
                if self.fetch_game is game:
                    self._advance_fetch(self._now(), 0)
        return True

    def _game_key(self, key):
        card = self.game_card
        # GameKeys accepts events only from the focused pet. The settings
        # editor can stay open with unsaved changes while Lulu has focus.
        if self.closed or self.hidden or self.observation or self.menu.winfo_ismapped():
            return False
        if key == "space" and self._orange_space():
            return True
        if card is None or not self.game_busy or self.state.paused:
            return False
        if self.drag_offset is not None:
            # Consume the press so a held Space cannot fire just after release.
            return True
        now = self._now()
        game = self.precision_game
        if key == "Return":
            action = card.replay_action
            if action:
                action()
            return True
        if game is not None and key in {"space", "Up", "Down"}:
            if key == "space":
                changed = game.launch_from_keys(now)
            else:
                changed = game.adjust_power(now, 1 if key == "Up" else -1)
            if changed or game.phase == RollPhase.CLOSED:
                self._paint_precision()
                self._sync_minigames(now)
            return True
        if self.basket_game is not None and (key in ARROW_STEPS or key == "space"):
            game = self.fetch_game
            if game is None or self._finish_expired_fetch(now):
                return True
            moved = game.drop_basket(now) if key == "space" else game.aim_basket(now, *ARROW_STEPS[key])
            if moved:
                self.toy_window.show(game.ball_position)
                self._sync_minigames(now)
            return True
        if key == "space" and self.rhythm_game is not None:
            self._rhythm_input(now)
            return True
        return False

    def _sync_minigames(self, now: float) -> None:
        # The context menu suspends motion, but the displayed turn can
        # still expire. Reuse the usual return-home and overlay cleanup.
        if self._finish_expired_fetch(now):
            return
        if getattr(self, "game_card", None) is None:
            return
        if self.rhythm_game is not None:
            self.rhythm_game.advance(now)
        basket = self.basket_game
        if ((self.precision_game is not None and self.precision_game.expire(now))
                or (basket is not None and basket.result_until is not None and now >= basket.result_until)
                or (self.rhythm_game is not None and self.rhythm_game.phase == RhythmPhase.CLOSED)):
            self._cancel_fetch(restore=False)
            return
        self._paint_game_card(now)

    def _refresh_game_hints(self):
        # A native FocusIn may arrive after the click handler. Update the
        # displayed instructions without advancing a demo or a shot.
        if self.closed:
            return
        if self._hand_game():
            self._sync_orange_hint(self.paused_at if self.paused_at is not None else self._now())
        elif self.game_card is not None and self.game_card.key is not None:
            self._paint_game_card(self._now())

    def _paint_game_card(self, now: float) -> None:
        card = self.game_card
        compact = None
        dismiss = (("结束", self._cancel_fetch),)
        basket = self.basket_game
        rhythm = self.rhythm_game
        precision = getattr(self, "precision_game", None)
        keyboard = self.game_keys.focused()
        if precision is not None:
            if precision.phase == RollPhase.AIM:
                card.power(precision.power, precision.minimum_pull/precision.lane.pull_limit)
            else:
                current = len(precision.results) if precision.phase in (RollPhase.READY, RollPhase.ROLL) else None
                card.progress(precision.shots_per_round, precision.results, current)
            if precision.phase == RollPhase.RESULTS:
                title, detail = f"滚准结束 · {precision.score} / {precision.shots_per_round} 球", "整颗停在框里才得分。"
                buttons = (("再来一局", self._replay_minigame),) + dismiss
            else:
                title = f"橘子滚准 · 第 {precision.shot} / {precision.shots_per_round} 球 · 得分 {precision.score}"
                side = "左" if precision.lane.direction > 0 else "右"
                if precision.phase == RollPhase.AIM and precision.keyboard_aim and not keyboard:
                    detail = f"已保留 {round(precision.power*100)}% 力道。\n点噜噜或拖橘子继续。"
                elif precision.phase == RollPhase.AIM and precision.keyboard_aim:
                    detail = (f"力道 {round(precision.power*100)}% · ↑ 加力  ↓ 减力\n"
                              + ("按空格出手。" if precision.pull >= precision.minimum_pull else "加力过白线再出手。"))
                elif precision.phase == RollPhase.AIM:
                    detail = f"往{side}拉，拉得越远力越大。\n未过白线松手，不计次数。"
                elif precision.phase == RollPhase.ROLL:
                    detail = f"这一球用了 {round(precision.power*100)}% 力道。\n等橘子停稳再看结果。"
                elif precision.phase == RollPhase.FEEDBACK:
                    if precision.hit:
                        detail = "整颗橘子都在框里，得一分！"
                    elif precision.stop_offset < 0:
                        detail = "还差一点，橘子没滚够远。"
                    else:
                        detail = "力道大了些，橘子滚过了框。"
                else:
                    detail = (f"往{side}拉再松手，整颗进框。\n↑↓ 调力，空格出手。" if keyboard else
                              f"把橘子往{side}拉，再松手。\n整颗停在蓝框里才得分。")
                buttons = dismiss
        elif basket is not None:
            card.progress(basket.shots_per_round, basket.results, len(basket.results))
            if basket.result_until is not None:
                title = f"投篮结束 · {basket.score} / 3 球"
                detail = "想再投三球吗？"
                compact = ((f"{basket.score}/3", "命中") if card.narrow else
                           (f"投中 {basket.score}/3", "回车重开" if keyboard else "再来吗？"))
                buttons = (("再来一局", self._replay_minigame),) + dismiss
            else:
                shot = basket.shots if basket.in_flight else basket.shots + 1
                title = f"橘子投篮 · 第 {shot} / 3 投 · {basket.score} 球"
                detail, hint = self._basket_instructions(basket, keyboard, card.narrow)
                compact = (f"第{shot}投·{basket.score}分" if card.narrow else f"投篮 {shot}/3 · {basket.score} 分", hint)
                buttons = dismiss if not basket.in_flight else ()
        elif rhythm is not None:
            phase = rhythm.phase
            buttons = dismiss
            beat = rhythm.demo_beat(now) if phase == RhythmPhase.DEMO else None
            current = beat-1 if beat else rhythm.hits if phase == RhythmPhase.INPUT else None
            card.progress(rhythm.beats, (True,)*rhythm.hits, current)
            if phase == RhythmPhase.DEMO:
                title = f"示范 · {rhythm.beats} 拍"
                detail = "先看噜噜抬掌，记住间隔。" if beat is None else f"第 {beat} 拍 · 先看示范"
            elif phase == RhythmPhase.INPUT:
                title = f"轮到你 · {rhythm.hits} / {rhythm.beats} 拍"
                if keyboard:
                    detail = "跟着节拍点掌心或按空格。"
                else:
                    detail = "点掌心开始，跟着刚才的节奏。" if not rhythm.hits else "继续点掌心，保持刚才的节奏。"
            elif phase == RhythmPhase.NEXT:
                title = f"这一轮完成 · {rhythm.beats} 拍"
                detail = "下一轮马上开始。"
            elif phase == RhythmPhase.MISSED:
                title, detail = "这一拍没跟上", "再看一遍示范吧。"
                if rhythm.retry_available:
                    buttons = (("再试一次", self._replay_minigame),) + dismiss
                else:
                    detail = "可以从两拍重新来。"
                    buttons = (("再来一局", self._replay_minigame),) + dismiss
            else:
                title, detail = "完成四拍", "最后一轮完成了。"
                buttons = (("再来一局", self._replay_minigame),) + dismiss
        else:
            return
        if keyboard and len(buttons) > 1:
            again = "重试" if rhythm and rhythm.retry_available and rhythm.phase == RhythmPhase.MISSED else "重开"
            detail += f"\n回车{again} · Esc 结束"
        try:
            card.show(title, detail, buttons, compact=compact)
        except (OSError, tk.TclError):
            LOGGER.exception("Could not show a nonactivating game card")
            self._cancel_fetch(restore=False)

    def _basket_instructions(self, basket, keyboard, narrow):
        if basket.in_flight:
            if basket.hit:
                return "进球！噜噜正在把橘子捡回。", "进球啦！"
            return "噜噜会捡回这一球。", "等噜噜捡回来"
        game = self.fetch_game
        if not game or game.phase != FetchPhase.READY or not keyboard:
            if game and game.basket_aim and game.phase == FetchPhase.READY:
                return "位置已保留。\n点噜噜或拖橘子继续。", "点噜噜接着投"
            return "拖到篮圈上方松手。\n整颗落入才得分。", "拖到篮圈上方" if narrow else "拖到篮圈上方松手"
        if not game.basket_aim:
            return "拖到篮圈上方松手。\n也可用方向键和空格。", "方向键+空格" if narrow else "方向键移动，空格松手"
        if game.over_basket:
            return "对准了！\n按空格松手。", "空格松手" if narrow else "对准了，空格松手"
        if game.ball_position.y >= basket.hoop.y:
            hint, short = "按 ↑ 抬到篮圈上方。", "↑ 向上移"
        elif game.ball_position.x < basket.hoop.x:
            hint, short = "按 → 向右对准篮圈。", "→ 向右移"
        else:
            hint, short = "按 ← 向左对准篮圈。", "← 向左移"
        return hint + "\n方向键移动，空格松手。", short if narrow else hint

    def _rhythm_press(self, event: tk.Event) -> bool:
        rhythm = getattr(self, "rhythm_game", None)
        if rhythm is None:
            return False
        x = event.x_root - self.label.winfo_rootx()
        y = event.y_root - self.label.winfo_rooty()
        if self._opaque_at(x, y):
            if not self.game_keys.focused():
                focus_on_click(self.label)
            self._rhythm_input(self._now(), (x / self.label.winfo_width(), y / self.label.winfo_height()))
        return True

    def _finish_expired_fetch(self, now: float) -> bool:
        game = getattr(self, "fetch_game", None)
        if FetchGame is None or not isinstance(game, FetchGame) or self.state.paused or not game.expire(now):
            return False
        self._advance_fetch(now, 0)
        return True

    def _grab_toy(self, pointer: Point) -> bool:
        if self.fetch_game is None:
            return False
        if self.state.paused:
            self.paused_var.set(False)
            self._toggle_paused()
        if GroundGame is not None and isinstance(self.fetch_game, GroundGame):
            now = self._now()
            self.fetch_game.tap(now)
            if self._passing_orange():
                self._sync_orange_hint(now)
            return False
        game, now = self.fetch_game, self._now()
        if self._finish_expired_fetch(now):
            return False
        if self.basket_game is None and self.fetch_game.delivered and not self.fetch_awarded:
            self.fetch_awarded = True
            self._record_bond("fetch", now)
        previous = game.phase
        game.grab(now, pointer)
        dragging = game.phase == FetchPhase.DRAGGING
        taking_roll = (game.mode == "roll" and (previous in {
            FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH, FetchPhase.ROLL_PUSH}
            or previous == FetchPhase.FLIGHT and game.roll_auto))
        if dragging and self.animator is not None and (self.fetch_invite_frame is not None or taking_roll):
            self.animator.finish_ground(now)
            self.fetch_invite_frame = None
        if dragging and self.basket_game is not None:
            self._sync_minigames(now)
        return dragging and self.fetch_game is game

    @property
    def gift_region(self) -> tuple[int, int, int, int] | None:
        hit = self.gift_hit
        return hit.bounds if hit is not None else None

    def _gift_at(self, x: int, y: int) -> bool:
        """Shared by Tk bindings and the native callback. Keep it free of Tcl calls."""
        game, hit = self.fetch_game, getattr(self, "gift_hit", None)
        return (hit is not None and getattr(game, "mode", None) == "gift"
                and game.phase == GroundPhase.WAIT and self.drag_offset is None and hit.contains(x, y))

    def _drag_toy(self, pointer: Point) -> None:
        if self.fetch_game is not None and not self.state.paused:
            now = self._now()
            self.fetch_game.drag(now, pointer)
            if not self.fetch_game.active:
                self._advance_fetch(now, 0)
                return
            if self.toy_window is not None:
                self.toy_window.follow_drag(self.fetch_game.ball_position)

    def _abort_toy_drag(self) -> None:
        now = self._now()
        if FetchGame is not None and isinstance(self.fetch_game, FetchGame) and not self._finish_expired_fetch(now):
            game = self.fetch_game
            game.abort_drag(now)
            if game.basket is not None and game.phase == FetchPhase.READY:
                self.toy_window.show(game.ball_position)
                self._sync_minigames(now)

    def _release_toy(self, pointer: Point) -> None:
        now = self._now()
        if self.fetch_game is not None and not self.state.paused and not self._finish_expired_fetch(now):
            before = self.fetch_game.round_index
            self.fetch_game.release(now, pointer)
            if self.fetch_game.round_index != before:
                self.fetch_awarded = False
            if self.basket_game is not None:
                if self.fetch_game.phase == FetchPhase.READY:
                    self.toy_window.show(self.fetch_game.ball_position)
                self._sync_minigames(now)

    def _advance_fetch(self, now: float, dt: float) -> None:
        game = self.fetch_game
        if GroundGame is not None and isinstance(game, GroundGame):
            self._advance_ground(now, dt)
            self._sync_orange_hint(now)
            return
        position = Point(self.root.winfo_x(), self.root.winfo_y())
        if game.canvas_gutter:
            position=Point(round(self.motion.x),round(self.motion.y))
        before_phase=game.phase
        basket = self.basket_game
        before_hit = basket is not None and basket.hit
        game.advance(now, position)
        if game.phase != FetchPhase.READY:
            self.fetch_invite_frame = None
        if (game.recovery is not None or game.mode == "roll") and game.phase != before_phase and game.phase in {
                FetchPhase.PICKUP, FetchPhase.CARRY}:
            self.motion=Motion(float(position.x),float(position.y))
        if game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}:
            if game.phase == FetchPhase.CHASE:
                self.ambient_motion.walk_remaining = hypot(game.target.x-self.motion.x,
                                                           game.target.y-self.motion.y) / self.render_scale
            self.motion = game.move_pet(self.motion, dt)
            moved = Point(round(self.motion.x), round(self.motion.y))
            self._place(game.window_position(moved))
            game.last_pet = moved
        if self.basket_game is None and game.delivered and not self.fetch_awarded:
            self.fetch_awarded = True
            self._record_bond("fetch", now)
        if not game.active:
            if self.basket_game is not None and self.basket_game.complete:
                if self.animator is not None:
                    self.animator.finish_ground(now)
                self.fetch_game = None
                self.toy_window.hide()
                self.basket_game.result_until = now + 9
                self._settle_game(now)
                self.companion = begin(self.companion, Action.NOD, now)
                self._sync_minigames(now)
                return
            success, origin = game.success, game.origin
            self._cancel_fetch(restore=False)
            self.return_target = origin if not is_near(position, origin, 3) else None
            self.ambient_motion.returning_home = self.return_target is not None
            self.state = record_interaction(self.state, now)
            ending=(Action.BAG,Action.WORK_BREATHE) if success else ()
            self.companion = begin(self.companion,Action.NOD if success else Action.WAVE,now,ending)
            if success:self.director.context("post-fetch",now)
            self.companion = postpone_habits(self.companion, now)
            if success:
                self._speech_event("game_done", now)
            return
        if (game.mode == "roll" and game.recovery is not None and game.phase != before_phase
                and game.phase in {FetchPhase.PICKUP, FetchPhase.DELIVER}):
            # Swap the filmed fruit and the toy HWND in the same paint cycle.
            self._show_current_frame()
        actor_pickup = (self.animator is not None and game.recovery is None and game.mode == "fetch"
                        and game.phase in {FetchPhase.PICKUP, FetchPhase.CARRY})
        if actor_pickup and before_phase != game.phase:
            # Queue both changes in the same Tk turn. Pickup and carry use
            # one photo for the actor and fruit, so their seam has one owner.
            self._show_current_frame()
        if actor_pickup or (game.recovery is not None and game.phase in {FetchPhase.PICKUP,FetchPhase.CARRY}):
            self.toy_window.hide()
        elif (game.phase in {FetchPhase.READY, FetchPhase.DRAGGING, FetchPhase.FLIGHT,
                            FetchPhase.ROLL_LOOK, FetchPhase.ROLL_REACH, FetchPhase.ROLL_PUSH,
                            FetchPhase.INSPECT, FetchPhase.FUMBLE, FetchPhase.EDGE_ROLL,
                            FetchPhase.CHASE, FetchPhase.PICKUP, FetchPhase.DELIVER}
                or game.phase == FetchPhase.CARRY and (self.animator is None or game.mode == "roll")):
            rolling = game.mode == "roll" and game.phase not in {
                FetchPhase.PICKUP, FetchPhase.CARRY, FetchPhase.DELIVER}
            ball = game.ball_position
            floor = round(game.roll_y + game.radius) if rolling and abs(ball.y - game.roll_y) <= 2 else None
            self.toy_window.show(ball, game.body.angle if rolling else 0.0, floor=floor)
        else:
            self.toy_window.hide()
        if basket is not None and (basket.hit != before_hit or
                                   game.phase == FetchPhase.READY and before_phase != game.phase):
            # Re-enable the card with the returned orange, in the same Tk turn.
            self._sync_minigames(now)
        self._sync_orange_hint(now)

    def _advance_ground(self, now, dt):
        game = self.fetch_game
        position = Point(self.root.winfo_x(), self.root.winfo_y())
        game.advance(now, position)
        if game.moving:
            self.motion = ease_toward(self.motion, game.target, dt, self.render_scale)
            moved = Point(round(self.motion.x), round(self.motion.y))
            self._place(moved)
            game.last_pet = moved
        while self.ground_awarded < game.round_index:
            self.ground_awarded += 1
            self._record_bond("fetch", now)
        if not game.active:
            origin, success = game.origin, game.success
            gift, manual = game.mode == "gift", self.story_manual
            self._cancel_fetch(restore=False)
            self.return_target = origin if not is_near(position, origin, 3) else None
            self.state = record_interaction(self.state, now)
            ending = Action.NONE if gift else Action.NOD if success else Action.WAVE
            self.companion = begin(self.companion, ending, now)
            self.companion = postpone_habits(self.companion, now)
            if gift and (manual or success):
                self._speech_event("gift_received" if success else "gift_timeout", now)
            elif success:
                self._speech_event("game_done", now)
            return
        if game.mode != "gift":
            self.toy_window.show(game.ball_position, game.body.angle, opacity=game.opacity, floor=game.floor)

    def _pat_from_menu(self) -> None:
        now = self._now()
        self._show_interaction(now, paint=False, keep_bedding=True)
        self.companion = touch_head(self.companion, now, held=False)
        self._show_current_frame()

    def _feed_from_menu(self, feedback_seconds: float = 1.5) -> None:
        # Both the menu and pouch own the same visible meal or satiety response.
        # Repeated requests must not start a happy animation behind it.
        underway = self.companion.meal_in_progress or self.companion.action == Action.FULL
        if underway and not self.state.paused:
            return
        now = self._now()
        self._show_interaction(now, duration=feedback_seconds, paint=False, keep_bedding=True)
        now = self._now()
        self.companion = feed(self.companion, now)
        if self.companion.action == Action.FULL:
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.happy_until = now
        elif self.companion.action == Action.FEED:
            self.director.context("post-meal", now)
        self._show_current_frame()

    def _highfive_from_menu(self) -> None:
        now = self._now()
        self._show_interaction(now, paint=False)
        self.companion = highfive(self.companion, now)
        self._show_current_frame()

    def _cursor_chase_unavailable(self, now: float) -> str:
        if not self.state.chase_enabled:
            return "追逐已关闭"
        if self.state.quiet_mode:
            return "安静模式不可用"
        if self.state.work_mode:
            return "陪我工作时不可用"
        if self.preferences.behavior.reduced_motion:
            return "减少动效时不可用"
        if self.state.paused or self.observation:
            return "互动已暂停"
        if (self.state.mood in {PetMood.CHASE, PetMood.POKE} or self.return_target is not None
                or getattr(self, "game_busy", False) or self.fetch_game is not None or self.drag_offset is not None
                or is_resting(self.state, now) or self.nest_phase is not None or self.companion.action != Action.NONE):
            return "当前互动还在进行"
        return ""

    def _sync_interaction_menu(self) -> None:
        meal = self.companion.meal_in_progress
        for index in range(self.brush_menu_index + 1):
            if index not in {self.chase_menu_index, self.gift_menu_index, self.cup_menu_index}:
                self.interaction_menu.entryconfigure(index, state="disabled" if meal else "normal")
        self.interaction_menu.entryconfigure(self.feed_menu_index, label="喂噜噜（正在吃饭）" if meal else "喂噜噜")
        self.interaction_menu.entryconfigure(self.cup_menu_index, state="disabled" if self._story_blocker("cup") else "normal")
        self.interaction_menu.entryconfigure(self.gift_menu_index, state="disabled" if self._story_blocker("gift") else "normal")
        self._sync_cursor_chase_menu()

    def _sync_cursor_chase_menu(self) -> None:
        reason = self._cursor_chase_unavailable(self._now())
        label = f"逗噜噜追一下（{reason}）" if reason else "逗噜噜追一下"
        self.interaction_menu.entryconfigure(self.chase_menu_index, label=label,
                                             state="disabled" if reason else "normal")

    def _chase_from_menu(self) -> None:
        now = self._now()
        if not self._cursor_chase_unavailable(now):
            self.state = self._begin_cursor_chase(self.state, now, manual=True)
            self.companion = postpone_habits(self.companion, now)
            self._show_current_frame()

    def _begin_cursor_chase(self, state: PetState, now: float, *, manual: bool = False) -> PetState:
        self.chase_origin = Point(self.root.winfo_x(), self.root.winfo_y())
        self.motion = Motion(float(self.chase_origin.x), float(self.chase_origin.y))
        if hasattr(self, "ambient_motion"):
            self.ambient_motion.begin_chase(manual=manual)
        return start_chase(state, now, manual=manual)

    def _end_cursor_chase(self, state: PetState, now: float) -> PetState:
        self.return_target = self.chase_origin
        self.chase_origin = None
        ambient = getattr(self, "ambient_motion", None)
        manual = ambient is not None and ambient.manual_chase
        if ambient is not None:
            ambient.returning_home = self.return_target is not None
        self.nap_after_return = not manual
        result = finish_poke(state, now=now)
        if manual:
            return replace(result, mood=PetMood.IDLE)
        self.companion = replace(self.companion, settled_for=state.last_interaction_at)
        return result

    def _balance_from_menu(self) -> None:
        now = self._now()
        if self.companion.action == Action.BALANCE:
            return
        self._show_interaction(now, paint=False)
        self.companion = balance_hat(self.companion, now)
        self._show_current_frame()

    def _play_from_menu(self, action: Action) -> None:
        if action == Action.DANCE and self.companion.action == Action.DANCE:
            return
        now = self._now()
        self._show_interaction(now, paint=False)
        self.companion = play(self.companion, action, now)
        self._sync_dance(now)
        self._show_current_frame()

    def _sync_dance(self, now):
        session = getattr(self, "dance_session", None)
        if self.companion.action != Action.DANCE:
            if session is not None:
                session.cancel(now)
                self.dance_session = None
            return None
        if session is None:
            animator = self.animator
            if animator is not None:
                until = animator.finish_reaction_before("dance", now, getattr(self, "last_actor_pose", None))
                if until is not None:
                    start = max(self.companion.started_at, until)
                    self.companion = replace(self.companion, started_at=start)
                    if start > now:
                        return None
            count = getattr(self, "dance_count", 0)
            start = self.companion.started_at
            session = DanceSession(start, reduced_motion=self.preferences.behavior.reduced_motion,
                                   hat_interlude=count % 5 == 4)
            self.dance_count = count + 1
            self.dance_session = session
        frame = session.advance(now)
        if frame is None:
            self.dance_session = None
            self._record_bond("dance", now)
            self.companion = postpone_habits(begin(self.companion, Action.NONE, now), now)
            self.state = replace(record_interaction(self.state, now), mood=PetMood.IDLE)
        return frame

    def _stop_dance(self, now):
        session = getattr(self, "dance_session", None)
        if session is not None:
            if getattr(self, "animator", None) is not None:
                self.animator.finish_ground(now)
            session.cancel(now)
            self.dance_session = None
        if self.companion.action == Action.DANCE:
            self.companion = begin(self.companion, Action.NONE, now)
        self.dance_clap_press = False

    def _hat_from_menu(self) -> None:
        if self.companion.action == Action.HAT:
            return
        now = self._now()
        self._show_interaction(now, paint=False)
        if not self.companion.meal_in_progress:
            self.companion = self._wake_or_begin(Action.HAT, now)
        self._show_current_frame()

    def _wake_or_begin(self, action: Action, now: float):
        if self.companion.action == Action.SLEEP:
            return wake(self.companion, now, action)
        if self.companion.action == Action.WAKE:
            return replace(self.companion, wake_into=action)
        return begin(self.companion, action, now)

    def _rest_from_menu(self) -> None:
        if (self.companion.meal_in_progress or self.companion.action == Action.SLEEP or self.nest_phase == "going"
                or self.nest_phase == "resting" and self.companion.action == Action.WAKE):
            return
        self._cancel_fetch(restore=False)
        self.return_target = None
        self.chase_origin = None
        self.nap_after_return = False
        now = self._now()
        self._show_interaction(now, paint=False)
        self._resume_action_clock(now)
        if self.nest_enabled and self.nest_position is not None:
            self._begin_nest_rest(now, REST_SECONDS)
        else:
            self.state = start_rest(self.state, now=now, duration_seconds=REST_SECONDS)
            self.companion = sleep(self.companion, now, seconds=REST_SECONDS)
        self.happy_until = 0.0
        self.frame_index = 0
        self._sync_menu_variables()
        self._show_current_frame()

    def _toggle_chase(self) -> None:
        self._cancel_nest_trip()
        self._cancel_fetch(restore=False)
        self.return_target = None
        self.chase_origin = None
        self.nap_after_return = False
        self.state = set_chase_enabled(self.state, enabled=bool(self.chase_var.get()))
        self.frame_index = 0
        self._show_current_frame()
        self._persist_preferences()

    def _toggle_quiet(self) -> None:
        if self.state.paused:
            # Quiet is a preference, not a request to cancel the frozen pose.
            now = self._now()
            self.state = set_quiet_mode(self.state, enabled=bool(self.quiet_var.get()), now=now)
            self.life.tick(now)
            self._persist_preferences()
            return
        self._stop_dance(self._now())
        self._stop_brush(self._now())
        if self.quiet_var.get():
            self._dismiss_rest_offer(self._now())
        self._cancel_nest_trip()
        self._stop_toss()
        self._cancel_fetch(restore=True)
        self.return_target = None
        self.chase_origin = None
        self.nap_after_return = False
        now = self._now()
        self.state = set_quiet_mode(self.state, enabled=bool(self.quiet_var.get()), now=now)
        self.life.tick(now)
        if not self.companion.meal_in_progress and self.companion.action not in {Action.SLEEP, Action.REST_CLOSE}:
            self.companion = begin(self.companion, Action.NONE, now)
        self.companion = postpone_habits(self.companion, now)
        self.work_buddy = replace(self.work_buddy, next_action_at=now + self.frequency.work)
        self.happy_until = 0.0
        self.frame_index = 0
        self._show_current_frame()
        self._persist_preferences()

    def _toggle_paused(self) -> None:
        now = self._now()
        paused = bool(self.paused_var.get())
        if paused:
            if self._cancel_pointer_press():
                self.paused_var.set(True)
            if self._cancel_idle_performance(now):
                self._show_current_frame()
            if self.brush is not None:
                painting_brush = self.companion.action in {Action.BRUSH, Action.BRUSH_EXIT}
                self._stop_brush(now)
                if painting_brush:
                    self._discard_cancelled_pose(now)
            if getattr(self, "nest_window", None) is not None:
                self.nest_window.controls(False)
            self.paused_at = now
            game = getattr(self, "fetch_game", None)
            if (self.pending_fetch or self.basket_game is not None or self.rhythm_game is not None
                    or getattr(self, "precision_game", None) is not None
                    or FetchGame is not None and isinstance(game, FetchGame) and game.phase == FetchPhase.DRAGGING):
                self._cancel_fetch()
                if self.companion.action == Action.NONE:
                    self._discard_cancelled_pose(now)
        else:
            self._resume_action_clock(now)
            if self.chase_origin is not None and self.state.mood in {PetMood.CHASE, PetMood.POKE}:
                self.state = self._end_cursor_chase(self.state, now)
            self.companion = postpone_habits(self.companion, now)
        self.state = set_paused(self.state, paused=paused, now=now)
        if paused:
            self._suspend_animation(now)
        if self._hand_game():
            self._sync_orange_hint(now)
        self.life.tick(now)
        self.happy_until = now + HAPPY_SECONDS if not self.state.paused else 0.0
        if not paused:
            self.frame_index = 0
        self._show_current_frame()

    def _toggle_work(self, *, from_settings=False) -> None:
        changed = self.state.work_mode != bool(self.work_var.get())
        if from_settings and (self.state.paused or self.life.away):
            # Editing preferences is not the explicit "陪我工作" menu action.
            # Retain the frozen pose and start the interval on the paused clock.
            now = self._now()
            base = self.paused_at if self.paused_at is not None else now
            self.state = replace(self.state, work_mode=bool(self.work_var.get()))
            self.work_started_at = base if self.state.work_mode else None
            self.work_awarded = False
            self.work_buddy = replace(WorkBuddy.new(base, self.break_var.get()),
                                      next_action_at=base + self.frequency.work)
            self.life.sync_rest(now)
            self._persist_preferences()
            return
        self._stop_dance(self._now())
        self._stop_brush(self._now())
        if not self.work_var.get():
            self._dismiss_rest_offer(self._now())
        self._cancel_nest_trip()
        self._stop_toss()
        now = self._now()
        self.life.on_manual_interaction(now)
        self._resume_action_clock(now)
        self._cancel_fetch(restore=False)
        self.return_target = self.chase_origin = None
        self.nap_after_return = False
        self.state = replace(record_interaction(self.state, now), work_mode=bool(self.work_var.get()), mood=PetMood.IDLE)
        self.work_started_at = now if self.state.work_mode else None
        self.work_awarded = False
        if not self.companion.meal_in_progress and self.companion.action not in {Action.SLEEP, Action.REST_CLOSE}:
            self.companion = begin(self.companion, Action.NONE, now)
        self.work_buddy = WorkBuddy.new(now, self.break_var.get())
        self.work_buddy = replace(self.work_buddy, next_action_at=now + self.frequency.work)
        self.companion = postpone_habits(self.companion, now)
        self.life.sync_rest(now)
        if (changed and not self.state.quiet_mode and not self.state.paused and not self.hidden
                and not self.observation and self.rest_session.phase == RestPhase.IDLE
                and self.companion.action == Action.NONE):
            if self.animator is not None:
                self.animator.finish_ground(now)
            started = max(now, self.animator.exit_finishes_at) if self.animator is not None else now
            self.companion = begin(self.companion, Action.WORK_BEGIN if self.state.work_mode else Action.WORK_END, started)
        self._sync_menu_variables()
        self._show_current_frame()
        self._persist_preferences()

    def _change_break_interval(self) -> None:
        now = self._now()
        rest = getattr(self, "rest_session", None)
        suspended = rest.suspended_at if rest is not None and rest.work_break else None
        if suspended is None and self.state.paused:
            suspended = self.paused_at
        self.work_buddy = WorkBuddy.new(now if suspended is None else suspended, self.break_var.get())
        self.work_buddy = replace(self.work_buddy, next_action_at=now + self.frequency.work)
        if self.break_var.get() == 0:
            self._dismiss_rest_offer(now)
        self.life.sync_rest(now)
        self._persist_preferences()

    def _apply_rest_settings(self, interval, minutes):
        if type(interval) is not int or not 0 <= interval <= 180 or type(minutes) is not int or not 1 <= minutes <= 30:
            raise ValueError("Invalid rest settings")
        self.rest_minutes = minutes
        self.break_var.set(interval)
        self._change_break_interval()

    def _reset_break_due(self, now):
        self.life.recover_clock(now)
        rest = self.rest_session
        base = rest.suspended_at if rest.suspended_at is not None else self.life.model.interval_time(now)
        interval = self.work_buddy.break_minutes
        self.work_buddy = replace(self.work_buddy, next_break_at=base + interval * 60 if interval else None,
                                 next_action_at=now + self.frequency.work)
        self.life.model.align_rest_deadline(self.work_buddy.next_break_at)

    def _dismiss_rest_offer(self, now, interrupted=False):
        rest = getattr(self, "rest_session", None)
        if rest is None:
            return
        if rest.phase == RestPhase.OFFER:
            rest.cancel()
        if getattr(self, "rest_window", None) is not None:
            self.rest_window.hide()
        if self.companion.action == Action.REST_OFFER:
            # Before the cup is fully raised, leave from the presented pose.
            if interrupted or now - self.companion.started_at < rest.prepare_seconds:
                if self.animator is not None:
                    self.animator.finish_ground(now)
                self.companion = begin(self.companion, Action.NONE, now)
            else:
                self.companion = begin(self.companion, Action.REST_CLOSE, now)

    def _start_rest_now(self, *, work_break=True):
        now = self._now()
        if (self.companion.meal_in_progress
                or self.rest_session.phase in {RestPhase.RESTING, RestPhase.FINISH}):
            return
        if self.rest_session.prompt_visible(now):
            self._on_rest_choice("start")
            return
        if self.rest_session.phase == RestPhase.OFFER:
            self._dismiss_rest_offer(now, interrupted=True)
        if work_break and self.rest_pause_var.get():
            self.rest_pause_var.set(False)
            self._toggle_rest_pause()
        elif self.rest_session.suspended_at is not None:
            # A movement reminder can start its own timer while the work
            # reminder remains individually paused.
            self.rest_session.resume(now)
        self._show_interaction(now, keep_rest=True, paint=False)
        self.rest_session.start(now, self.rest_minutes, work_break=work_break)
        self.companion = self._wake_or_begin(Action.REST_STRETCH, now)
        if work_break:
            self._reset_break_due(now)
        self._sync_rest_window(now)
        self._show_current_frame()

    def _on_rest_choice(self, choice):
        now = self._now()
        if choice == "start" and self.companion.meal_in_progress:
            return
        if choice in {"pause", "resume", "end"} and self.rest_session.phase != RestPhase.RESTING:
            return
        if choice in {"pause", "resume"}:
            base = self.paused_at if self.paused_at is not None else now
            if choice == "pause" and self.rest_session.remaining(base) <= 0:
                return
            if not self.rest_session.work_break:
                if choice == "pause":
                    self.rest_session.suspend(base)
                else:
                    self.rest_session.resume(base)
                self._sync_rest_window(now)
                return
            self.rest_pause_var.set(choice == "pause")
            self._toggle_rest_pause()
            return
        if choice == "end":
            self.rest_session.cancel()
            if self.rest_session.work_break:
                self.rest_pause_var.set(False)
            self.life.sync_rest(now)
            self._finish_rest_activity(now)
            self._sync_rest_window(now)
            return
        response = self.rest_session.choose(choice, now, self.rest_minutes)
        if response == "start":
            self._show_interaction(now, keep_rest=True)
            self.companion = begin(self.companion, Action.REST_START, now)
            self._reset_break_due(now)
        elif response in {"later", "skip"}:
            snooze = self.rest_session.snooze_until
            self._dismiss_rest_offer(now)
            self._reset_break_due(now)
            if response == "later":
                self.work_buddy = replace(self.work_buddy, next_break_at=snooze)
                self.life.model.align_rest_deadline(snooze)
        self._sync_rest_window(now)

    def _finish_rest_activity(self, now, *, elapsed=False):
        if self.rest_session.work_break:
            self._reset_break_due(now)
        self.state = replace(self.state, last_interaction_at=now)
        if self.nest_phase == "going" and self.nest_sleep_seconds is None:
            # Only an unfinished rest trip owns this nap. Once seated, waking
            # uses the normal bedding and return choreography instead.
            self.nap_after_return = False
            origin = self.nest_return_position
            current = Point(self.root.winfo_x(), self.root.winfo_y())
            if origin is None or is_near(current, origin, radius=2):
                self.return_target = None
                self._cancel_nest_trip()
            else:
                self.nest_phase = "returning"
                self.return_target = self.region.clamp(origin, self.root.winfo_width(), self.root.winfo_height(),
                                                       self.display_id)
        if self.companion.action == Action.SLEEP:
            self.companion = wake(self.companion, now)
        elif (self.companion.action == Action.WAKE
              and self.companion.wake_into in {Action.REST_START, Action.REST_STRETCH}):
            self.companion = replace(self.companion, wake_into=Action.NONE)
        elif self.companion.action in {Action.REST_START, Action.REST_STRETCH}:
            if self.animator is not None:
                self.animator.finish_ground(now)
            self.companion = begin(self.companion, Action.NONE, now)
        elif elapsed and self.companion.action == Action.NONE and self.nest_phase != "returning":
            self.companion = begin(self.companion, Action.WAVE, now)
        self.companion = postpone_habits(self.companion, now)

    def _toggle_rest_pause(self):
        now = self._now()
        if self.rest_session.phase == RestPhase.RESTING and not self.rest_session.work_break:
            self.life.sync_rest(now)
            return
        # The global resume path shifts the whole rest session. Mark an
        # overlapping local pause on the session's frozen clock as well.
        base = self.paused_at if self.paused_at is not None else now
        if self.rest_pause_var.get():
            if self.rest_session.phase == RestPhase.OFFER:
                self._dismiss_rest_offer(now)
            self.rest_session.suspend(base)
        else:
            delta = self.rest_session.resume(base)
            if self.work_buddy.next_break_at is not None:
                self.work_buddy = replace(self.work_buddy, next_break_at=self.work_buddy.next_break_at + delta)
        self.life.sync_rest(now)
        self._sync_rest_window(now)

    def _sync_rest_window(self, now):
        rest = getattr(self, "rest_session", None)
        if rest is None:
            return
        mode = ("offer" if rest.prompt_visible(now) else
                "rest" if rest.phase == RestPhase.RESTING else None)
        if (self.hidden or self.state.paused or self.drag_offset is not None or self._settings_visible()
                or self.game_busy or self.pending_fetch):
            mode = None
        if mode is None:
            if self.rest_window is not None:
                self.rest_window.hide()
            return
        if now < self.rest_ui_retry_at:
            return
        try:
            if self.rest_window is None:
                from lulu_pet.rest_window import RestWindow
                self.rest_window = RestWindow(self.root, self._on_rest_choice)
            seconds = max(0, int(rest.remaining(now) + 0.999))
            suspended = rest.suspended_at is not None
            title = "一起歇一会儿？" if mode == "offer" else "休息已暂停" if suspended else "一起休息"
            duration = rest.rest_until-rest.started_at if rest.rest_until is not None else 0
            self.rest_window.show(mode, title, self.region.display(self.display_id).work, suspended,
                                  seconds=seconds, fraction=seconds/duration if duration > 0 else 1.0)
        except (OSError, tk.TclError) as error:
            self.rest_ui_retry_at = now + 2
            if self.rest_window is not None:
                self.rest_window.close()
                self.rest_window = None
            LOGGER.warning("Will retry the rest controls: %s", error)

    def _tick_rest(self, now):
        rest = getattr(self, "rest_session", None)
        if rest is None:
            return
        if self.state.quiet_mode and rest.phase == RestPhase.OFFER:
            self._dismiss_rest_offer(now)
        can_finish = (not self.game_busy and not self.pending_fetch and self.drag_offset is None and not self._settings_visible()
                      and not self.menu.winfo_ismapped() and self.companion.action in {Action.NONE, Action.SLEEP})
        event = rest.advance(now, can_finish=can_finish)
        if event == "offer_expired":
            self._dismiss_rest_offer(now)
        elif event == "rest_finished":
            self._finish_rest_activity(now, elapsed=True)
        elif rest.should_settle(now) and self.companion.action in {Action.NONE, Action.REST_START, Action.REST_STRETCH}:
            rest.settled = True
            if self.nest_enabled and self.nest_position is not None:
                self._begin_nest_rest(now, None)
            else:
                self.companion = sleep(self.companion, now)
        self._sync_rest_window(now)

    def _suspend_animation(self, now: float) -> None:
        # Keep the independent state timer for tray commands, reminders and
        # display changes. The frame job may already be waiting for idle paint.
        self.interaction_timer.set_active(False)
        for job in (self.frame_job, self.motion_job):
            if job is not None:
                self.root.after_cancel(job)
        self.frame_job = self.motion_job = None
        if self.ambient_motion.tracking or self.ambient_motion.far_since is not None:
            self.ambient_motion.look(now, 0, 0, "quiet", allowed=False, crown=False)
        self.crown_hover_at = None

    def _resume_action_clock(self, now: float) -> None:
        if self.paused_at is not None:
            delta = now - self.paused_at
            self._shift_action_clock(delta)
            self.motion_feel.shift_clock(delta)
            self.paused_at = None
            # A menu command, a direct touch and restoring the hidden window
            # all resume here. Never integrate a paused interval as movement.
            if self.frame_job is None:
                self.presentation_deadline = time.perf_counter()
                self.frame_job = self.root.after(FRAME_DELAY_MS, self._advance_frame)
            if self.motion_job is None:
                self.last_motion_at = now
                self.motion_job = self.root.after(MOTION_DELAY_MS, self._advance_motion)

    def _shift_action_clock(self, delta: float, presentation: bool = True) -> None:
        self.companion = replace(self.companion, started_at=self.companion.started_at + delta,
                                 feed_available_at=self.companion.feed_available_at + delta
                                 if self.companion.action == Action.FEED else self.companion.feed_available_at,
                                 sleep_until=None if self.companion.sleep_until is None
                                 else self.companion.sleep_until + delta,
                                 next_habit_at=self.companion.next_habit_at + delta,
                                 next_story_at=self.companion.next_story_at + delta)
        if getattr(self, "fetch_game", None) is not None:
            self.fetch_game.shift_clock(delta)
        if getattr(self, "dance_session", None) is not None:
            self.dance_session.shift_clock(delta)
        if getattr(self, "rest_session", None) is not None:
            self.rest_session.shift_clock(delta)
        if getattr(self, "work_started_at", None) is not None:
            self.work_started_at += delta
        if getattr(self,"pet_toss",None) is not None:
            self.pet_toss.shift_clock(delta)
        if presentation and getattr(self, "animator", None) is not None:
            self.animator.shift_clock(delta)
        if presentation and getattr(self, "nest_window", None) is not None:
            self.nest_window.shift_clock(delta)
        if presentation and hasattr(self, "touch_feel"):
            self.touch_feel.shift_clock(delta)
        if presentation and hasattr(self, "live_touch"):
            self.live_touch.shift_clock(delta)
        if hasattr(self, "base_frame_at"):
            self.base_frame_at += delta
        if hasattr(self, "work_buddy"):
            self.work_buddy = self.work_buddy.shift_clock(delta)
        if hasattr(self,"director"):
            self.director.shift_clock(delta)

    def _on_context_menu(self, event: tk.Event) -> None:
        x, y = event.x_root - self.label.winfo_rootx(), event.y_root - self.label.winfo_rooty()
        if self._gift_at(x, y):
            self._cancel_fetch()
            return
        if not self._opaque_at(x, y):
            return
        self._cancel_pointer_press()
        # Finishing a drag flushes pending Tk geometry and can deliver a
        # tray command before this click is allowed to continue.
        if self.closed or self.hidden:
            return
        if not self.root.tk.call("focus"):
            focus_on_click(self.label)
        self._post_context_menu(event.x_root, event.y_root)

    def _menu_shortcut(self, _event):
        if not self.closed and not self.hidden and not self.observation and self.drag_offset is None:
            self._post_context_menu(self.label.winfo_rootx() + self.label.winfo_width() // 2,
                                    self.label.winfo_rooty() + self.label.winfo_height() // 2)
        return "break"

    def _post_context_menu(self, x, y):
        self._stop_toss()
        if self._cancel_idle_performance(self._now()):
            self._show_current_frame()
        try:
            self.menu.tk_popup(x, y)
        finally:
            if not self.closed and not self.menu.panels:
                self.menu.grab_release()

    def _begin_grip(self, event, now, zone):
        self.press_zone = zone
        if self.pointer_trail is not None:
            self.pointer_trail = PointerTrail()
            self.pointer_trail.add(now, Point(event.x_root, event.y_root))
        self.pressed_at = now
        self.pointer_press = PointerPress.start(self.label, event)
        self.drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())
        self.drag_start = Point(event.x_root, event.y_root)
        self.drag_active = False
        self.drag_started_at = None

    def _on_press(self, event: tk.Event, *, paint_body: bool = True) -> str | None:
        if self.drag_offset is not None:
            if self.pointer_press.predates_press(event):
                return "break"
            self._cancel_pointer_press()
            if self.closed or self.hidden:
                return "break"
        if self._rhythm_press(event):
            return
        now = self._now()
        local_x = event.x_root - self.label.winfo_rootx()
        local_y = event.y_root - self.label.winfo_rooty()
        if self._gift_at(local_x, local_y):
            self.body_tap_at = None
            if self.state.paused:
                self.paused_var.set(False)
                self._toggle_paused()
            self.fetch_game.tap(now)
            self.last_render_request = None
            self._show_current_frame()
            return "break"
        if not self._opaque_at(local_x, local_y):
            return
        basket = getattr(self, "basket_game", None)
        if getattr(self, "precision_game", None) is not None or basket is not None or self._hand_game():
            # A borderless pet has no taskbar button to restore focus. A
            # plain click resumes keyboard play. Only a real drag takes over.
            if not self.game_keys.focused():
                focus_on_click(self.label)
            self._begin_grip(event, now, None)
            self._sync_minigames(now)
            return "break"
        animator = getattr(self, "animator", None)
        pose_token = getattr(animator, "dense_token", None)
        gait = getattr(animator, "gait", None)
        if pose_token and pose_token[0] in {"act-hat", "act-balance", "act-cap_guard"}:
            pose_token = animator.clips.hit_targets(pose_token) or pose_token
        elif gait is not None:
            pose_token = gait.hit_targets or pose_token
        zone = hit_zone(local_x, local_y, self.root.winfo_width(), self.root.winfo_height(), pose_token)
        prior_action = self.companion.action
        paw_habits = {Action.IDLE_STRETCH, Action.IDLE_CHEEK}
        idle_paw_press = prior_action in paw_habits or getattr(animator, "last_action", None) in paw_habits
        ear = 0
        if prior_action in {Action.NONE, Action.PET, Action.RELEASE, Action.CUDDLE, Action.WORK_CUDDLE,
                            Action.PROTECT, Action.BRUSH_EXIT}:
            ear = ear_side(local_x, local_y, self.root.winfo_width(), self.root.winfo_height(), pose_token)
        if ear:
            zone = HitZone.HEAD
        brush = getattr(self, "brush", None)
        body_point = (local_x / self.render_scale, local_y / self.render_scale)
        brush_press = (brush is not None and zone == HitZone.BODY and brush.on_back(*body_point)
                       and prior_action not in {Action.SLEEP, Action.WAKE, Action.FEED})
        nose = zone == HitZone.HEAD and is_nose(local_x, local_y, self.root.winfo_width(), self.root.winfo_height(), pose_token)
        hat = zone == HitZone.HEAD and is_hat(local_x, local_y, self.root.winfo_width(), self.root.winfo_height(), pose_token)
        work_touch = (zone == HitZone.HEAD and not (nose or hat or ear) and self.state.work_mode
                      and not (self.state.quiet_mode or self.observation or self.preferences.behavior.reduced_motion)
                      and self.animator is not None)
        touch_changes = (prior_action in {Action.CUDDLE, Action.WORK_CUDDLE, Action.RELEASE} or
                         prior_action == Action.PET and nose or prior_action == Action.BOOP and not nose)
        continuing_touch = (work_touch and self.live_touch.outro is not None
                            and prior_action in {Action.RELEASE, Action.WORK_CUDDLE})
        if zone == HitZone.HEAD and not ear and touch_changes and self.animator is not None and not continuing_touch:
            self.animator.finish_ground(now)
        if self.companion.action == Action.INVITE_PLAY:
            bx,by=local_x/self.render_scale,local_y/self.render_scale
            box = animator.invite_orange_box() if animator is not None else None
            left, top, side = (72, 102, 48) if box is None else box
            on_ball = (side >= 4 and left <= bx < left + side and top <= by < top + side
                       and not self.frames["props"][0].transparency_get(
                           int((bx - left) * 48 / side), int((by - top) * 48 / side)))
            if on_ball or zone in {HitZone.BODY, HitZone.POUCH}:
                self._start_fetch()
                return
        duration = (0.0 if idle_paw_press or hat or ear or brush_press or zone == HitZone.POUCH
                    or prior_action in CUP_STORY_ACTIONS else HAPPY_SECONDS)
        clap = self.companion.action == Action.DANCE and zone == HitZone.BODY
        invited = self.companion.action == Action.INVITE_DANCE and zone == HitZone.BODY
        cup_reply = self.companion.action == Action.CUP_WAIT
        self._show_interaction(now, duration=duration, keep_dance=clap, keep_story=cup_reply,
                               paint=False,
                               keep_brush=brush_press or bool(ear), keep_bedding=True)
        if idle_paw_press or prior_action in CUP_STORY_ACTIONS:
            self.state = replace(self.state, mood=PetMood.IDLE)
        self.idle_paw_press = idle_paw_press
        self.cup_reply_press = cup_reply
        self.dance_clap_press = clap
        self.dance_invite_press = invited
        self.body_tap_press = False
        self.ear_press = ear
        self.ear_tap = None
        self._begin_grip(event, now, zone)
        if brush_press:
            brush.press(*body_point)
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.head_pointer = None
            self.companion = begin(self.companion, Action.BRUSH, now)
            self._show_current_frame()
            return
        if cup_reply:
            self._show_current_frame()
            return
        if ear:
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.head_pointer = None
            self._show_current_frame()
            return
        if zone == HitZone.HEAD:
            if nose:
                self.companion = boop(self.companion, now)
                self.head_pointer = None
                self.touch_feel.end(now, wait=False)
            elif hat:
                self.companion = guard_hat(self.companion, now)
                self.state = replace(self.state, mood=PetMood.IDLE)
                self.head_pointer = None
                self.touch_feel.end(now, wait=False)
            else:
                self.companion = touch_head(self.companion, now)
                self.head_pointer = Point(event.x_root, event.y_root)
                if self.companion.action == Action.PROTECT:
                    self.state = replace(self.state, mood=PetMood.IDLE)
                    self.happy_until = now
            if self.companion.action == Action.PET:
                self.touch_feel.begin(now, local_x / self.render_scale, local_y / self.render_scale)
                if work_touch and not self.animator.exit_segments:
                    self.live_touch.begin(now, local_x / self.render_scale, local_y / self.render_scale)
            if (self.companion.action in {Action.PET, Action.BOOP} and self.companion.action != prior_action
                    and self.animator is not None and self.animator.exit_segments):
                self.companion = replace(self.companion, started_at=max(now, self.animator.exit_finishes_at))
            self._show_current_frame()
            return
        if zone == HitZone.POUCH:
            # The press may still become a drag. Let the release select the
            # meal before displaying a new reaction.
            self.state = replace(self.state, mood=PetMood.IDLE)
            self._show_current_frame()
            return
        if self.companion.action == Action.SLEEP:
            self.companion = wake(self.companion, now)
        elif (zone == HitZone.BODY and (prior_action in {Action.NONE, Action.BODY_TAP, Action.CUP_ENTER, Action.CUP_STEADY}
                                         or prior_action in IDLE_PERFORMANCES)
              and not (clap or invited or self.observation or self.state.quiet_mode
                       or self.preferences.behavior.reduced_motion)
              and not (self.motion_feel.drop_at is not None and 0 <= now - self.motion_feel.drop_at < .6)):
            self.body_tap_press = True
            self.state = replace(self.state, mood=PetMood.IDLE)
            self.happy_until = now
        if paint_body or zone != HitZone.BODY:
            self._show_current_frame()

    def _on_double_click(self, event: tk.Event) -> str | None:
        if self._rhythm_press(event):
            return
        x, y = event.x_root - self.label.winfo_rootx(), event.y_root - self.label.winfo_rooty()
        if not (self._opaque_at(x, y) or self._gift_at(x, y)):
            return
        if self._on_press(event, paint_body=False) == "break":
            return "break"
        # Tk chooses the most specific binding on this bindtag. Register the
        # physical press once above, then add the body-only double reaction.
        if self.press_zone != HitZone.BODY:
            return
        brush = getattr(self, "brush", None)
        if brush is not None and brush.contact is not None:
            return
        if self.dance_clap_press or self.dance_invite_press or self.cup_reply_press:
            return
        now = self._now()
        self._show_interaction(now, duration=1.8, paint=False)
        self.body_tap_press = False
        self.motion_feel.cancel_body_release()
        self.state = replace(self.state, mood=PetMood.IDLE)
        self.companion = play(self.companion, Action.TICKLE, now)
        self._show_current_frame()

    def _on_drag(self, event: tk.Event) -> None:
        if self.drag_offset is None or self.drag_start is None or self.pointer_press.predates_press(event):
            return
        if self.pointer_press.lost(self._now()):
            self._cancel_pointer_press()
            return
        self._move_pointer(event)

    def _move_pointer(self, event: tk.Event) -> None:
        pointer = Point(event.x_root, event.y_root)
        started_drag = False
        if self.pointer_trail is not None:
            self.pointer_trail.add(self._now(),pointer)
        brush = getattr(self, "brush", None)
        if brush is not None and brush.contact is not None:
            now = self._now()
            if (self.companion.action == Action.BRUSH and brush.move(
                    (pointer.x - self.label.winfo_rootx()) / self.render_scale,
                    (pointer.y - self.label.winfo_rooty()) / self.render_scale)):
                # Keep every input sample for stroke reversal and grip handling.
                # The scheduled frame paints the latest state once, even when
                # the mouse produces many movement events per display frame.
                return
            self._stop_brush(now, handoff=True)
        if not self.drag_active:
            threshold = {HitZone.HEAD: HEAD_DRAG_THRESHOLD, HitZone.POUCH: POUCH_DRAG_THRESHOLD}.get(
                self.press_zone, DRAG_THRESHOLD)
            if is_near(pointer, self.drag_start, radius=threshold*self.render_scale):
                if self.head_pointer is not None and not is_near(pointer, self.head_pointer, radius=2*self.render_scale):
                    now = self._now()
                    rapid = self.touch_feel.move(now,
                        (event.x_root - self.label.winfo_rootx()) / self.render_scale,
                        (event.y_root - self.label.winfo_rooty()) / self.render_scale)
                    self.live_touch.move((event.x_root - self.label.winfo_rootx()) / self.render_scale,
                                         (event.y_root - self.label.winfo_rooty()) / self.render_scale)
                    self.companion = stroke_head(self.companion, now)
                    if rapid and self.companion.action == Action.PET:
                        self.companion = begin(self.companion, Action.PROTECT, now)
                        self.state = replace(self.state, mood=PetMood.IDLE)
                        self.happy_until = now
                        self.touch_feel.end(now, wait=False)
                    self.head_pointer = pointer
                    self._show_current_frame()
                return
            if self.press_zone is None and self.game_busy:
                self._show_interaction(self._now(), duration=0, paint=False)
            self._stop_dance(self._now())
            self._cancel_story(self._now())
            nest = getattr(self, "nest_window", None)
            bedding_until = (nest.lower(self._now(), instant=self.preferences.behavior.reduced_motion)
                             if nest is not None and nest.covered_at is not None else None)
            if (self.animator is not None and self.animator.dense_token is not None
                    and self.animator.dense_token[0] in {"nest-settle", "nest-doze"}):
                self.animator.exit_segments = []
                self.animator.exit_endpoint_at = None
                self.animator.exit_finishes_at = self._now()
            if (self.state.work_mode and not self.state.quiet_mode and self.animator is not None
                    and self.animator.exit_segments and self.animator.exit_segments[0][0].startswith("touch-")):
                self.animator.exit_segments = []
                self.animator.exit_finishes_at = self._now()
            self.drag_active = True
            self.body_tap_press = False
            started_drag = True
            self.drag_started_at = self._now()
            if getattr(self, "ear_press", 0):
                self._stop_brush(self.drag_started_at, handoff=True)
            cup_lift = False
            if self.animator is not None:
                self.animator.begin_regrip()
                cup_lift = self.animator.begin_cup_lift(self.drag_started_at)
                self.animator.nest_lift_with_bedding = bedding_until is not None
                if bedding_until is not None:
                    self.animator.lift_pose_ready_at = bedding_until
            self.motion_feel.drop_at = None
            self.touch_feel.end(self.drag_started_at, wait=False)
            if cup_lift:
                self.live_touch.clear()
            else:
                self.live_touch.end(self.drag_started_at, LiveTouch.LIFT_BLEND, lifted=True)
            grip = ((self.drag_start.x - self.label.winfo_rootx()) / self.render_scale,
                    (self.drag_start.y - self.label.winfo_rooty()) / self.render_scale)
            self.motion_feel.begin_hand(self.pressed_at, self.root.winfo_x() / self.render_scale,
                                        self.root.winfo_y() / self.render_scale, grip)
            self.head_pointer = None
            # Only a meal is carried through a lift. A completed drag takes
            # ownership of the landing, including after a double-click reaction.
            if not self.companion.meal_in_progress:
                self.companion = begin(self.companion, Action.NONE, self.drag_started_at)
            self.companion = replace(self.companion, touching_head=False,
                                     head_clicks=tuple(t for t in self.companion.head_clicks if t != self.pressed_at))
            # A real Win32 press already owns capture. Do not release and
            # reacquire it mid-drag, especially when Esc cancels before up.
            if self.pointer_press.capture is None and self.label.winfo_viewable():
                self.label.grab_set()
            self.label.configure(cursor="fleur")
        x = event.x_root - self.drag_offset[0]
        y = event.y_root - self.drag_offset[1]
        point=Point(x,y)
        if self.confine_screen:
            point=self.region.clamp(point,self.root.winfo_width(),self.root.winfo_height(),self.display_id)
        self.motion_feel.move_hand(self._now(), point.x / self.render_scale, point.y / self.render_scale)
        self._place(point)
        self.motion = Motion(float(point.x),float(point.y))
        if started_drag:
            # Commit the window move before preparing the lifted sprite. This
            # synchronous paint replaces the pending animation frame.
            self.root.after_cancel(self.frame_job)
            self.presentation_deadline = time.perf_counter()
            self._schedule_frame()
            self.root.update_idletasks()
            self._show_current_frame()

    def _cancel_pointer_press(self) -> bool:
        """Release the current grip without converting an interruption to a click or a throw."""
        if self.drag_offset is None:
            return False
        self._on_release(None, cancelled=True)
        return True

    def capture_diagnostics(self):
        return {**capture_flags(self.label), "outcome": self.pointer_press.outcome}

    def game_diagnostics(self):
        """Record game progress only in the nonpersistent input test host."""
        if self.precision_game is not None:
            game = self.precision_game
            return {"game_mode": "precision", "game_phase": game.phase.value,
                    "rounds": game.shots, "score": game.score, "power": round(game.power*100)}
        if self.rhythm_game is not None:
            game = self.rhythm_game
            return {"game_mode": "rhythm", "game_phase": game.phase.value,
                    "rounds": game.level, "hits": game.hits, "beats": game.beats}
        game = self.fetch_game
        if self.basket_game is not None:
            return {"game_mode": "basket", "game_phase": game.phase.value if game else "results",
                    "rounds": self.basket_game.shots, "score": self.basket_game.score,
                    "aiming": bool(game and game.basket_aim), "aligned": bool(game and game.over_basket)}
        return {"game_mode": game.mode if game else None,
                "game_phase": game.phase.value if game else None,
                "rounds": game.round_index if game else 0}

    def _on_release(self, event: tk.Event | None, *, cancelled: bool = False) -> None:
        if self.drag_offset is None or self.pointer_press.predates_press(event):
            return
        now = self._now()
        cancelled = cancelled or self.pointer_press.lost(now, releasing=True)
        self.pointer_press.outcome = "cancelled" if cancelled else "released"
        zone = None if cancelled else self.press_zone
        idle_paw_press = getattr(self, "idle_paw_press", False)
        self.idle_paw_press = False
        if cancelled:
            self.ear_press = 0
            self.body_tap_at = None
            self.body_tap_press = False
            self.cup_reply_press = self.dance_clap_press = self.dance_invite_press = False
            self.motion_feel.cancel_body_release()
        else:
            self._move_pointer(event)
        if getattr(self, "ear_press", 0) and self.drag_offset is not None and not self.drag_active:
            self.ear_tap = (now, self.ear_press)
        self.ear_press = 0
        body_tap = self.drag_offset is not None and getattr(self, "body_tap_press", False)
        self.body_tap_press = False
        brush = getattr(self, "brush", None)
        if brush is not None and brush.contact is not None:
            brushed = brush.release()
            self.drag_start = self.drag_offset = self.press_zone = None
            quiet = self.state.quiet_mode
            # A re-grip can end before the preceding action has finished.
            # There is no newly displayed brush pose to release in that case.
            pending = self.animator is not None and self.animator.gesture_exit is not None
            closing = Action.BRUSH_EXIT if brushed and not quiet and not pending else Action.NONE
            self.companion = begin(self.companion, closing, now)
            if self.companion.action == Action.BRUSH_EXIT and self.animator is not None:
                duration=self.animator.brush_release_duration(self.animator.dense_token)
                self.companion=replace(self.companion,brush_exit_duration=duration)
            self._show_current_frame()
            return
        was_dragging = self.drag_active
        lift_started_at = self.drag_started_at
        clap = getattr(self, "dance_clap_press", False) and not was_dragging
        invited = getattr(self, "dance_invite_press", False) and not was_dragging
        cup_reply = getattr(self, "cup_reply_press", False) and not was_dragging and self.companion.action == Action.CUP_WAIT
        self.cup_reply_press = False
        self.dance_invite_press = False
        if was_dragging and self.drag_started_at is not None:
            self._shift_action_clock(now - self.drag_started_at, presentation=False)
        if self.label.grab_current() is self.label:
            self.label.grab_release()
        if self.head_pointer is not None:
            work_touch = self.state.work_mode and not self.state.quiet_mode and self.companion.action == Action.PET
            self.touch_feel.end(now, wait=not work_touch)
            comfortable = not cancelled and self.companion.action == Action.PET and self.companion.strokes >= 2
            # Preserve a tap completed while the outgoing pose still owns the body.
            delayed_tap = (self.companion.action == Action.PET and self.companion.started_at > now
                           and self.animator is not None and (self.animator.exit_segments
                               or self.animator.exit_endpoint_at is not None or self.animator.gesture_exit))
            tap_start = self.companion.started_at
            self.companion = release_head(self.companion, now, work_mode=work_touch,
                                          cancelled_press_at=self.pressed_at if cancelled else None)
            short_idle_tap = (idle_paw_press and now - tap_start < .05
                              and not (self.state.quiet_mode or self.preferences.behavior.reduced_motion))
            if (delayed_tap or short_idle_tap) and self.companion.action == Action.RELEASE and self.animator is not None:
                self.animator.queued_tap_release = True
                self.companion = replace(self.companion, started_at=max(now, tap_start),
                                         release_duration=.40 if short_idle_tap else DURATIONS[Action.RELEASE])
            if self.live_touch.contact is not None and self.companion.action in {Action.RELEASE, Action.WORK_CUDDLE}:
                self.live_touch.end(now, DURATIONS[self.companion.action],
                                    nuzzle=self.companion.action == Action.WORK_CUDDLE,
                                    gemini=(self.companion.action == Action.WORK_CUDDLE and self.gemini_var.get()
                                            and self.animator.nuzzle_clips.frame("gemini-nuzzle", 0) is not None))
            if comfortable:
                self._record_bond("pet", now)
            self.head_pointer = None
            if work_touch:
                self.work_buddy = self.work_buddy.postpone(now)
                # The next presentation tick continues the displayed pose with pressure released.
            else:
                self._show_current_frame()
        self.drag_offset = None
        self.drag_start = None
        self.drag_active = False
        self.drag_started_at = None
        self.press_zone = None
        self.label.configure(cursor="crosshair" if getattr(self, "brush", None) is not None else "hand2")
        if was_dragging:
            self.live_touch.short_landing = (self.live_touch.lift_started_at is not None
                                              and now - self.live_touch.lift_started_at < LiveTouch.LIFT_BLEND)
            self.root.update_idletasks()
            if self.closed:
                return
            point=Point(self.root.winfo_x(),self.root.winfo_y())
            size = (self.root.winfo_width(), self.root.winfo_height())
            display = self.region.for_window(point, *size)
            release_scale = display.render_scale(self.size_percent)
            velocity = None
            if (not self.state.paused and not cancelled and self.allow_throw and PetToss
                    and not self.companion.meal_in_progress and self.pointer_trail is not None):
                velocity = self.pointer_trail.release(now, release_scale)
            setdown = (velocity is None and self.companion.action == Action.NONE and not self.live_touch.short_landing
                       and self.animator is not None
                       and self.animator.begin_setdown())
            if velocity is None:
                self.motion_feel.drop(now, (self.motion.x, self.motion.y) if setdown else None)
                if self.animator is not None and (self.animator.gesture_exit is not None
                        or self.animator.exit_segments or self.animator.exit_endpoint_at is not None):
                    # The release happened while the previous arm pose still
                    # owned the sprite. Do not land a lift that never appeared.
                    self.motion_feel.drop_at=None
            # A toss keeps the displayed lift phase, including a regrip already in progress.
            if not self.state.paused:
                self._show_interaction(now, duration=0, paint=velocity is None and not setdown)
            changed_screen = display.id != self.display_id
            self.display_id=display.id
            self.home_position=self.region.clamp(point,*size,display.id)
            self._place(self.home_position)
            self.motion=Motion(float(self.home_position.x),float(self.home_position.y))
            if abs(self.render_scale-release_scale)>0.001:
                self._apply_desktop_options(self.size_percent,display.id,self.confine_screen,self.allow_throw)
            if changed_screen and self._settings_visible():
                self._sync_settings_displays(fit=False)
            self._persist_preferences()
            if velocity is not None:
                area=self.region.display(self.display_id).work
                self.pet_toss=PetToss(self.home_position,velocity,area,
                                     (self.root.winfo_width(),self.root.winfo_height()),now,self.render_scale,
                                     lift_started_at=lift_started_at)
                self.companion=begin(self.companion,Action.NONE,now)
        elif cup_reply:
            self.story_manual = False
            self.companion = begin(self.companion, Action.WATER_THANKS, now, (Action.REST_CLOSE,))
            self._speech_event("cup_reply", now)
            self._show_current_frame()
        elif zone == HitZone.POUCH:
            self._feed_from_menu(feedback_seconds=1.4)
        elif invited:
            self._play_from_menu(Action.DANCE)
        elif clap and self.dance_session is not None:
            self.dance_session.clap(now)
        elif (body_tap and self.companion.action in {Action.NONE, Action.BODY_TAP}
              and not (self.state.quiet_mode or self.observation or self.preferences.behavior.reduced_motion)):
            self.body_tap_at = self.pressed_at + BODY_DOUBLE_SECONDS
            self.motion_feel.release_body_press(now)
            self._commit_body_tap(now)
            self._show_current_frame()
        self.dance_clap_press = False

    def _commit_body_tap(self, now: float) -> bool:
        deadline = getattr(self, "body_tap_at", None)
        if deadline is None or now < deadline:
            return False
        self.body_tap_at = None
        if (self.drag_offset is not None or self.companion.action not in {Action.NONE, Action.BODY_TAP}
                or self.state.quiet_mode or self.observation or self.preferences.behavior.reduced_motion):
            return False
        self.companion = begin(self.companion, Action.BODY_TAP, now)
        return True

    def _on_escape(self, event: tk.Event):
        if self.observation:
            return "break"
        if not self._cancel_pointer_press():
            self._on_close(event)
        return "break"

    def _on_close(self, event: tk.Event) -> None:
        if getattr(self, "brush", None) is not None:
            self._stop_brush(self._now())
            self._show_current_frame()
        elif self.game_busy or self.pending_fetch:
            self._cancel_fetch()
        elif (self.companion.action == Action.WAKE
              and self.companion.wake_into in CUP_STORY_ACTIONS | {Action.GIFT_INVITE}):
            self._cancel_story(self._now())
            self._show_current_frame()
        elif self.companion.action in CUP_STORY_ACTIONS:
            self._show_interaction(self._now(), duration=0, paint=False)
            self.state = replace(self.state, mood=PetMood.IDLE)
            self._show_current_frame()
        elif self.companion.action == Action.GIFT_INVITE:
            self._show_interaction(self._now())
        else:
            self.close()

    def _stop_toss(self, *, finished: bool = False) -> None:
        toss=self.pet_toss
        if toss is None:return
        toss.cancel()
        self.pet_toss=None
        point = toss.position if finished else Point(self.root.winfo_x(), self.root.winfo_y())
        self.motion=Motion(float(point.x),float(point.y))
        self.home_position=point
        setdown = (finished and point.y + toss.height >= toss.area.bottom - 2
                   and self.animator is not None
                   and self.animator.begin_setdown())
        self.motion_feel.drop(self._now(), (point.x, point.y) if setdown else None)
        self._persist_preferences()

    def _advance_state(self) -> None:
        # Measuring a window may drain an idle paint. Mark this tick as
        # running so the frame cannot start a second state loop mid-update.
        if self.closed or self.state_job is None:
            return
        self.state_job = None
        self._tick_state()
        if not self.closed:
            self.state_job = self.root.after(STATE_DELAY_MS, self._advance_state)

    def _tick_state(self) -> None:
        now = self._now()
        self._sync_nest_window()
        if hasattr(self,"tray"):
            self._poll_tray()
        if self.closed:return
        if hasattr(self,"region"):
            self._refresh_displays(now)
        self._sync_minigames(now)
        if getattr(self, "life", None):
            self.life.tick(now)
        if self.state.paused or self.drag_offset is not None:
            self._tick_speech(now)
            self._sync_rest_window(now)
            return

        self._tick_rest(now)
        self._tick_speech(now)
        if self.companion.action in IDLE_PERFORMANCES and (self._settings_visible() or self._task_is_visible(now)):
            self._cancel_idle_performance(now)
        if (getattr(self, "work_started_at", None) is not None and not self.work_awarded
                and self.state.work_mode and now - self.work_started_at >= 300):
            self.work_awarded = True
            self._record_bond("work", now)
        previous_action = self.companion.action
        if previous_action in {Action.WORK_BEGIN, Action.WORK_END} and self._settings_visible():
            self.companion = replace(self.companion, started_at=now)
            self.work_buddy = self.work_buddy.postpone(now)
        if self.companion.action == Action.DANCE:
            self._sync_dance(now)
        elif not (getattr(self, "life", None) and self.life.offering and self.companion.action == self.life.offer_action):
            self.companion = advance(self.companion, now)
        if previous_action == Action.GIFT_INVITE and self.companion.action == Action.NONE:
            if GroundGame is not None:
                self._begin_fetch(now, mode="gift")
        elif previous_action in CUP_STORY_ACTIONS and self.companion.action not in CUP_STORY_ACTIONS:
            if self.story_manual:
                self._speech_event("cup_ready", now)
            self.story_manual = False
        elif previous_action == Action.FEED and self.companion.action != Action.FEED:
            self._speech_event("feed_done", now)
        if getattr(self, "life", None) and self.life.away:
            self.state = replace(self.state, mood=PetMood.IDLE, last_interaction_at=now)
            return
        if getattr(self, "nest_phase", None) is not None:
            self.state = replace(self.state, mood=PetMood.IDLE)
            return
        if self.pet_toss is not None:
            return
        animator = getattr(self, "animator", None)
        if (animator is not None and self.companion.action == Action.NONE
                and (animator.gesture_exit is not None or animator.exit_segments
                     or animator.exit_endpoint_at is not None
                     or (self.pending_fetch and animator.gait.neutral_at > now))):
            return
        if self.pending_fetch and self.companion.action not in {Action.SLEEP, Action.WAKE, Action.FEED}:
            self._begin_fetch(now, offered=getattr(self,"pending_fetch_offered",False), mode=self.pending_fetch_mode)
        if self.game_busy:
            return
        if self._settings_visible():
            self.state=replace(self.state,last_interaction_at=now,mood=PetMood.IDLE)
            self.companion=postpone_habits(self.companion,now)
            self.work_buddy=self.work_buddy.postpone(now)
        if (self.companion.action == Action.NONE and previous_action == Action.CUDDLE and not self.state.work_mode
                and not self.state.quiet_mode and not self.observation
                and not self._settings_visible() and self.rest_session.phase == RestPhase.IDLE):
            reaction = Action.SHY_GLANCE if self.companion.strokes >= 4 else Action.HAPPY_WIGGLE
            self.companion = begin(self.companion, reaction, now)
        if (self.companion.action == Action.NONE and previous_action in
                {Action.CONTACT, Action.REST_CLOSE}
                and self.state.work_mode and not self.state.quiet_mode and not self.observation
                and not self._settings_visible() and self.rest_session.phase == RestPhase.IDLE):
            self.companion = begin(self.companion, Action.WORK_BREATHE, now)
        if self.companion.action != Action.NONE:
            return

        if self.state.mood == PetMood.HAPPY and now < self.happy_until:
            return

        task_is_visible = getattr(self, "_task_is_visible", None)
        task_visible = (task_is_visible is not None and self.return_target is None
                        and self.state.mood not in {PetMood.CHASE, PetMood.POKE}
                        and task_is_visible(now))
        resting = (getattr(self, "rest_session", None) is not None
                   and self.rest_session.phase in {RestPhase.RESTING, RestPhase.FINISH})
        next_state = (replace(self.state, mood=PetMood.IDLE, last_interaction_at=now)
                      if task_visible or resting else advance_emotion(self.state, now=now))
        if self.observation:
            next_state = replace(next_state, mood=PetMood.IDLE)
        if self.companion.settled_for == next_state.last_interaction_at:
            next_state = replace(next_state, mood=PetMood.IDLE)
        if (next_state.mood == PetMood.ANGRY and not next_state.chase_enabled
                and now - next_state.last_interaction_at >= 308.0):
            self.companion = replace(sleep(self.companion, now), settled_for=next_state.last_interaction_at)
        if (not self.observation and not self.preferences.behavior.reduced_motion
                and should_start_chase(next_state, now=now) and now - next_state.last_interaction_at >= 302.0):
            next_state = self._begin_cursor_chase(next_state, now)

        if next_state.mood == PetMood.CHASE:
            if (self.preferences.behavior.reduced_motion or next_state.quiet_mode or next_state.work_mode
                    or next_state.last_chase_at is not None and now - next_state.last_chase_at >= MAX_CHASE_SECONDS):
                next_state = self._end_cursor_chase(next_state, now)

        allowed = (not task_visible and not self.hidden and not self.observation and not is_resting(next_state, now)
                   and not (getattr(self, "life", None) and self.life.offering) and CompanionPolicy.autonomous_allowed(
            quiet_mode=next_state.quiet_mode, mood_allowed=next_state.mood in {PetMood.IDLE, PetMood.WAITING},
            returning=self.return_target is not None, nap_after_return=self.nap_after_return,
            settings_visible=self._settings_visible(),
            rest_idle=getattr(self, "rest_session", None) is None or self.rest_session.phase == RestPhase.IDLE,
            menu_open=self.menu.winfo_ismapped()))
        idle_allowed = (self.animator is not None and not self.preferences.behavior.reduced_motion
                        and self.ambient_motion.alone(now)
                        and (self.motion_feel.drop_at is None or now - self.motion_feel.drop_at >= 0.6))
        if next_state.work_mode:
            reminders = not getattr(self, "life", None) and (getattr(self, "rest_session", None) is None or self.rest_session.suspended_at is None)
            self.work_buddy, action = self.work_buddy.advance(now, allowed, self.frequency.work, reminders,
                                                             motions_allowed=idle_allowed)
            if action is not None:
                if action == Action.BREAK_STRETCH and self.rest_session.invite(now):
                    action = Action.REST_OFFER
                if action in WORK_ACTIONS:
                    action = self.director.choose("work-idle", now, new_idle_first=self.work_buddy.cycle == 1)
                self.companion = begin(self.companion, action, now)
                self.director.remember(action,now)
        else:
            previous_action=self.companion.action
            choice=story_choice=None
            familiar = self.bond.level >= 1 and self.frequency.invitations
            prefers_work = self.bond.favorite == "work"
            if allowed and self.companion.action==Action.NONE and now>=self.companion.next_habit_at:
                stories_allowed = (self.frequency.invitations and not prefers_work
                                   and not self.preferences.behavior.reduced_motion)
                if stories_allowed and familiar and now >= self.companion.next_story_at:
                    story_choice=self.director.choose("story",now,self.bond.favorite)
                elif stories_allowed and self.director.context_at(now) != "idle":
                    choice = self.director.choose("idle", now)
                elif idle_allowed:
                    first_habit = self.companion.habit_index == 0 and not any(
                        action in IDLE_PERFORMANCES for action in self.director.last_used)
                    if prefers_work:
                        choice = story_choice = self.director.choose("work-idle", now, new_idle_first=first_habit)
                    else:
                        choice = self.director.choose("solitary", now, new_idle_first=first_habit)
                else:
                    allowed = False
                if GroundGame is None and story_choice == Action.GIFT_INVITE:
                    story_choice = Action.NUZZLE
            self.companion = autonomous(self.companion, now, allowed, familiar=familiar,
                                       favorite=self.bond.favorite,
                                       choice=choice,story_choice=story_choice,
                                       habit_seconds=max(self.frequency.habit, self.frequency.work)
                                       if prefers_work else None)
            if previous_action != self.companion.action:
                self.director.remember(self.companion.action,now)

        if next_state.mood != self.state.mood:
            animator = getattr(self, "animator", None)
            if (self.state.mood == PetMood.HAPPY and next_state.mood == PetMood.IDLE
                    and self.happy_until > self.state.last_interaction_at and animator is not None
                    and self.companion.action == Action.NONE and not task_visible and not self.observation):
                animator.begin_happy_return(now, getattr(self, "last_actor_pose", None))
            self.frame_index = 0
            self.base_frame_at = now
        self.state = next_state

    def _advance_motion(self) -> None:
        if self.closed or self.state.paused:
            return
        self.motion_job = None
        self._tick_motion()
        # A release can flush a pending frame, which may process a tray
        # command to pause, restore or close before control returns here.
        if not self.closed and not self.state.paused and self.motion_job is None:
            self.motion_job = self.root.after(MOTION_DELAY_MS, self._advance_motion)

    def _tick_motion(self) -> None:
        now = self._now()
        dt = min(0.1, now - self.last_motion_at)
        self.last_motion_at = now
        if self.drag_offset is not None and self.pointer_press.lost(now):
            self._cancel_pointer_press()
            if self.closed or self.state.paused:
                return
        if not self.state.paused and self.drag_offset is None and not self.menu.winfo_ismapped():
            if self.pet_toss is not None:
                self.pet_toss.advance(now)
                point=self.pet_toss.position
                self.motion_feel.move_hand(now, point.x / self.render_scale, point.y / self.render_scale)
                self._place(point)
                self.motion=Motion(float(point.x),float(point.y))
                if not self.pet_toss.active:
                    self._stop_toss(finished=True)
            if self.fetch_game is not None and getattr(self.fetch_game, "mode", None) != "gift":
                self._advance_fetch(now, dt)
            if getattr(self, "precision_game", None) is not None:
                self._advance_precision(now)
            cursor = desktop_pointer(self.root)
            x, y = self.root.winfo_x(), self.root.winfo_y()
            client_x, client_y = self.label.winfo_rootx(), self.label.winfo_rooty()
            width, height = self.root.winfo_width(), self.root.winfo_height()
            self._follow_desktop_pointer(now, dt, cursor, Point(client_x, client_y), width, height)
            target = self.return_target if not self.game_busy else None
            if self.nest_phase == "resting" and self.companion.action == Action.NONE:
                animator = self.animator
                if animator is None or (animator.last_action not in {"sleep", "wake", "wave"}
                                        and not (animator.gesture_exit or animator.exit_segments)):
                    self.nest_phase = "returning"
                    self.return_target = self.region.clamp(self.nest_return_position, width, height, self.display_id)
                    target = self.return_target
            if (self.nest_phase == "going" and self.animator is not None
                    and (self.animator.gesture_exit or self.animator.exit_segments)):
                return
            approach = None
            if cursor is not None and self.state.mood == PetMood.CHASE and not self.game_busy:
                area = self.region.display(self.display_id).work
                approach = self.ambient_motion.approach(
                    now, cursor, Point(x, y), area, width, height, Point(client_x - x, client_y - y), self.render_scale)
                target = approach.target
            if target is not None:
                self.ambient_motion.walk_remaining = hypot(target.x-self.motion.x,target.y-self.motion.y)/self.render_scale
                self.motion = ease_toward(self.motion,target,dt,self.render_scale)
                moved = Point(round(self.motion.x), round(self.motion.y))
                self._place(moved)
                if is_near(moved, target, radius=2):
                    if (approach is not None and approach.pointer_reachable and approach.pointer_settled
                            and hypot(self.motion.vx, self.motion.vy) <= 12 * self.render_scale):
                        self.state = start_poke(self.state)
                        self.ambient_motion.poke_at = now
                        self.frame_index = 0
                        self.base_frame_at = now
                    elif approach is None:
                        self.return_target = None
                        if self.ambient_motion.returning_home or self.nest_phase in {"going", "returning"}:
                            self.motion = Motion(float(target.x), float(target.y))
                            self._place(target)
                        self.ambient_motion.returning_home = False
                        if self.nest_phase == "returning":
                            self._cancel_nest_trip()
            if self.nap_after_return and self.return_target is None:
                if self.nest_phase == "going":
                    gait = self.animator.gait if self.animator is not None else None
                    # Show the planted arrival before playing the seated clip.
                    if target is not None or (gait is not None and abs(gait.yaw) >= .025):
                        return
                    self.nest_phase = "resting"
                    self.companion = sleep(self.companion, now, seconds=self.nest_sleep_seconds)
                elif self.nest_enabled and self.nest_position is not None:
                    self._begin_nest_rest(now, None)
                    return
                else:
                    self.companion = sleep(self.companion, now)
                self.nap_after_return = False
        elif self.ambient_motion.tracking or self.ambient_motion.far_since is not None:
            self.ambient_motion.look(now, 0, 0, "quiet", allowed=False, crown=False)
            self.crown_hover_at = None

    def _can_hover(self, now: float) -> bool:
        return (self.companion.action == Action.NONE and self.state.mood in {PetMood.IDLE, PetMood.WAITING}
                and self.drag_offset is None and self.pet_toss is None and not self.game_busy
                and self.nest_phase is None and self.return_target is None and not is_resting(self.state, now))

    def _follow_desktop_pointer(self, now: float, dt: float, cursor: Point | None,
                                client: Point, width: int, height: int) -> None:
        mode = ambient_mode(self.state.quiet_mode, self.state.work_mode,
                            self.preferences.behavior.reduced_motion, self.observation)
        local_x, local_y = (0, 0) if cursor is None else (cursor.x - client.x, cursor.y - client.y)
        x, y = local_x / self.render_scale, local_y / self.render_scale
        allowed = mode in {"normal", "work"} and self._can_hover(now)
        crown = (cursor is not None and allowed and is_hat(local_x, local_y, width, height)
                 and self._opaque_at(local_x, local_y))
        self.crown_hover_at = (self.crown_hover_at if self.crown_hover_at is not None else now) if crown else None
        crown_ready = self.crown_hover_at is not None and now - self.crown_hover_at >= 0.55
        self.ambient_motion.look(now, x, 108 if crown_ready else y, mode,
                                 allowed=allowed, crown=crown and not crown_ready, pointer_present=cursor is not None)

        precision = getattr(self, "precision_game", None)
        if precision is not None:
            if mode in {"normal", "work"} and precision.phase != RollPhase.RESULTS:
                ball = precision.ball_position
                dx = ball.x - client.x - width / 2
                dy = ball.y - client.y - height * .36
                # Keep some range for the distant end of the lane so the gaze
                # continues moving after the ball passes the near endpoint.
                lane_end = abs(precision.lane.start.x - client.x - width / 2) + precision.lane.distance
                target = (2.8 * dx / max(width, lane_end), 2.4 * dy / max(width * .40, hypot(dx, dy)))
                weight = 1 - exp(-max(0.0, dt) / .11)
                old = self.gaze.eyes or (0.0, 0.0)
                self.gaze = Gaze(eyes=tuple(a + (b - a) * weight for a, b in zip(old, target)))
            else:
                self.gaze = Gaze()
        elif self.fetch_game is not None:
            game = self.fetch_game
            target = game.ball_position
            if isinstance(game, FetchGame):
                if game.phase == FetchPhase.READY:
                    if self.basket_game is not None and int((now - game.phase_at) / 1.2) % 3 == 1:
                        hoop = self.basket_game.hoop
                        target = Point(hoop.x, hoop.y)
                    elif cursor is not None and is_near(cursor, target, round(90 * self.render_scale)):
                        target = cursor
                dx, dy = target.x - client.x - width / 2, target.y - client.y - height * .30
                span = max(width * .42, hypot(dx, dy))
                aim = (3 * dx / span, 2.4 * dy / span)
                weight = 1 - exp(-max(0.0, dt) / .10)
                old = self.gaze.eyes or (0.0, 0.0)
                self.gaze = Gaze(eyes=tuple(a + (b - a) * weight for a, b in zip(old, aim)))
            else:
                dx, dy = target.x - client.x - width / 2, target.y - client.y - height * .36
                length = max(280, hypot(dx, dy))
                self.gaze = follow_gaze(self.gaze, dx * 280 / length, dy * 280 / length, dt, now, responsive=False)
        elif allowed:
            dx, dy = x - 96, y - 76
            if crown_ready:
                dy = 80 / self.render_scale
            close = None if crown else follow_near_face(self.gaze, x, y, dt, now)
            self.gaze = close if close is not None else follow_gaze(
                self.gaze, dx if self.ambient_motion.hovering or crown else 0.0,
                dy if self.ambient_motion.hovering or crown else 0.0, dt, now)
        else:
            self.gaze = Gaze()

        self.tease, teased = follow_tease(self.tease, local_x - width / 2, local_y - height * 0.36, now,
                                          allowed=allowed and mode == "normal")
        if teased:
            self._play_from_menu(Action.DANCE)
        previous_action = self.companion.action
        if cursor is not None and not self.observation and self._opaque_at(local_x, local_y):
            self.companion = meet_palm(self.companion, now, local_x / width, local_y / height)
        if self.companion.action == Action.CONTACT and previous_action != Action.CONTACT:
            self.state = record_interaction(self.state, now)
            self.companion = postpone_habits(self.companion, now)
            self._record_bond("highfive", now)

    def _advance_frame(self) -> None:
        if self.closed:
            return
        if self.state.paused:
            self.interaction_timer.set_active(False)
            self.frame_job = None
            return

        now = self._now()
        self._commit_body_tap(now)
        dropping = self.motion_feel.drop_at is not None and 0 <= now - self.motion_feel.drop_at < 0.6
        chasing = (not self.game_busy and not self.state.quiet_mode and not self.state.work_mode
                   and not self.observation and not self.preferences.behavior.reduced_motion
                   and (self.state.mood in {PetMood.CHASE, PetMood.POKE}
                        or self.return_target is not None and self.ambient_motion.returning_home))
        # High-DPI video frames can finish late within a coarse Win32 timer
        # tick. Request the same scoped clock used by touch only while the
        # visible dance is playing; idle, paused and reduced motion stay calm.
        gift_playing = getattr(self.fetch_game, "mode", None) == "gift"
        timed_performance = ((gift_playing or self.companion.action in {
                                 Action.DANCE, Action.FEED, Action.FULL, Action.CUP_ENTER,
                                 Action.CUP_STEADY, Action.WATER_THANKS, Action.REST_CLOSE})
                             and not self.observation
                             and not self.preferences.behavior.reduced_motion and not self.state.quiet_mode)
        running_for_ball = (FetchGame is not None and isinstance(self.fetch_game, FetchGame)
                            and self.fetch_game.phase in {FetchPhase.CHASE, FetchPhase.CARRY}
                            and not (self.preferences.behavior.reduced_motion or self.state.quiet_mode
                                     or self.observation))
        interactive = (self.drag_active or self.pet_toss is not None or dropping or chasing or timed_performance
                       or running_for_ball
                       or self.companion.action in TIMING_SENSITIVE_TOUCH or self.companion.peek_from_belly)
        self.interaction_timer.set_active(interactive and not self.hidden and bool(self.root.winfo_viewable()))
        # Let the native timer run while decoding and painting. Tk still
        # services at most one pending frame, so a stall cannot queue a replay.
        self._schedule_frame()
        # Advance authored joins on the presentation clock, including the
        # shared low pose that takes repeated tickles directly into guard.
        if ((self.companion.peek_from_belly or self.companion.action in CUP_STORY_ACTIONS | BELLY_CHAIN
             | {Action.WATER_THANKS, Action.GIFT_INVITE, Action.FEED, Action.FULL})
                and self.state_job is not None and self.drag_offset is None
                and now >= self.companion.started_at + action_duration(self.companion)):
            self.root.after_cancel(self.state_job)
            self._advance_state()
            if self.closed or self.state.paused:
                return
        if (getattr(self.fetch_game, "mode", None) == "gift" and self.drag_offset is None
                and not self.menu.winfo_ismapped()):
            self._advance_ground(now, 0)
        if self.drag_active:
            self._show_current_frame()
            return
        frames = self.frames["chase"] if self.fetch_game is not None else self._current_frames()
        elapsed = now - self.base_frame_at
        if elapsed < 0:
            self.base_frame_at = now
        steps = max(0, int(elapsed / BASE_FRAME_SECONDS))
        finished = steps > 0 and self.frame_index + steps >= len(frames)
        self.frame_index = (self.frame_index + steps) % len(frames)
        self.base_frame_at += steps * BASE_FRAME_SECONDS

        if self.state.mood == PetMood.POKE and finished:
            self.state = self._end_cursor_chase(self.state, now)

        self._show_current_frame()

    def _schedule_frame(self) -> None:
        self.presentation_deadline, delay = frame_deadline(self.presentation_deadline, time.perf_counter())
        self.frame_job = self.root.after(delay, self._queue_frame)

    def _queue_frame(self) -> None:
        # When a render overtakes the timer, Tk must get its pending label
        # redraw before the next PhotoImage can replace it.
        self.frame_job = self.root.after_idle(self._advance_frame)

    def _current_clip(self) -> str:
        mood = self.state.mood.value
        now = self.paused_at if self.paused_at is not None else self._now()
        if mood == PetMood.CRYING.value and now - self.state.last_interaction_at >= 186.0:
            mood = PetMood.WAITING.value
        if mood not in self.frames:
            mood = PetMood.IDLE.value
        return mood

    @property
    def source_frame(self) -> tk.PhotoImage | None:
        if self._source_key is None:
            return None
        clip, index = self._source_key
        return self.frames[clip][index]

    def _current_frames(self) -> Sequence[tk.PhotoImage]:
        return self.frames[self._current_clip()]

    def _cache_photo(self, key, frame, mask, cost, gift_hit, *, idle, single_pose_idle=False):
        if cost > PHOTO_CACHE_BYTES:
            return
        self.photo_cache[key] = frame, mask, cost, gift_hit
        self.photo_cache_bytes += cost
        while len(self.photo_cache) > PHOTO_CACHE_LIMIT or self.photo_cache_bytes > PHOTO_CACHE_BYTES:
            victim = next(iter(self.photo_cache))
            # Very large sprites fit only a few photos. Keep the existing
            # recency policy there so the return swing can reuse them.
            if single_pose_idle and PHOTO_CACHE_LIMIT >= 12 and cost * 12 <= PHOTO_CACHE_BYTES:
                older = islice(self.photo_cache, len(self.photo_cache) - 1)
                victim = min(older, key=lambda entry: breath_span(entry[0]), default=victim)
            elif idle:
                # A normal breath visits more poses than fit. Prefer photos
                # used in separate passes, but give the newest eighth of the
                # cache a chance to be seen again on the way back.
                older = islice(self.photo_cache, (len(self.photo_cache) - 1) * 7 // 8)
                victim = next((key for key in older if key not in self._reused_idle), victim)
            self._reused_idle.discard(victim)
            self.photo_cache_bytes -= self.photo_cache.pop(victim)[2]

    def _show_current_frame(self) -> None:
        if self.state.paused and self.display_frame is not None:
            return
        now = self.paused_at if self.paused_at is not None else self._now()
        nest = getattr(self, "nest_window", None)
        reduced = self.preferences.behavior.reduced_motion
        blanket_lowering = False
        if nest is not None and self.companion.action == Action.WAKE and nest.covered_at is not None:
            until = nest.lower(now, instant=reduced)
            if until is not None:
                blanket_lowering = True
                if self.companion.started_at < until:
                    self.companion = replace(self.companion, started_at=until)
        dance_frame = self._sync_dance(now) if self.companion.action == Action.DANCE else None
        if (self.companion.action == Action.WAKE and self.animator is not None and not blanket_lowering
                and self.animator.last_action == "sleep" and not self.animator.exit_segments
                and self.animator.exit_endpoint_at is None):
            delay = self.animator.prepare_nest_exit(now)
            if delay:
                self.companion = replace(self.companion, started_at=now + delay)
        if self.companion.action == Action.WAKE and self.animator is not None and not blanket_lowering:
            duration = self.animator.wake_presentation_duration()
            if duration is not None:
                self.companion = replace(self.companion, wake_duration=duration)
        pose = pose_for(self.companion, now)
        prop = None
        prop_position = None
        gift_game = None
        eyes = None
        reaction_action = "belly_peek" if self.companion.peek_from_belly else self.companion.action.value
        if self.companion.action == Action.BALANCE:
            reaction_action = "act-balance"
        display_action = reaction_action
        display_age = max(0.0, now - self.companion.started_at)
        if blanket_lowering:
            display_action = "sleep"
            display_age = self.animator.last_sleep_age
        if self.companion.action in {Action.WORK_BEGIN, Action.WORK_END} and self._settings_visible():
            display_age = 0.0
        held=self.drag_active or self.pet_toss is not None
        motion_style = self.motion_feel.sample(now,held,(self.motion.x,self.motion.y),
                                              pressed=self.drag_offset is not None and not self.drag_active)
        mode = ambient_mode(self.state.quiet_mode, self.state.work_mode,
                            self.preferences.behavior.reduced_motion, self.observation)
        playing = self.fetch_game is not None or getattr(self, "game_busy", False)
        nest_walk = (mode in {"normal", "work"} and self.nest_phase in {"going", "returning"} and self.return_target is not None
                     and self.companion.action == Action.NONE)
        returning_home = self.return_target is not None and self.ambient_motion.returning_home
        walking = (not playing and not held and (
            nest_walk or mode == "normal" and self.nest_phase is None and self.state.mood == PetMood.CHASE
            or mode in {"normal", "work"} and self.nest_phase is None and returning_home))
        pursuing_ball = (mode in {"normal","work"} and not held and FetchGame is not None
                         and isinstance(self.fetch_game,FetchGame)
                         and self.fetch_game.phase==FetchPhase.CHASE)
        recovery_game = FetchGame is not None and isinstance(self.fetch_game,FetchGame) and self.fetch_game.recovery is not None
        carrying = recovery_game and self.fetch_game.phase==FetchPhase.CARRY and not held
        orange_pursuit = pursuing_ball and recovery_game and self.fetch_game.mode == "fetch"
        if carrying:
            self.ambient_motion.walk_remaining=hypot(self.motion.x-self.fetch_game.origin.x,
                                                      self.motion.y-self.fetch_game.origin.y)/self.render_scale
            self.ambient_motion.cycle_distances=self.animator.loaded_gait.cycle_distances
        elif (pursuing_ball or walking) and self.animator is not None:
            self.ambient_motion.cycle_distances=self.animator.gait.cycle_distances
        passive = (not held and not playing and self.nest_phase is None and pose is None
                   and self.companion.action == Action.NONE)
        sampled_hover = self.animator is not None and self.ambient_motion.look_at is not None
        can_hover = (mode in {"normal", "work"} and not self.state.paused and not self.hidden
                     and self._can_hover(now) and not self.menu.winfo_ismapped())
        live_look = sampled_hover and can_hover
        ambient = self.ambient_motion.sample(now, (self.motion.x, self.motion.y), self.render_scale,
                                             mode, walking=walking or pursuing_ball or carrying, looking=live_look,
                                             pursuing=orange_pursuit)
        if carrying:
            game=self.fetch_game
            age=max(0.0,game.last_at-game.phase_at)
            # The planted turn leads the first step. Unwind the body only
            # after arrival, so the feet still alternate over the final pixels.
            direction=-1 if game.origin.x<game.return_from.x else 1
            entry=min(1,age/.20)
            turn=.68*entry*entry*(3-2*entry)+.32*max(0,min(1,(age-.22)/.12))
            if game.settled_at is not None:
                settle=max(0,1-(game.last_at-game.settled_at)/.30)
                turn=settle*settle*(3-2*settle)
            ambient=replace(ambient, facing=direction*turn,
                            travel_stride=ambient.stride if game.mode == "fetch" else None)
        task_pose = getattr(self, "_task_pose", None)
        task_pose = (task_pose(now) if task_pose is not None and passive and self.state.mood == PetMood.IDLE
                     and self.return_target is None else None)
        if self.preferences.behavior.reduced_motion:
            motion_style = replace(motion_style, sway=motion_style.sway*0.25, squash=motion_style.squash*0.2,
                                   stride=motion_style.stride*0.4, lean=motion_style.lean*0.4)
        if not held and self.companion.action in BELLY_CHAIN:
            motion_style = MotionStyle()
        head_offset = self.touch_feel.sample(now, not held and self.companion.action in
                                             {Action.PET, Action.RELEASE, Action.CUDDLE, Action.WORK_CUDDLE, Action.NUZZLE})
        brush = getattr(self, "brush", None)
        brush_y = 0.0
        if brush is not None and self.companion.action in {Action.BRUSH, Action.BRUSH_EXIT} and not held:
            # Brush clips already supply the shoulder/torso motion. A second
            # press-squash layer would snap off during release at the fast-path threshold.
            motion_style = MotionStyle()
            if not (self.state.quiet_mode or reduced):
                head_offset = brush.head_offset(now, calm=self.state.work_mode,
                                                settling=self.companion.action == Action.BRUSH_EXIT)
            if brush.axis == 1:
                brush_y, head_offset = head_offset, 0.0
        if held:
            clip, index = "poke", 2
            display_action="lift"
            started=self.pet_toss.lift_started_at if self.pet_toss is not None else self.drag_started_at
            display_age = max(0.0, now - started) if started is not None else 0.0
        elif getattr(self, "rhythm_game", None) is not None:
            display_action, display_age, index = self.rhythm_game.pose(now)
            clip = "highfive" if index else "idle"
        elif getattr(self, "precision_game", None) is not None and pose is None:
            clip, index = "idle", 0
            if mode in {"normal", "work"} and self.precision_game.phase != RollPhase.RESULTS:
                eyes = self.gaze.eyes
        elif dance_frame is not None:
            clip, index = ("idle", 0) if self.animator is not None else ("happy", int(dance_frame.age / 0.2) % 4)
            display_action = dance_frame.clip
            display_age = dance_frame.age
        elif GroundGame is not None and isinstance(self.fetch_game, GroundGame):
            game = self.fetch_game
            presentation = game.presentation(game.last_at if game.mode == "gift" else now)
            clip, index = "idle", 0
            if game.mode == "gift":
                motion_style = MotionStyle()
                if not game.delivered:
                    gift_game = game
            if presentation:
                display_action, display_age = presentation
            else:
                display_action, display_age = "none", 0
        elif self.fetch_game is not None:
            game = self.fetch_game
            phase = game.phase
            display_age = max(0.0, now - game.phase_at)
            display_action = phase.value
            roll_pose = game.roll_presentation() if game.mode == "roll" else None
            if roll_pose:
                clip, index = "idle", 0
                display_action, display_age = roll_pose
            elif game.mode == "roll" and phase in {FetchPhase.READY, FetchPhase.DRAGGING, FetchPhase.FLIGHT}:
                clip, index, display_action = "idle", 0, "recovery-tracking"
                display_age = max(0.0, now - game.tracking_at) if phase != FetchPhase.READY else .5
                if mode in {"normal", "work"}:
                    eyes = self.gaze.eyes
            elif phase == FetchPhase.OFFER:
                clip, index = "fetch", 0 if display_age < 0.5 else 1
                prop = 0 if display_age >= 0.5 else None
            elif phase == FetchPhase.READY:
                clip, index = "fetch", 1
            elif phase in {FetchPhase.DRAGGING, FetchPhase.FLIGHT}:
                clip, index = (("gaze", self.gaze.direction) if display_age >= 0.35 and self.gaze.direction is not None
                               else ("fetch", 2))
            elif phase in {FetchPhase.CHASE, FetchPhase.EDGE_ROLL}:
                clip, index, display_action = "chase", 0, "chase"
                if (phase == FetchPhase.CHASE and self.fetch_game.travel_speed > self.fetch_game.walk_speed
                        and hypot(self.motion.vx, self.motion.vy) > self.fetch_game.walk_speed
                        and not self.preferences.behavior.reduced_motion):
                    index = int(display_age * 12) % len(self.frames[clip])
                    display_action = "fetch_run"
            elif phase == FetchPhase.INSPECT:
                clip, index = "fetch", 2
            elif phase == FetchPhase.FUMBLE:
                clip, index = "fetch", 3
            elif phase == FetchPhase.PICKUP:
                clip, index = "fetch", 3 if display_age < 0.4 else 4
                if game.recovery is None and game.mode == "fetch":
                    center = game.ball_position
                    prop = 0
                    prop_position = ((center.x - self.label.winfo_rootx()) / self.render_scale,
                                     (center.y - self.label.winfo_rooty()) / self.render_scale)
            elif phase == FetchPhase.CARRY:
                clip, index = "fetch", 5
                prop = None if game.mode == "roll" else 0
            else:
                clip, index = "fetch", 2 if display_age < 0.3 else 7
        elif pose is not None:
            clip, index = pose.clip, pose.frame
            prop = 0 if self.companion.action == Action.INVITE_PLAY else 1 if self.companion.action == Action.WRONG_ITEM else None
            if self.companion.action == Action.STOW and display_age < 0.65:
                prop = 1
        elif task_pose is not None:
            clip, index = task_pose
            display_action = "task_feedback" if mode in {"quiet", "reduced"} else "expression-" + clip
        elif walking:
            clip, index = ("angry", 0) if self.state.mood == PetMood.CHASE else ("idle", 0)
        elif passive and self.drag_offset is not None and getattr(self, "body_tap_press", False):
            # The press already has a compression response. Wait for release
            # before committing the body-tap clip and its reaction tail.
            clip, index = "idle", 0
        elif sampled_hover and passive and self.state.mood == PetMood.IDLE:
            phase = blink_phase(now, self.companion.blink_period, True)
            closure = max(0.0,min(1.0,phase/.08,(.24-phase)/.125))
            tracking = self.ambient_motion.eyes if live_look else None
            clip, index = "idle", 0
            ambient = replace(ambient,eyelid=round(8*closure))
            if tracking is not None:
                eyes = tuple(v*(1-closure) for v in tracking)
        elif passive and self.state.mood == PetMood.POKE and mode == "normal" and self.ambient_motion.poke_at is not None:
            clip, index = "poke", min(self.frame_index, len(self.frames["poke"])-1)
            display_action = "pointer-left" if self.ambient_motion.chase_side < 0 else "pointer-right"
            display_age = max(0,now-self.ambient_motion.poke_at)
        elif not sampled_hover and can_hover and self.gaze.eyes is not None and self.animator is not None:
            clip, index = "idle", 0
            blink = idle_frame(now, self.companion.blink_period, variable=True)
            if blink == 3:
                index = blink
            else:
                eyes = self.gaze.eyes
        elif not sampled_hover and can_hover and self.gaze.direction is not None:
            if self.gaze.direction % 2 == 0 and now < self.gaze.head_ready_at:
                clip, index = "attention", self.gaze.direction // 2
            else:
                clip, index = "gaze", self.gaze.direction
        elif passive and self.state.mood in {PetMood.WAITING, PetMood.CRYING, PetMood.ANGRY, PetMood.HAPPY,
                                             PetMood.THINKING, PetMood.TALKING, PetMood.FAILED}:
            clip, index = emotion_frame(self.state.mood, now - self.state.last_interaction_at, self.frame_index,
                                        gesture=mode == "normal")
            index %= len(self.frames[clip])
            if mode not in {"quiet", "reduced"}:
                display_action = "expression-" + clip
            if live_look and clip == "waiting":
                eyes = self.ambient_motion.eyes
        else:
            clip = self._current_clip()
            frames = self.frames[clip]
            index = (idle_frame(now, self.companion.blink_period, variable=True) if self.state.mood == PetMood.IDLE else 0 if clip == "chase"
                     else self.frame_index % len(frames))
        setdown = self.animator.setdown if self.animator is not None else None
        if (setdown is not None and self.motion_feel.drop_at is not None
                and now >= self.motion_feel.drop_at + setdown.duration):
            self.motion_feel.drop_at = None
            self.animator.setdown = setdown = None
        landing_duration = setdown.duration if setdown is not None else 0.6
        if (self.motion_feel.drop_at is not None and self.companion.action == Action.NONE
                and self.fetch_game is None and not self.drag_active
                and 0 <= now-self.motion_feel.drop_at < landing_duration):
            display_action="land"
            display_age=now-self.motion_feel.drop_at
        live = self.live_touch
        if ((live.contact is not None and display_action != "pet")
                or (live.outro is not None and display_action not in {"release", "work_cuddle", "lift", "land"})):
            live.clear()
        touch_pose = live.sample(now)
        if live.short_landing and display_action == "land" and touch_pose is None:
            display_action = "none"
        if live.lift_started_at is not None and display_action == "lift":
            display_age = max(0.0, display_age - LiveTouch.LIFT_BLEND)
        if touch_pose is not None and not self.animator.exit_segments:
            clip, index = "idle", 0
        if display_action not in {"lift", "land"}:
            live.lift_started_at = None
            if self.motion_feel.drop_at is None or now - self.motion_feel.drop_at >= 0.6:
                live.short_landing = False
        if (self.fetch_game is not None and self.fetch_game.phase == FetchPhase.READY
                and getattr(self, "fetch_invite_frame", None) is not None):
            # The separate toy window replaces the prop in the same grip pose.
            display_action, display_age = "invite_play", self.fetch_invite_frame / 30
            prop = None
        elif recovery_game and self.fetch_game.phase in {FetchPhase.PICKUP, FetchPhase.CARRY, FetchPhase.DELIVER}:
            display_action={FetchPhase.PICKUP:"recovery-pickup",FetchPhase.CARRY:"recovery-carry",
                            FetchPhase.DELIVER:"recovery-offer"}[self.fetch_game.phase]
            display_age=max(0,self.fetch_game.last_at-self.fetch_game.phase_at)
            prop=None
        elif (self.fetch_game is not None and isinstance(self.fetch_game, FetchGame)
              and self.fetch_game.mode == "fetch" and self.fetch_game.phase in {
                  FetchPhase.OFFER, FetchPhase.READY, FetchPhase.DRAGGING, FetchPhase.FLIGHT}):
            clip, index, prop = "idle", 0, None
            display_action = ("recovery-ready" if self.fetch_game.phase in {FetchPhase.OFFER, FetchPhase.READY}
                              else "recovery-tracking")
            if display_action == "recovery-tracking":
                display_age = max(0, now - self.fetch_game.tracking_at)
            if mode in {"normal", "work"}:
                eyes = self.gaze.eyes
        elif pursuing_ball:
            display_action = "fetch_run"
            motion_style = replace(motion_style,stride=0.0,lean=0.0)
        elif ((not passive and not nest_walk) or touch_pose is not None
              or display_action != "none" and not (display_action == "expression-waiting"
                                                    and live_look and self.ambient_motion.tracking)):
            ambient = None
        elif walking or self.state.mood == PetMood.POKE:
            motion_style = replace(motion_style, stride=0.0, lean=0.0)
        if self.animator is not None:
            until = self.animator.finish_reaction_before(
                display_action, now, getattr(self, "last_actor_pose", None),
                going_to_nest=self.nest_phase == "going" and display_action == "none",
            )
            if until is not None:
                if display_action in {"brush", "brush-exit"}:
                    brush_y = head_offset = 0.0
                if (display_action==reaction_action and self.companion.action!=Action.NONE
                        and self.companion.started_at<until):
                    delay = until - self.companion.started_at
                    cooldown = self.companion.feed_available_at
                    if self.companion.action == Action.FEED:
                        cooldown += delay
                    deadline = self.companion.sleep_until
                    self.companion = replace(self.companion, started_at=until, feed_available_at=cooldown,
                                             sleep_until=deadline + delay if deadline is not None else None)
                    if self.companion.action == Action.SLEEP and self.state.rest_until is not None:
                        self.state = replace(self.state, rest_until=self.state.rest_until + delay)
                    display_age=0.0
        self._source_key = clip, index
        if self.animator is None:
            frame = self.frames[clip][index]
        ear_tap = getattr(self, "ear_tap", None)
        ear_motion = None
        if (ear_tap is not None and display_action == "none" and clip == "idle"
                and not (held or self.state.quiet_mode or reduced or self.observation)):
            age = now - ear_tap[0]
            if 0 <= age < .20:
                progress = age / .20
                ear_motion = (ear_tap[1], .85 * (1 - progress) * min(1, 8 * progress))
        request = (clip, index, now, display_action, self.drag_active, self.state.quiet_mode, self.state.work_mode, prop,
                   motion_style, head_offset, touch_pose, eyes, ambient, brush_y, ear_motion, prop_position)
        if request == self.last_render_request:
            return
        self.last_render_request = request
        gift_hit = None
        if self.animator is not None:
            on_cushion = self.nest_phase == "resting" or bool(nest is not None and nest.covered_at is not None
                                                              and display_action == "sleep")
            self.animator.use_detail = self.render_scale > 1.001
            # With pointer sampling the blink is layered over one base pose.
            # The fallback cycles several poses and has different reuse patterns.
            single_pose_idle = (sampled_hover and mode == "normal" and passive and self.state.mood == PetMood.IDLE
                                and (clip, index) == ("idle", 0) and ambient is not None)
            image = self.animator.render(
                (clip, index), now, display_action, display_age,
                calm=self.state.quiet_mode or self.state.work_mode or self.preferences.behavior.reduced_motion, prop=prop, motion=motion_style,
                head_offset=head_offset,
                touch_pose=touch_pose,
                eyes=eyes,
                ambient=ambient,
                allow_happy_return=(self.animator.happy_return is not None
                                    and passive and clip == "idle" and display_action == "none"
                                    and self.state.mood == PetMood.IDLE and mode in {"normal", "work"}
                                    and self.drag_offset is None
                                    and not self.menu.winfo_ismapped() and not self._settings_visible()),
                nest=on_cushion,
                reduced=reduced,
                prop_position=prop_position,
                single_pose_idle=single_pose_idle,
                doze_period=self.frequency.habit if self.frequency.invitations else None,
            )
            token=image.info.get("lulu_frame") if self.animator.raw_dense else image.info.get("lulu_render")
            daily_pose = image
            if abs(brush_y) >= 0.015:
                from lulu_pet.animation import warp_head

                image = warp_head(image, (96, 75, 100, 90), (96, 75 + brush_y, 100, 90),
                                  floor=125, smooth_edges=MACOS)
                token = None
            if ear_motion is not None and ear_motion[1] > .025 and self.animator.gesture_exit is None:
                image = _flick_ear(image, *ear_motion)
                token = None
            if nest is not None:
                dense = self.animator.dense_token
                resting_pose = (dense is not None and (dense[0] in {"nest-loop", "nest-doze"}
                                or dense[0] == "nest-settle" and dense[1] >= 64))
                sleeping_in_nest = (self.nest_phase == "resting" and self.companion.action == Action.SLEEP
                                    and resting_pose and not (held or self.observation or self.hidden))
                nest.controls(sleeping_in_nest)
                if (sleeping_in_nest or blanket_lowering) and dense is not None and dense[0] == "nest-loop":
                    peek = self.animator.nest_peek(image, nest.blink_frame(now) or 0)
                    if peek is not image:
                        image, token = peek, None
                if ((display_action == "sleep" and on_cushion)
                        or display_action in {"lift", "land"} and getattr(nest, "lower_at", None) is not None):
                    if display_action != "sleep":
                        nest.lower(now, instant=reduced)
                    covered = nest.composite_blanket(image, now, instant=reduced)
                    if covered is not image:
                        image = covered
                        image.info.pop("lulu_frame", None)
                        token = None
            self.last_actor_pose=image
            target_contact = 0.0 if held or self.animator.airborne_setdown else 1.0
            max_change = min(.1,max(0.0,now-self.contact_at)) / .24
            self.contact_amount += max(-max_change,min(max_change,target_contact-self.contact_amount))
            self.contact_at = now
            shadow_level = round(self.contact_amount*16)
            patch=None
            shift=(0,0)
            if recovery_game:
                actor=self.fetch_game.last_pet
                physical=self.fetch_game.window_position(actor)
                shift=(actor.x-physical.x,actor.y-physical.y)
            if recovery_game and self.fetch_game.phase==FetchPhase.PICKUP:
                center,offset=self.fetch_game.pickup_adjustment()
                if abs(offset[0])+abs(offset[1])>.08:
                    patch=(center,offset,(17,17),(41,55))
            floor_offset=shift
            dance_token=self.animator.dense_token
            if dance_token and dance_token[0].startswith('dance-'):
                track=self.animator.clips.specs.get(dance_token[0],{}).get('dance_shadow',())
                if 0<=dance_token[1]<len(track):
                    center,level=track[dance_token[1]]
                    floor_offset=(round(center*self.render_scale),0)
                    shadow_level=min(shadow_level,level)
            planted = self.animator.loaded_gait if carrying else self.animator.gait if orange_pursuit else None
            contact_token = self.animator.recovery_token if carrying else self.animator.gait.last_token
            if contact_token and (walking or pursuing_ball or carrying) and not reduced:
                player = self.animator.loaded_gait if carrying else self.animator.gait
                name, cell = contact_token
                shadow_track = player.clips.specs.get(name, {}).get("gait_shadow", ())
                if 0 <= cell < len(shadow_track):
                    center, level = shadow_track[cell]
                    floor_offset = (floor_offset[0] + round(center * self.render_scale), floor_offset[1])
                    shadow_level = min(shadow_level, level)
            for player in (self.animator.gait, self.animator.loaded_gait):
                if player is not planted and player.contact_key is not None:
                    player.clear_contact()
            if planted is not None and contact_token:
                foot=planted.planted_offset(contact_token,
                    (self.motion.x/self.render_scale,self.motion.y/self.render_scale), now)
                if foot is not None:
                    sole,(dx,dy)=foot
                    # Distribute planted-foot compensation between pelvis and
                    # ankle. Never elongate one shoe to cover a full step.
                    bx,by=planted.pelvis
                    shift=(shift[0]+round(bx*self.render_scale),shift[1]+round(by*self.render_scale))
                    patch=(sole,(max(-13,min(13,dx-bx)),max(-13,min(13,dy-by))),(14,9),(39,37))
            cache_key=(token,round(self.render_scale,4),shadow_level,shift,floor_offset,
                       tuple(tuple(round(v,2) for v in part) for part in patch) if patch else None) if token is not None else None
            gift_position = None
            if gift_game is not None and token and token[0] == display_action:
                center = gift_orange(gift_game.direction, token[1])
                fruit = self.gift_art
                gift_position = (round(center.x * self.render_scale) - fruit.width // 2,
                                 round(center.y * self.render_scale) - fruit.height // 2)
                cache_key += ("gift", gift_game.direction)
            size = (round(192 * self.render_scale), round(208 * self.render_scale))
            ready_detail = None
            detail_spec = self.animator.clips.specs.get(token[0], {}) if self.animator.raw_dense and token else {}
            clip_name = token[0] if detail_spec else None
            cup_transition = clip_name in ("rest-cup-enter", "rest-cup-close")
            if ((cup_transition or display_action == "feed" and clip_name in MEAL_CLIPS)
                    and self.render_scale > 1.001 and shadow_level == 16
                    and shift == floor_offset == (0, 0) and patch is None
                    and detail_spec.get("detail_file") and detail_spec.get("detail_pages")):
                if self.meal_detail is None:
                    self.meal_detail = DetailLookahead(self.animator.clips, MEAL_CLIPS, color_key=not MACOS)
                ready_detail = self.meal_detail.take(token, size)
                self.meal_detail.request_after(token, size, (clip_name,) if cup_transition else MEAL_CLIPS)
            elif self.meal_detail is not None:
                self.meal_detail.clear()
            idle_photo = mode == "normal" and token is not None and token[0] == "idle-render"
            cached=self.photo_cache.get(cache_key) if cache_key is not None else None
            if cached is not None:
                frame,mask,cost,self.gift_hit=cached
                if idle_photo and frame is not self.display_frame:
                    self._reused_idle.add(cache_key)
                self.photo_cache.move_to_end(cache_key)
                self.animator.alpha=mask
                self.display_frame=frame
                if self.label.cget("image")!=str(frame):self.label.configure(image=frame)
                return
            if ready_detail is not None:
                mask, image = ready_detail
            else:
                if self.render_scale > 1.001 and self.animator.raw_dense and token is not None:
                    detail = self.animator.clips.detail_frame(token)
                    if detail is not None:
                        image = detail
                if image is daily_pose and self.render_scale > 1.001:
                    image = image.info.get("daily_detail", image)
                if patch:
                    from lulu_pet.pose_patch import move_patch
                    image = move_patch(image, *patch)
                if abs(self.render_scale - 1) > .001:
                    image = resize_sprite(image, size)
                mask, image = prepare_actor_frame(
                    image, color_key=not MACOS, contact=shadow_level / 16, shift=shift, floor_offset=floor_offset,
                )
            if gift_position is not None:
                exposed = gift_foreground(fruit, mask, gift_position, shade_contact=True)
                if exposed is not None:
                    # One Tk photo publishes the pose, prop, and occlusion together.
                    image.alpha_composite(exposed, gift_position)
                    gift_alpha = exposed.getchannel("A")
                    if MACOS:
                        gift_alpha = gift_alpha.point(ALPHA_TABLE)
                    gift_hit = GiftHit((*gift_position, *exposed.size), gift_alpha.tobytes())
            self.animator.alpha=mask
            if cache_key is not None:
                frame=ImageTk.PhotoImage(image,master=self.root)
                cost=image.width*image.height*5 + (len(gift_hit.pixels) if gift_hit is not None else 0)
                self._cache_photo(cache_key, frame, mask, cost, gift_hit, idle=idle_photo,
                                  single_pose_idle=idle_photo and single_pose_idle)
            elif (self.render_photo is not None and self.render_photo.width()==image.width
                    and self.render_photo.height()==image.height):
                if (self.render_photo_back is None or self.render_photo_back.width()!=image.width
                        or self.render_photo_back.height()!=image.height):
                    self.render_photo_back=ImageTk.PhotoImage(image,master=self.root)
                else:
                    self.render_photo_back.paste(image)
                self.render_photo,self.render_photo_back=self.render_photo_back,self.render_photo
                frame=self.render_photo
            else:
                frame=ImageTk.PhotoImage(image,master=self.root)
                self.render_photo=frame
        elif gift_game is not None and gift_game.phase == GroundPhase.WAIT:
            # The basic Tk renderer still offers the fruit on its waiting pose.
            fruit = self.prop_frames[0]
            center = gift_game.ball_position
            x = max(0, min(frame.width() - fruit.width(),
                           center.x - self.label.winfo_rootx() - fruit.width() // 2))
            y = max(0, min(frame.height() - fruit.height(),
                           center.y - self.label.winfo_rooty() - fruit.height() // 2))
            composite = tk.PhotoImage(master=self.root, width=frame.width(), height=frame.height())
            composite.tk.call(str(composite), "copy", str(fruit), "-to", x, y)
            composite.tk.call(str(composite), "copy", str(frame), "-compositingrule", "overlay")
            width = min(fruit.width(), frame.width() - x)
            height = min(fruit.height(), frame.height() - y)
            tkapp = composite.tk
            fruit_name, actor_name = str(fruit), str(frame)
            pixels = bytes(
                not tkapp.getboolean(tkapp.call(fruit_name, "transparency", "get", px, py))
                and tkapp.getboolean(tkapp.call(actor_name, "transparency", "get", x + px, y + py))
                for py in range(height) for px in range(width)
            )
            gift_hit = GiftHit((x, y, width, height), pixels)
            frame = composite
        self.gift_hit = gift_hit
        self.display_frame = frame
        if self.label.cget("image") != str(frame):
            self.label.configure(image=frame)

    def _opaque_at(self, x: int, y: int) -> bool:
        frame = self.display_frame
        if self.animator is not None and self.animator.alpha is not None:
            mask = self.animator.alpha
            return 0 <= x < mask.width and 0 <= y < mask.height and mask.getpixel((x, y)) >= 48
        return (frame is not None and 0 <= x < frame.width() and 0 <= y < frame.height()
                and not frame.transparency_get(x, y))


def run_app(asset_root: Path,smoke_ms: int | None = None,diagnostic_path: Path | None = None,
            qa_window: bool = False,qa_work_mode: bool = False, start_fetch: bool = False,
            start_cup: bool = False, visual_story: bool = False) -> int:
    enable_dpi_awareness()
    guard = DesktopInstance() if smoke_ms is None else None
    if guard is not None and not guard.acquire():
        guard.request_restore()
        return 0
    try:
        root = tk.Tk()
        if MACOS:
            root.withdraw()
        settings_path = default_preferences_path() if smoke_ms is None else None
        if settings_path is not None:
            from lulu_pet.preferences import seed_preview_profile
            try:
                seed_preview_profile(settings_path)
            except (PreferencesError, OSError) as error:
                LOGGER.warning("Could not inherit settings for preview: %s", error)
        # On Windows Python 3.11, monotonic() quantizes animation ages to
        # GetTickCount64 ticks even while Tk's high-resolution timer is active.
        window = PetWindow(root=root, asset_root=asset_root, settings_path=settings_path,
                           clock=time.perf_counter)
        if MACOS:
            from lulu_pet.macos import configure_application

            configure_application(root, window)
        if window.animator is not None:
            root.after_idle(window.animator.nuzzle_clips.frame, "gemini-nuzzle", 0)
            root.after_idle(window.animator.nuzzle_clips.frame, "nuzzle-to-lift", 0)
            root.after_idle(window.animator.gait.warm)
        if guard is not None:
            guard.consume_restore()
            window.instance_guard = guard
            from lulu_pet.task_feedback import TaskFeedback
            try:
                window.task_feedback = TaskFeedback(guard.path.parent)
            except OSError as error:
                LOGGER.warning("Optional local task signals unavailable: %s", error)
        if qa_window:
            root.overrideredirect(False)
            if MACOS:
                root.wm_attributes("-transparent", False)
                root.configure(background=TRANSPARENT_COLOR)
                window.label.configure(background=TRANSPARENT_COLOR)
            else:
                root.wm_attributes("-transparentcolor","")
            root.title(QA_WINDOW_TITLE)
            root.geometry("+650+360")
            if qa_work_mode:
                window.state = replace(window.state, work_mode=True)
                window.work_var.set(True)
        if MACOS:
            root.deiconify()
            root.update_idletasks()
            if not qa_window:
                root.wm_attributes("-topmost", True)
            window.motion = Motion(float(root.winfo_x()), float(root.winfo_y()))
        try:
            from lulu_pet.tray_bridge import TrayBridge
            window.tray=TrayBridge(asset_root/"idle/frame_001.png")
            window.tray.start()
        except (ImportError,OSError,RuntimeError) as error:
            LOGGER.warning("Tray unavailable; use the pet's right-click menu: %s",error)
        if diagnostic_path is not None:
            def report_ready():
                import json
                data=json.loads(diagnostic_path.read_text(encoding="utf-8"))
                data["ui"]={"ready":True,"size":[root.winfo_width(),root.winfo_height()],
                            "tray_visible":bool(window.tray and window.tray.ready),
                            "tray_backend":window.tray.backend if window.tray else None,
                            "windowing_system":str(root.tk.call("tk","windowingsystem")),
                            "tcl_patchlevel":str(root.tk.call("info","patchlevel")),
                            "tk_patchlevel":str(root.tk.call("package","provide","Tk")),
                            "display_count":len(window.region.displays),"render_scale":window.render_scale,
                            "dense_clips":len(window.animator.clips.specs) if window.animator else 0,
                            "tcl_library":str(root.tk.call("info","library")),"tk_library":root.tk.eval("set tk_library")}
                diagnostic_path.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
            root.after(200,report_ready)
            if qa_window:
                def log_input(event):
                    import json
                    data=json.loads(diagnostic_path.read_text(encoding="utf-8"))
                    inputs=data.setdefault("qa_inputs",[])
                    inputs.append({"event":str(event.type),"point":[event.x_root,event.y_root],
                                   "dragging":window.drag_active,"throwing":window.pet_toss is not None,
                                   **window.capture_diagnostics(),
                                   "size_percent":window.size_percent,"allow_throw":window.allow_throw,
                                   "position":[root.winfo_x(),root.winfo_y()]})
                    data["qa_inputs"]=inputs[-100:]
                    diagnostic_path.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
                for event in ("<ButtonPress-1>","<B1-Motion>","<ButtonRelease-1>"):
                    window.label.bind(event,log_input,add="+")
                previous_qa_state = None
                qa_fetch_clicked = False
                def report_qa_state():
                    nonlocal previous_qa_state, qa_fetch_clicked
                    if window.closed:
                        return
                    state = {"action": window.companion.action.value,
                             "work_mode": window.state.work_mode,
                             **window.game_diagnostics(),
                             "speech_enabled": window.preferences.behavior.speech_enabled,
                             "speech": window.speech.text,
                             "bubble_visible": bool(window.speech_window and window.speech_window.visible),
                             "settings_visible": window._settings_visible()}
                    if state != previous_qa_state:
                        import json
                        data = json.loads(diagnostic_path.read_text(encoding="utf-8"))
                        data["qa_states"] = (data.get("qa_states", []) + [{"at": window._now(), **state}])[-120:]
                        diagnostic_path.write_text(json.dumps(data, indent=2)+"\n", encoding="utf-8")
                        previous_qa_state = state
                        if start_cup and window.companion.action == Action.CUP_WAIT:
                            # Record the waiting pose before exercising the normal click bindings.
                            x = round(108 * window.render_scale)
                            y = round(139 * window.render_scale)
                            window.label.event_generate("<ButtonPress-1>", x=x, y=y)
                            window.label.event_generate("<ButtonRelease-1>", x=x, y=y)
                    game = window.fetch_game
                    if (MACOS and start_fetch and not qa_fetch_clicked and game is not None
                            and game.mode == "fetch" and game.phase == FetchPhase.READY
                            and window.toy_window is not None and window.toy_window.label.winfo_viewable()):
                        # Exercise the orange's usual click handlers after the toy maps.
                        toy = window.toy_window
                        x, y = toy.image.width() // 2, toy.image.height() // 2
                        point = dict(x=x, y=y, rootx=toy.label.winfo_rootx() + x, rooty=toy.label.winfo_rooty() + y)
                        qa_fetch_clicked = True
                        toy.label.event_generate("<ButtonPress-1>", **point)
                        toy.label.event_generate("<ButtonRelease-1>", **point)
                    root.after(250, report_qa_state)
                root.after(250, report_qa_state)
        if smoke_ms is not None:
            root.after(smoke_ms, window.close)
        if start_fetch:
            root.after(350, window._start_fetch)
        if start_cup and smoke_ms is not None:
            window._apply_behavior(replace(window.preferences.behavior, speech_enabled=True))
            root.after(350, window._start_cup_story)
        if visual_story:
            from lulu_pet.visual_fixture import start
            start(window, diagnostic_path)
        root.mainloop()
        if diagnostic_path is not None and smoke_ms is not None and window.closed:
            import json

            report = json.loads(diagnostic_path.read_text(encoding="utf-8"))
            if "ui" in report:
                report["ui"]["clean_shutdown"] = True
                diagnostic_path.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
        return 0
    finally:
        if guard is not None:
            guard.close()
