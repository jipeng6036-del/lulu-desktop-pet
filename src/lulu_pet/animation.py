"""Continuous presentation of existing poses; no generated art or network calls."""

from __future__ import annotations

from math import asin, ceil, cos, exp, pi, sin
from dataclasses import dataclass, replace
from functools import lru_cache, partial
from pathlib import Path
from collections import OrderedDict
import logging
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from lulu_pet.ambient_motion import AmbientPose
from lulu_pet.motion_feel import LiveTouchPose, MotionStyle
from lulu_pet.clip_library import ClipLibrary
from lulu_pet.companion import (
    Action, DURATIONS, HIGHFIVE_LOWER_AT, IDLE_PERFORMANCES, WORK_CUDDLE_LEAD, WORK_NAP_WAKE_AT,
    blink_phase,
)
from lulu_pet.ground_geometry import GROUND_Y
from lulu_pet.gift_gesture import gift_cancel_segments
from lulu_pet.desktop_image import ALPHA_TABLE, transform_sprite
from lulu_pet.expression_art import WaitingArm, expression_detail, folded_paws
from lulu_pet.mood_joins import INDEX as MOOD_JOINS
from lulu_pet.gait import GaitPlayer
from lulu_pet.gesture_exit import (
    GestureExit, PAW_EXIT_CLIPS, IDLE_PAW_DRAG_EXIT_LIMIT, brush_landing_segments, gesture_exit,
    recovery_offer_segments,
)
from lulu_pet.dance import DanceExit, SETTLE_CLIP, SETTLE_FRAMES, release_frame as dance_release_frame, settle_slot


BREATH_X = .0042
BREATH_Y = .0074
IDLE_SCALE_STEP = .0004
EXPRESSION_JOIN_SECONDS = 6 / 30
EXPRESSION_TAIL_FPS = 45
IDLE_PERFORMANCE_NAMES = frozenset(action.value for action in IDLE_PERFORMANCES)
BRUSH_POSE_CLIPS = frozenset({"pet-enter", "pet-loop", "brush", "brush-exit"})
TOUCH_POSE_CLIPS = frozenset({
    "touch-relax-enter", "touch-relax-hold", "touch-relax-exit", "touch-nuzzle",
    "cuddle-join", "gemini-nuzzle", "gemini-nuzzle-release",
})
CUP_LIFT_CLIPS = frozenset({"rest-cup-enter", "story-cup-steady", "rest-cup-hold", "rest-cup-close"})
HEAD_RED = [0]*23 + [255]*233
HEAD_GOLD = [0]*36 + [255]*220
HEAD_RUN = re.compile(rb"[\x40-\xff]+")  # Mask values >= 64.


def _expression_settle(index, anchor):
    return min(.12, abs(anchor-index)/30)


@lru_cache(maxsize=128)
def _breath_span(sx, sy):
    # The two scales follow the same cosine. Intersect their rounding
    # intervals and account for the longer dwell near each turning point.
    radius = IDLE_SCALE_STEP / 2
    low = max(-1., (sx-1-radius)/BREATH_X, (sy-1-radius)/BREATH_Y)
    high = min(1., (sx-1+radius)/BREATH_X, (sy-1+radius)/BREATH_Y)
    return asin(high) - asin(low) if low < high else 0.


def breath_span(token):
    """Angular span of an idle pose, or a lower priority for unrelated art."""
    if token[:2] != ("idle-render", ("idle", 0)):
        return -1.
    return _breath_span(token[2], token[3])


def idle_arc(age: float, start: float, rise: float, hold: float, fall: float) -> float:
    elapsed = age - start
    amount = max(0., min(1., elapsed / rise, (rise + hold + fall - elapsed) / fall))
    return amount * amount * (3. - 2. * amount)


def _extra_blink(now, period):
    # Reuse a nearby natural blink without changing the pet's own clock.
    return blink_phase(now, period, True) > .4 and blink_phase(now+.86, period, True) >= .86


@dataclass(frozen=True)
class CrownGlance:
    """One look up at the orange, then a small dip into the usual pose."""

    started_at: float
    extra_blink: bool

    @classmethod
    def start(cls, now, period):
        return cls(now, _extra_blink(now, period))

    def look_y(self, now):
        age = now-self.started_at
        if age >= .8:
            return 108.
        t = max(0., min(1., (age-.115)/.265))
        up = idle_arc(age, 0., .105, .035, .145)
        dip = idle_arc(age, .22, .145, .095, .33)
        return 60. - 32.*up + 48.*t*t*(3.-2.*t) + 50.*dip

    def closure(self, now):
        age = now-self.started_at
        if not self.extra_blink or age >= .61:
            return 0.
        return idle_arc(age, .19, .099, .128, .19)


@dataclass(frozen=True)
class PouchHover:
    """One glance at the fish, distinct from a feeding invitation."""

    started_at: float
    extra_blink: bool
    left_at: float | None = None

    @classmethod
    def start(cls, now, period):
        return cls(now, _extra_blink(now, period))

    def active(self, now):
        if self.left_at is not None:
            return now-self.left_at < .21
        return 0 <= now-self.started_at < 1.08

    def _lift(self, now):
        return idle_arc(now-self.started_at, .29, .21, .21, .37)

    def leave(self, now, motion):
        if not self.active(now):
            return None
        if self.left_at is not None:
            return self
        # The regular tracker still aims down at the fish while the
        # animation looks up. Do not reveal that old aim on the way out.
        motion.retain_gaze(1.-self._lift(now))
        return replace(self, left_at=now)

    @staticmethod
    def _fade(elapsed, duration):
        t = max(0., min(1., 1.-elapsed/duration))
        return t*t*(3.-2.*t)

    def sample(self, pose, now, eyes, blink):
        # If the pointer moves away, only unwind the part already shown.
        # A delayed blink or look back must not follow the pointer elsewhere.
        if not self.active(now):
            return pose, eyes, blink
        at = now if self.left_at is None else self.left_at
        age = at-self.started_at
        elapsed = 0. if self.left_at is None else now-self.left_at
        fade = self._fade(elapsed, .21)
        down = idle_arc(age, 0., .23, .08, .32)*fade
        lift = self._lift(at)
        tracking = 1.-lift if self.left_at is None else 1.
        swing = (1.78*idle_arc(age, .03, .155, .01, .205)
                 - .82*idle_arc(age, .305, .18, .02, .20)
                 + .27*idle_arc(age, .59, .155, 0., .19))*fade
        if self.extra_blink:
            closing = idle_arc(age, .245, .085, .06, .105)
            blink = max(blink, closing*self._fade(elapsed, .15))
        x, y = eyes or (0., 0.)
        gaze = (x*tracking-.5*down*(1.-lift), y*tracking)
        return (replace(pose, head_x=pose.head_x*tracking-2.55*down,
                        head_y=pose.head_y*tracking+3.5*down-.8*lift*fade, pouch_sway=swing),
                gaze, blink)


def mirror_nod(pose: AmbientPose, age: float, blink: float) -> tuple[AmbientPose, float]:
    """Dip the already turned head, keeping the live gaze and planted feet."""
    dip = idle_arc(age, .08, .26, .07, .34)
    lift = idle_arc(age, 0., .10, 0., .13) + .55 * idle_arc(age, .59, .16, 0., .15)
    closure = max(blink, idle_arc(age, .20, .095, .12, .12))
    return replace(pose, head_x=pose.head_x * (1 - .10*dip),
                   head_y=pose.head_y + 6.3*dip - .85*lift), closure


def glance_at_pouch(pose: AmbientPose, age: float, eyes, blink: float):
    """Look down at the pouch, then back at the person before raising a paw."""
    down = idle_arc(age, 0., .39, .20, .46)
    back = idle_arc(age, .81, .29, .22, .32)
    x, y = eyes or (0., 0.)
    glance = (x*back - 2.3*down, y*back + 3.*down)
    return (replace(pose, head_x=pose.head_x*back - 4.3*down,
                    head_y=pose.head_y*back + 6.4*down - .8*back),
            glance, max(blink, idle_arc(age, .82, .08, .05, .12)))


@dataclass(frozen=True)
class PoseTrack:
    clip: str
    first: int
    last: int
    duration: float

    def index(self, age: float) -> int:
        progress = min(1.0, max(0.0, age / self.duration))
        return round(self.first + (self.last - self.first) * progress)


@dataclass
class CupLift:
    stow: GestureExit
    lift_age: float = 0.0
    tuck: float = 0.42
    first_paint: bool = True


def head_landmark(image: Image.Image) -> tuple[float, float, float, float]:
    small = image.resize((96, 104), Image.Resampling.BILINEAR)
    r, g, b, alpha = small.split()
    mask = ImageChops.multiply(ImageChops.subtract(r, g).point(HEAD_RED),
                               ImageChops.subtract(g, b).point(HEAD_GOLD))
    mask = ImageChops.multiply(mask, alpha).crop((0, 15, 96, 66))
    # Flood-fill horizontal runs. Adjacent rows must share a column, so
    # diagonal contacts stay separate. Scan order breaks equal-area ties.
    pixels = mask.tobytes()
    width, height = mask.size
    rows = [[match.span() for match in HEAD_RUN.finditer(pixels[i:i+width])]
            for i in range(0, len(pixels), width)]
    best_area, best = 0, (30, 10, 66, 50)
    for y, row in enumerate(rows):
        while row:
            pending = [(y, *row.pop(0))]
            area = 0
            left, top, right, bottom = width, height, 0, 0
            while pending:
                j, start, stop = pending.pop()
                area += stop-start
                left, right = min(left, start), max(right, stop)
                top, bottom = min(top, j), max(bottom, j+1)
                for neighbour in (j-1, j+1):
                    if not 0 <= neighbour < height:
                        continue
                    spans = rows[neighbour]
                    for span in spans.copy():
                        if span[0] >= stop:
                            break
                        if span[1] > start:
                            spans.remove(span)
                            pending.append((neighbour, *span))
            if area > best_area:
                best_area, best = area, (left, top, right, bottom)
    left, top, right, bottom = best
    return left + right, top + bottom + 30, (right - left) * 2, (bottom - top) * 2


def _head_mesh(source, destination, floor, scale):
    cx, cy, width, height = source
    tx, ty, target_width, target_height = destination
    dx, dy = max(-18, min(18, tx - cx)), max(-15, min(15, ty - cy))
    tx, ty = cx + dx, cy + dy
    sx = max(0.85, min(1.18, target_width / width))
    sy = max(0.85, min(1.18, target_height / height))

    def point(x: float, y: float) -> tuple[float, float]:
        influence = max(0.0, min(1.0, (floor - y) / 45))
        return (x + ((x - tx) / sx + cx - x) * influence,
                y + ((y - ty) / sy + cy - y) * influence)

    mesh = []
    for top, bottom in zip((0, 55, 105, 125, 150), (55, 105, 125, 150, 208)):
        if top >= floor:
            break
        quad = (*point(0, top), *point(0, bottom), *point(192, bottom), *point(192, top))
        mesh.append(((0, top, 192, bottom), quad))
    if scale != 1:
        mesh = [(tuple(v * scale for v in box), tuple(v * scale for v in quad)) for box, quad in mesh]
    return mesh


def warp_head(image: Image.Image, source: tuple, destination: tuple, floor: float = 150,
              *, smooth_edges: bool = False) -> Image.Image:
    mesh = _head_mesh(source, destination, floor, image.width // 192)
    result = image.copy()
    if mesh:
        size = (image.width, mesh[-1][0][3])
        head = transform_sprite(image, size, Image.Transform.MESH, mesh, smooth_edges=smooth_edges)
        result.paste(head, (0, 0))
    return result


def transform_pose(image: Image.Image, size: tuple[int, int], matrix: tuple) -> Image.Image:
    """Omit empty trailing bands without moving the bicubic sampling origin."""
    a, b, c, d, e, f = matrix
    bounds = image.getbbox() if image.mode == "RGBA" and not b and not d and a > 0 and e > 0 else None
    if bounds:
        # Include the two-pixel sampling radius in source coordinates. Keep
        # the full input and original matrix so rounding at edges is identical.
        width = min(size[0], ceil((bounds[2]+2-c)/a))
        height = min(size[1], ceil((bounds[3]+2-f)/e))
        if width > 0 and height > 0 and width*height < .9*size[0]*size[1]:
            region = image.convert("RGBa").transform(
                (width, height), Image.Transform.AFFINE, matrix, resample=Image.Resampling.BICUBIC)
            result = Image.new("RGBA", size)
            result.paste(region.convert("RGBA"))
            result.info = image.info.copy()
            return result
    return image.convert("RGBa").transform(
        size, Image.Transform.AFFINE, matrix, resample=Image.Resampling.BICUBIC).convert("RGBA")


def _gaze_band(pixels, width, mesh):
    """Rasterize whole mesh cells using their original source coordinates."""
    top = mesh[0][0][1]
    height = mesh[-1][0][3]-top
    # Do not recompute a quad from a crop. Its sampling origin, size and
    # neighbours must be identical to the single-pass head warp.
    local = [((x, y-top, right, bottom-top), quad) for (x, y, right, bottom), quad in mesh]
    return pixels.transform((width, height), Image.Transform.MESH, local,
                            resample=Image.Resampling.BICUBIC).convert("RGBA")


def _assemble_gaze(image, pixels, width, lower, upper_job):
    """Combine the two independently rendered bands before the body transform."""
    bottom = _gaze_band(pixels, width, lower)
    top = upper_job.result()
    image = image.copy()
    image.paste(top)
    image.paste(bottom, (0, top.height))
    if width < image.width:
        image.paste((0, 0, 0, 0), (width, 0, image.width, top.height+bottom.height))
    return image


def _detail_gaze(make_head, matrix):
    image = make_head()
    return transform_pose(image, image.size, matrix)


def _submit_gaze(pool, image, head, matrix):
    mesh = _head_mesh((96, 75, 100, 90), head, 125, 2)
    bounds = image.getbbox()
    # Pure translation, tapered to zero at the neck. Clip only the empty
    # trailing columns beyond the full bicubic sampling radius.
    dx = max(0., head[0]-96)
    width = min(image.width, ceil(bounds[2]+2*dx+3)) if bounds else image.width
    pixels = image.convert("RGBa")
    # Enqueue the independent work first. No worker submits another job.
    upper = pool.submit(_gaze_band, pixels, width, mesh[:1])
    make_head = partial(_assemble_gaze, image, pixels, width, mesh[1:], upper)
    return pool.submit(_detail_gaze, make_head, matrix)


def apply_foot_mesh(rendered: Image.Image, mesh: list) -> None:
    # Destination boxes are relative to the feet. Source quads use full sprite
    # coordinates so bicubic sampling can reach beyond the waist at the seam.
    band = rendered.convert("RGBa").transform(
        (rendered.width, rendered.height - 158), Image.Transform.MESH, mesh,
        resample=Image.Resampling.BICUBIC)
    rendered.paste(band.convert("RGBA"), (0, 158))


def shift_idle_eyes(image: Image.Image, dx: float, dy: float, *, waiting: bool = False) -> Image.Image:
    """Move only the original eye patches; keep the head and torso pixels intact."""
    if abs(dx) + abs(dy) < 0.035:
        return image
    output = image.copy()
    eyes = ((64, 44), (100, 41)) if waiting else ((62, 46), (99, 46))
    for left, top in eyes:
        box = (left, top, left + 28, top + 24)
        scale = image.width // 192
        box = tuple(v * scale for v in box)
        patch = image.crop(box).convert("RGBa")
        mesh = []
        def point(x, y):
            # Translate the pupil together. Only the surrounding patch tapers back into the face.
            return (x - dx, y - dy) if 0 < x < 28 and 0 < y < 24 else (x, y)
        for x, right in ((0, 7), (7, 21), (21, 28)):
            for y, bottom in ((0, 6), (6, 17), (17, 24)):
                mesh.append(((x, y, right, bottom), (*point(x, y), *point(x, bottom),
                                                    *point(right, bottom), *point(right, y))))
        if scale != 1:
            mesh = [(tuple(v * scale for v in rect), tuple(v * scale for v in quad)) for rect, quad in mesh]
        moved = patch.transform(patch.size, Image.Transform.MESH, mesh,
                                resample=Image.Resampling.BICUBIC).convert("RGBA")
        moved.putalpha(image.getchannel("A").crop(box))
        output.paste(moved, box[:2])
    return output


def with_eyelids(base: Image.Image, blink: Image.Image) -> Image.Image:
    """Apply just the eye band. Blink frames also change the ear silhouette."""
    scale = base.width // 192
    box = tuple(v*scale for v in (66, 49, 125, 68))
    patch = blink.crop(box)
    token = blink.info.get("lulu_frame")
    if scale == 2 and token in (("idle-blink", 7), ("idle-blink", 8)):
        # These two 384x416 atlas cells retain a broken strip of eye white
        # above the closed lids. Continue the adjacent fur shading up to,
        # but not over, the last slit (7) or either lower lid arc (8).
        bottom = 116 if token[1] == 7 else 121
        for left, right, inner, outer in ((134, 156, 134, 156), (218, 242, 222, 239)):
            width = right-left
            shade = Image.new("RGBA", (width, 2))
            shade.paste(blink.crop((left, 112, right, 113)))
            # Both corners of the right lid already curve up at row 121.
            lower = blink.crop((inner, 121, outer, 122))
            shade.paste(lower.resize((width, 1), Image.Resampling.BILINEAR), (0, 1))
            band = shade.resize((width, 9), Image.Resampling.BILINEAR)
            patch.paste(band.crop((0, 0, width, bottom-113)), (left-box[0], 113-box[1]))
    patch.putalpha(base.crop(box).getchannel("A"))
    image = base.copy()
    image.paste(patch, box[:2])
    return image


def sway_accessory(image: Image.Image, amount: float, *, standing=False) -> Image.Image:
    if abs(amount) < .01:
        return image
    amount = max(-1.8, min(1.8, amount))
    # The standing fish touches the wrist and a cutout in the shorts.
    # Move its eyes together and pin the lower left edge at the cutout.
    scale = image.width // 192
    if standing:
        rect = (48, 128, 88, 164)
        columns, rows = (0, 5, 10, 28, 40), (0, 10, 23, 28, 36)
    else:
        rect = (20, 122, 92, 170)
        columns, rows = range(0, 73, 18), range(0, 49, 12)
    box = tuple(i*scale for i in rect)
    patch = image.crop(box)
    mesh = []

    def point(x, y):
        if standing:
            envelope = float(0 < x < 40 and 0 < y < 36)
            if x == 5:
                envelope *= .35 if y < 28 else 0.
            elif y == 28:
                envelope *= .70
        else:
            envelope = sin(pi*x/72)*sin(pi*y/48)
        return (x-amount*envelope)*scale, y*scale

    for left, right in zip(columns, columns[1:]):
        for top, bottom in zip(rows, rows[1:]):
            rect = left*scale, top*scale, right*scale, bottom*scale
            mesh.append((rect, (*point(left, top), *point(left, bottom), *point(right, bottom), *point(right, top))))
    patch = patch.convert('RGBa').transform(patch.size, Image.Transform.MESH, mesh,
                                           resample=Image.Resampling.BICUBIC).convert('RGBA')
    output = image.copy()
    output.paste(patch, box[:2])
    return output


class SpriteAnimator:
    def __init__(self, paths: dict[str, list[Path]], now: float, *, smooth_edges: bool = False) -> None:
        self._warp_head = partial(warp_head, smooth_edges=smooth_edges)
        self._smooth_edges = smooth_edges
        self.images: dict[tuple[str, int], Image.Image] = {}
        self.props: list[Image.Image] = []
        for clip, files in paths.items():
            for index, path in enumerate(files):
                with Image.open(path) as image:
                    if clip == "props":
                        self.props.append(image.convert("RGBA"))
                    else:
                        self.images[clip, index] = image.convert("RGBA")
        self.origin = now
        self.landmarks = {key: head_landmark(image) for key, image in self.images.items()}
        self.changed_at = now
        self.last_time = now
        self.target: tuple[str, int] | None = None
        self.mixed: Image.Image | None = None
        self.previous: Image.Image | None = None
        self.mood_join = None
        self.duration = 0.12
        self.alpha: Image.Image | None = None
        self.pose_worker_failed = False
        self.current_landmark: tuple | None = None
        self.previous_landmark: tuple | None = None
        self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
        asset_root=next(iter(paths.values()))[0].parent.parent
        self.clips=ClipLibrary(asset_root/"clips")
        self.daily_detail = {}
        for group, files in paths.items():
            for index, path in enumerate(files):
                detail = asset_root / "daily-detail" / (group + "-" + path.name)
                if detail.is_file():
                    with Image.open(detail) as source:
                        self.daily_detail[group, index] = source.convert("RGBA")
        self.waiting_arm = None
        waiting = self.daily_detail.get(("waiting", 0))
        standing = self.images.get(("waiting", 0))
        if (waiting is not None and waiting.size == (384, 416)
                and standing is not None and standing.size == (192, 208)):
            self.waiting_arm = WaitingArm(standing, waiting)
            self.daily_detail["waiting", 0] = self.waiting_arm.apply(waiting)
        for index in (1, 2, 4):
            key = "waiting", index
            if key in self.daily_detail:
                self.daily_detail[key] = folded_paws(self.images[key], self.daily_detail[key])
        self.detail_by_image = {
            id(self.images[key]): detail for key, detail in self.daily_detail.items()
        }
        self.use_detail = False
        self.stretch_detail: bool | None = None
        self.nuzzle_clips = ClipLibrary(asset_root/"clips", cache_limit=2, compact=True)
        self.gait = GaitPlayer(asset_root/"clips")
        self.loaded_gait = GaitPlayer(asset_root/"clips","loaded")
        self.recovery_clips = ClipLibrary(asset_root/"clips",cache_limit=2,compact=True)
        self.recovery_token = None
        self.last_action="none"
        self.expression_join = None
        self.expression_started_at = now
        self.last_pet_age=0.0
        self.pet_release_from=0.0
        self.brush_exit_from = None
        self.brush_resume_from = None
        self.last_carry_age=0.0
        self.deliver_from=0.0
        self.finishing_fetch=False
        self.raw_dense=False
        self.idle_cache = OrderedDict()
        self._last_look = self._parked_look = None
        self.dense_token = None
        self.live_film_token = None
        self.last_dense_pose = None
        self.last_sleep_age = 0.0
        self.wake_reverse = None
        self.wake_breath = None
        self.wake_from = 1.5
        self.last_highfive_age = 0.0
        self.contact_from = None
        self.nest_active = False
        self.sleep_family = "sleep"
        self.wake_family = "sleep"
        self.sleep_enter_seconds = 1.5
        self.nest_wake_first = 0
        self.lift_bridge = None
        self.nest_lift_with_bedding = False
        self.cup_lift = None
        self.carried_pose = None
        self.last_lift_age = 0.0
        self.land_partial = None
        self.setdown = None
        self.regrip = None
        self.last_lift_motion = MotionStyle()
        self.airborne_setdown = False
        self.exit_segments = []
        self.gesture_exit = None
        self.happy_return = None
        self.lift_pose_ready_at = 0.0
        self.exit_started_at = 0.0
        self.exit_finishes_at = 0.0
        self.exit_endpoint_at = None
        self.dance_exit = None
        self.dance_endpoint_drawn = False
        self.queued_tap_release = False
        self.dance_skip_land = False

    def begin_happy_return(self, now, previous_image):
        returning = self._happy_return_track(now, previous_image)
        if returning is not None:
            self.happy_return = returning

    def _happy_return_track(self, now, previous_image):
        token = self.dense_token
        if self.last_action != "expression-happy" or not token or token[0] != "expression-happy":
            return
        for chunk in range(3):
            name = f"happy-idle-return-{chunk}"
            spec = self.clips.specs.get(name, {})
            if not spec:
                continue
            bank = token[1] - spec["first_happy_frame"]
            start = bank * 8
            if 0 <= start < self.clips.count(name):
                return GestureExit(now, 7 / self.clips.fps,
                                   ((name, start, start + 7),), previous_image, token)

    def _is_raw_pose(self, image):
        return (self.raw_dense and self.dense_token is not None and image is not None
                and image.info.get("lulu_frame") == self.dense_token)

    def finish_reaction_before(self, upcoming, now, previous_image, *, going_to_nest=False):
        if self.dance_exit is not None:
            self.queued_tap_release = False
            if self.exit_segments:
                if not self.dance_endpoint_drawn or now < self.exit_finishes_at - 1e-7:
                    # A late paint can reach the end after the planned time.
                    # Protect both the neutral pose and the next action's first pose.
                    return max(self.exit_finishes_at, now + 1 / 60)
                self.exit_segments = []
                self.exit_finishes_at = now
                self.dance_exit = None
                self.last_action = "none"
                self.queued_tap_release = upcoming == "release"
                self.dance_skip_land = upcoming == "land"
                if upcoming == "lift":
                    self.lift_pose_ready_at = now
                return now
            self.dance_exit = None
        if (upcoming.startswith("ground-gift-")
                or upcoming.startswith(("ground-", "recovery-")) and not self.exit_segments):
            # Some game phases already own a live prop and advance with its physics.
            self.exit_segments = []
            self.exit_endpoint_at = None
        elif self.exit_segments:
            return max(self.exit_finishes_at, now + 1 / self.clips.fps)
        elif self.exit_endpoint_at is not None:
            next_frame = self.exit_endpoint_at + 1 / self.clips.fps
            if now < next_frame - 1e-7:
                return next_frame
            self.exit_endpoint_at = None
            if upcoming == "lift":
                self.lift_pose_ready_at = now
            return now
        if (upcoming == "brush" and self.last_action == "brush-exit" and self.dense_token
                and self.dense_token[0] in BRUSH_POSE_CLIPS):
            self.gesture_exit = None
            return None
        if self.gesture_exit is not None:
            if upcoming == "lift" and (self.last_action == "highfive" or self.last_action in PAW_EXIT_CLIPS):
                cap = .18 if self.last_action == "highfive" else IDLE_PAW_DRAG_EXIT_LIMIT
                if self.gesture_exit.end - now > cap:
                    shorter = gesture_exit(self.clips, self.last_action, self.dense_token,
                                            upcoming, now, previous_image)
                    if shorter is not None:
                        # A drag can shorten the release begun on mouse-down.
                        # Its new first pose is the one currently on screen.
                        shorter.first_raw = self._is_raw_pose(previous_image)
                        self.gesture_exit = shorter
            if now < self.gesture_exit.end:
                return self.gesture_exit.end
            if self.gesture_exit.endpoint_at is None:
                self.gesture_exit.endpoint_at=now
            # Allow the next regular drag frame to take over even if it
            # arrives slightly early. A same-tick redraw still sees rest.
            hold = .5 if upcoming == "lift" and self.last_action in PAW_EXIT_CLIPS else 1.
            next_frame = self.gesture_exit.endpoint_at + hold/self.clips.fps
            if now<next_frame-1e-7:
                return next_frame
            self.gesture_exit=None
            if upcoming=="lift":
                # The HWND moved as soon as the mouse crossed the drag threshold.
                # Start the visual lift clock only when the outgoing pose has landed.
                self.lift_pose_ready_at=now
            # The prior gesture reached its own endpoint. Do not schedule its
            # tail again when the same tick presents the requested action.
            self.last_action="none"
            return now
        if not self.exit_segments:
            if upcoming == "none" and not going_to_nest and self.happy_return is not None:
                return None
            if upcoming not in {"none", "fetch_run"} and not upcoming.startswith(("ground-", "recovery-")):
                until = self.gait.begin_settle(now)
                if until is not None:
                    return until
            if (going_to_nest
                    or upcoming != "none" and not upcoming.startswith(("expression-", "ground-", "recovery-"))):
                self.gesture_exit = self._happy_return_track(now, previous_image)
                token = self.dense_token
                if self.happy_return is not None and token and token[0].startswith("happy-idle-return-"):
                    name, index = token
                    end = index // 8 * 8 + 7
                    if end > index:
                        self.gesture_exit = GestureExit(now, (end - index) / self.clips.fps,
                                                        ((name, index, end),), previous_image, token)
                    self.happy_return = None
            if self.gesture_exit is None:
                self.gesture_exit = gesture_exit(self.clips, self.last_action, self.live_film_token or self.dense_token,
                                                 upcoming, now, previous_image)
            if self.gesture_exit is not None:
                self.gesture_exit.first_raw = self._is_raw_pose(previous_image)
        return self.gesture_exit.end if self.gesture_exit else None

    def discard_cancelled_pose(self, now):
        """A paused window cannot play the outgoing game's or brush's exit."""
        self.exit_segments.clear()
        self.exit_endpoint_at = None
        self.exit_finishes_at = now
        self.gesture_exit = self.happy_return = self.dance_exit = None
        self.last_action = "none"
        self.dense_token = self.live_film_token = self.recovery_token = None
        self.stretch_detail = None
        self._last_look = self._parked_look = None
        self.last_dense_pose = self.mixed = self.previous = None
        self.target = self.current_landmark = self.previous_landmark = None
        self.mood_join = self.expression_join = None
        self.brush_exit_from = self.brush_resume_from = None

    def resume_roll(self, now):
        """A lost grab restores the displayed roll, including its paw pose."""
        token = self.exit_segments[0] if self.exit_segments else self.dense_token
        if token and token[0].startswith("ground-roll-"):
            self.exit_segments.clear()
            self.exit_endpoint_at = None
            self.exit_finishes_at = now

    def finish_ground(self, now):
        token = self.dense_token
        if (not token or self.exit_segments or self.gesture_exit is not None
                or self.last_action in {"recovery-ready", "recovery-tracking"}):
            return
        name, index = token
        # A shared rest-stretch atlas can also be a short paw release.
        # Its next render chooses that exit from the live pose. Starting a
        # ground track as well would leave each waiting for the other.
        if name == PAW_EXIT_CLIPS.get(self.last_action):
            return
        segments = []
        if name.startswith("ground-gift-"):
            segments = [(name, start, end) for start, end in gift_cancel_segments(index)]
        elif name.startswith(("ground-roll-", "ground-pass-")):
            prefix, phase = name.rsplit("-", 1)

            def end(clip):
                return self.clips.count(clip) - 1

            if phase in {"look", "reach"}:
                segments = [(name, index, 0)]
                if phase == "reach":
                    segments.append((prefix + "-look", end(prefix + "-look"), 0))
            elif phase in {"push", "rise", "retire", "stow"}:
                segments = [(name, index, end(name))]
                if phase == "push":
                    segments.append((prefix + "-rise", 0, end(prefix + "-rise")))
                if prefix.startswith("ground-pass-") and phase in {"push", "rise"}:
                    segments.append((prefix + "-retire", 0, end(prefix + "-retire")))
            elif phase == "wait":
                anchor = end(name) if index > end(name) / 2 else 0
                segments = [(name, index, anchor), (prefix + "-retire", 0, end(prefix + "-retire"))]
            else:
                segments = [(name, index, end(name)), (prefix + "-stow", 0, end(prefix + "-stow"))]
        elif name.startswith("ground-"):
            prefix, phase = name.rsplit("-", 1)
            if phase == "steady":
                segments = [(name, index, self.clips.count(name) - 1),
                            (prefix + "-reach", 23, 0),
                            (prefix + "-look", 17, 0)]
            elif phase in {"rise", "stow"}:
                segments = [(name, index, self.clips.count(name) - 1)]
            else:
                segments = [(name, index, 0)]
                if phase == "push":
                    segments.append((prefix + "-reach", 23, 0))
                if phase in {"push", "reach"}:
                    segments.append((prefix + "-look", 17, 0))
        elif name == "pickup":
            segments = [(name, index, 0)]
        elif name == "act-invite_play":
            last = self.clips.count(name) - 1
            segments = [(name, index, 0 if index < last / 2 else last)]
        elif name.startswith("dance-") and name != SETTLE_CLIP:
            if self.dance_exit is not None and self.exit_segments:
                return
            end = dance_release_frame(name, index, self.clips.count(name))
            landing_clip = DanceExit.source_clip(name, index, end)
            slot = settle_slot(landing_clip, end)
            settle_first = slot * SETTLE_FRAMES if slot is not None else None
            if settle_first is not None and self.clips.count(SETTLE_CLIP) < settle_first + SETTLE_FRAMES:
                settle_first = None
            exit_track = DanceExit(name, index, end, settle_first)
            if exit_track.duration > 0:
                self.dance_exit = exit_track
                self.dance_endpoint_drawn = False
                self.queued_tap_release = False
                self.dance_skip_land = False
                self.exit_segments = [(name, index, end)]
                self.exit_started_at = now
                self.exit_finishes_at = now + exit_track.duration + 1 / 60
            return
        elif name in {"balance", "act-balance"}:
            end = dance_release_frame(name, index, self.clips.count(name))
            if index != end:
                segments = [(name, index, end)]
        elif name.startswith("drink-") or name == "story-cup-steady":
            last = self.clips.count(name) - 1
            end = 0 if index < last / 2 else last
            segments = [(name, index, end), ("rest-cup-close", 0, self.clips.count("rest-cup-close") - 1)]
        elif name == "rest-cup-hold":
            segments = [("rest-cup-close", 0, self.clips.count("rest-cup-close") - 1)]
        elif name == "rest-cup-enter":
            segments = [(name, index, 0)]
        elif name == "feed-open" and index > 0:
            segments = [(name, index, 0)]
        elif name == "look-far":
            last = self.clips.count(name) - 1
            segments = [(name, index, 0 if index < last / 2 else last)]
        elif name == "recovery-offer":
            segments = recovery_offer_segments(self.clips, index)
        elif name in {"recovery-release", "recovery-game-release"}:
            segments = [(name, index, self.clips.count(name) - 1)]
        elif name.startswith("loaded-"):
            if index >= 13:
                phase = (index - 13) % 18
                cells = range(index, 12 + phase, -18)
                segments = [(name, cell, cell) for cell in cells]
                segments.append((name, 12, 0))
            else:
                segments = [(name, index, 0)]
            if self.clips.count("recovery-release"):
                segments.append(("recovery-release", 0, self.clips.count("recovery-release") - 1))
        elif name.startswith("rest-"):
            last = self.clips.count(name) - 1
            segments = [(name, index, 0 if name != "rest-cup-close" and index < last / 3 else last)]
        elif name == "cuddle-join":
            start_pose=index//4
            segments=[(name,index,start_pose*4),("touch-relax-enter",start_pose,0)]
        elif name == "touch-relax-enter":
            segments = [(name, index, 0)]
        elif name == "touch-relax-hold":
            segments = [("touch-relax-exit", 0, self.clips.count("touch-relax-exit") - 1)]
        elif name == "touch-nuzzle" and self.last_action == "work_cuddle" and index < self.clips.count(name) // 3:
            segments = [(name, index, 0), ("touch-relax-exit", 0, self.clips.count("touch-relax-exit") - 1)]
        elif name.startswith("touch-"):
            segments = [(name, index, self.clips.count(name) - 1)]
        elif name in {"carry", "deliver"}:
            segments = [(name, index, self.clips.count(name) - 1)]
            if name == "carry":
                segments.append(("deliver", 0, self.clips.count("deliver") - 1))
            segments.append(("fetch-end", 0, self.clips.count("fetch-end") - 1))
        if segments:
            self.dance_exit = None
            self.exit_endpoint_at = None
            self.exit_segments = segments
            self.exit_started_at = now
            distance = sum(abs(end-start) for _, start, end in segments)
            if name.startswith("ground-gift-"):
                frames = sum(max(1, abs(end - start)) for _, start, end in segments)
                self.exit_finishes_at = now + max(1, frames) / self.clips.fps
            else:
                self.exit_finishes_at = now + max(.16, min(.85, distance/60))

    def _exit_frame(self, now):
        if not self.exit_segments:
            return None
        if self.dance_exit is not None:
            age = now - self.exit_started_at
            name, index = self.dance_exit.pose(age)
            frame = self.clips.frame(name, index / self.clips.fps)
            if frame is not None and not self.dance_endpoint_drawn and age >= self.dance_exit.duration - 1e-7:
                self.dance_endpoint_drawn = True
                self.exit_finishes_at = max(self.exit_finishes_at, now + 1 / 60)
            return frame
        t = max(0, (now - self.exit_started_at) / max(0.001, self.exit_finishes_at - self.exit_started_at))
        if t >= 1:
            name, _, end = self.exit_segments[-1]
            self.exit_segments = []
            self.exit_endpoint_at = now
            return self.clips.frame(name, end / self.clips.fps)
        lengths = [max(1, abs(end - start)) for _, start, end in self.exit_segments]
        position = t * sum(lengths)
        for (name, start, end), length in zip(self.exit_segments, lengths):
            if position <= length:
                index = round(start + (end - start) * position / length)
                return self.clips.frame(name, index / 30)
            position -= length
        return None

    def prepare_nest_exit(self, now):
        token = self.dense_token
        if token is None or token[0] not in {"nest-settle", "nest-doze"}:
            return 0
        name, index = token
        last = self.clips.count(name) - 1
        # Only the doze clip starts and ends at the same sleeping pose.
        end = 0 if name == "nest-doze" and index < last / 2 else last
        self.nest_wake_first = 0
        alert = self.clips.specs.get(name, {}).get("alert", (13, 33, 27) if name == "nest-settle" else ())
        limit = .24
        if alert and alert[0] <= index <= alert[1]:
            end = alert[2]
            self.nest_wake_first = self.clips.specs.get("nest-wake", {}).get("alert_frame", 7)
            limit = .14
        duration = min(limit, max(1 / self.clips.fps, abs(end - index) / self.clips.fps))
        self.exit_endpoint_at = None
        self.exit_segments = [(name, index, end)]
        self.exit_started_at = now
        self.exit_finishes_at = now + duration
        return duration

    def _nest_lift_segments(self):
        name, index = self.lift_bridge
        settle = self.clips.specs.get("nest-settle", {})
        _, last_open, seated = settle.get("alert", (13, 33, 27))
        wake = self.clips.specs.get("nest-wake", {})
        alert = wake.get("alert_frame", 7)
        standing = wake.get("airborne_standing_frame", self.clips.count("nest-wake") - 1)
        seated_at = self.clips.count("nest-enter") - 1
        stand_from_seat = ("nest-enter", seated_at, 0, 5)
        settle_to_seat = ("nest-settle", seated, 0, 2)
        if name == "nest-enter":
            return ((name, index, 0, max(2, (index + 1) // 2)),)
        if name == "nest-settle" and index < last_open + 9:
            # The first blink can open back up along the same seated motion.
            return ((name, index, 0, max(1, min(4, round(index / 10)))), stand_from_seat)
        if name == "nest-wake" and index >= standing:
            return ((name, index, self.clips.count(name) - 1, 4),)
        if name == "nest-wake":
            # A lift supersedes the grounded weight shift from the pose on screen.
            return ((name, index, alert, 2), settle_to_seat, stand_from_seat)
        # Once the eyes are closed and the bag is gathered, first finish the
        # seated motion, then open the eyes without visiting the braced poses.
        last = self.clips.count(name) - 1
        end = index if name == "nest-loop" else 0 if name == "nest-doze" and index < last / 2 else last
        settle_frames, eye_frames = (3, 2) if name == "nest-settle" else (1, 3)
        stand_frames = max(5, seated_at // 2) if self.nest_lift_with_bedding else 4
        return ((name, index, end, settle_frames), ("nest-wake", min(2, alert), alert, eye_frames),
                ("nest-settle", seated, seated, 1), ("nest-enter", seated_at, 0, stand_frames))

    def _bridge_duration(self):
        if self.lift_bridge is None:
            return 0.0
        name,index=self.lift_bridge
        if name=="sleep-enter":
            return max(.10,index/36)
        if name=="sleep-loop":
            return .88
        if name=="wake":
            end=37 if index<=31 else self.clips.count("wake")-1
            return max(.10,(end-index)/44)
        if name.startswith("nest-"):
            return sum(segment[3] for segment in self._nest_lift_segments()) / self.clips.fps
        return .4

    def begin_cup_lift(self, now: float) -> bool:
        token = self.dense_token
        if self.cup_lift is None:
            if not token or token[0] not in CUP_LIFT_CLIPS:
                return False
            self.finish_ground(now)
            if not self.exit_segments:
                return False
            # Take the actual visible pose, including the hold's current leaf
            # angle, then follow its existing single-pose stow artwork.
            segments = ((token[0], token[1], token[1]), *self.exit_segments)
            distance = sum(abs(end - first) for _, first, end in segments)
            stow = GestureExit(now, min(.32, max(.12, distance / 110)), segments, None, token)
            self.cup_lift = CupLift(stow)
        else:
            self.cup_lift.tuck = max(.42, self.cup_lift.tuck)
        self.exit_segments = []
        self.exit_endpoint_at = None
        self.exit_finishes_at = now
        self.gesture_exit = self.lift_bridge = self.carried_pose = None
        self.lift_pose_ready_at = 0.0
        return True

    def _cup_lift_frame(self, action, now, age, dt):
        cup = self.cup_lift
        stow = cup.stow
        if cup.first_paint:
            cup.first_paint = False
            stow.start = now
        elapsed = max(0.0, now - stow.start)
        dt = min(dt, elapsed)
        if action == "lift":
            cup.lift_age += min(dt, max(0.0, now - stow.end))
            # The shoes take the load while the arms are still occupied. As
            # the clean lift frames raise the shoes, retire their extra tuck.
            target = max(0.0, 1.0 - cup.lift_age / .26)
            cup.tuck += max(-dt * 7, min(dt * 7, target - cup.tuck))
        else:
            # A release can arrive in the same input tick. Finish stowing
            # while lowering, and never play the cup frames backwards.
            cup.lift_age = max(0.0, cup.lift_age - dt * 2)
            cup.tuck = max(0.0, cup.tuck - dt * 5.5)
        self.last_action = action
        if now < stow.end:
            self.last_lift_age = 0.0
            return stow.frame(self.clips, now)[0]
        if cup.lift_age >= .4:
            loop_seconds = max(1, self.clips.count("lift-loop")) / self.clips.fps
            cup.lift_age = .4 + (cup.lift_age - .4) % loop_seconds
        self.last_lift_age = cup.lift_age
        if action == "lift" and cup.tuck == 0.0 and age >= cup.lift_age:
            self.exit_finishes_at = now - cup.lift_age
            self.cup_lift = None
        if cup.lift_age < .4:
            return self.clips.frame("lift-enter", cup.lift_age)
        return self.clips.frame("lift-loop", cup.lift_age - .4, loop=True)

    def prepare_recovery(self):
        tracks = {}
        for kind in ("pickup","offer"):
            name="recovery-"+kind
            spec=self.recovery_clips.specs.get(name,{})
            points=spec.get("ball_centres",[])
            if len(points)!=spec.get("frames") or self.recovery_clips.frame(name,0) is None:
                return None
            tracks[kind]=points
        tracks["contact"]=self.recovery_clips.specs["recovery-pickup"].get("contact_frame",18)
        return tracks if self.loaded_gait.warm() else None

    def _lift_frame(self, age):
        if self.carried_pose is not None:
            return self.carried_pose
        if self.lift_bridge is not None:
            name, index = self.lift_bridge
            if name.startswith("work-nap-"):
                if age < .4:
                    if name == "work-nap-enter":
                        return self.clips.frame(name,index/30*(1-age/.4))
                    start=index/30 if name=="work-nap-wake" else 0.0
                    return self.clips.frame("work-nap-wake",start+(1.6-start)*age/.4)
                age -= .4
                return (self.clips.frame("lift-enter",age) if age<.4 else
                        self.clips.frame("lift-loop",age-.4,loop=True))
            if name.startswith('sleep-') or name == 'wake':
                duration=self._bridge_duration()
                if age < duration:
                    if name == 'sleep-enter':
                        return self.clips.frame(name, index/30*(1-age/duration))
                    if name == 'wake':
                        clip="rise-to-hand" if index<=31 else "wake"
                        last=self.clips.count(clip)-1
                        return self.clips.frame(clip,(index+(last-index)*age/duration)/30)
                    if age < .08:
                        # Preserve the displayed closed-eyed seat before opening
                        # the eyes in the authored rise. There is one exposure
                        # throughout this grip handoff.
                        return self.clips.frame(name,index/30)
                    return self.clips.frame("rise-to-hand",(age-.08)/(duration-.08)*37/30)
                age -= duration
                return (self.clips.frame('lift-enter', age) if age < .4 else
                        self.clips.frame('lift-loop', age-.4, loop=True))
            fps = self.clips.fps
            for clip, start, end, frames in self._nest_lift_segments():
                duration = frames / fps
                if age + 1e-7 < duration:
                    sample = min(frames - 1, max(0, int(age * fps + 1e-6)))
                    progress = sample / max(1, frames - 1)
                    return self.clips.frame(clip, round(start + (end - start) * progress) / fps)
                age = max(0, age - duration)
        return (self.clips.frame("lift-enter", age) if age < 0.4 else
                self.clips.frame("lift-loop", age - 0.4, loop=True))

    def _sleep_frame(self, age: float) -> Image.Image | None:
        if self.sleep_family == "nest" and age >= self.sleep_enter_seconds:
            elapsed = age - self.sleep_enter_seconds
            settle = self.clips.count("nest-settle") / self.clips.fps or 3
            if elapsed < settle:
                return self.clips.frame("nest-settle", elapsed)
            period = getattr(self, "doze_period", 45)
            if period is not None and not getattr(self, "calm_sleep", False):
                cycle = (elapsed - settle) % period
                start = period * 0.55
                if start <= cycle < start + 1.8:
                    return self.clips.frame("nest-doze", cycle - start)
        return (self.clips.frame(self.sleep_family + "-enter", age) if age < self.sleep_enter_seconds else
                self.clips.frame(self.sleep_family + "-loop", age - self.sleep_enter_seconds, loop=True))

    def nest_peek(self, seated: Image.Image, index: int) -> Image.Image:
        if index < 6:
            return seated
        frame = self.clips.frame("nest-peek", (index - 5) / self.clips.fps)
        if frame is None:
            return seated
        # Compose the eye alone over the seated body, including any slight
        # idle breathing present when the control received the knock.
        eye = frame.crop((105, 89, 131, 107))
        mask = Image.new("L", eye.size)
        ImageDraw.Draw(mask).ellipse((1, 1, 24, 16), fill=255)
        result = seated.copy()
        result.paste(eye, (105, 89), mask.filter(ImageFilter.GaussianBlur(1)))
        return result

    def _highfive_frame(self, age: float) -> Image.Image | None:
        if age < 0.8:
            return self.clips.frame("highfive-enter", age)
        if 1.8 <= age < 2.5:
            return self.clips.frame("highfive-look", age - 1.8)
        if age >= HIGHFIVE_LOWER_AT:
            return self.clips.frame("highfive-close", age - HIGHFIVE_LOWER_AT)
        return self.clips.frame("highfive-loop", age - 0.8, loop=True)

    @property
    def touch_visible(self):
        """The last frame can still be exiting while a new reply is queued."""
        token = self.live_film_token or self.dense_token
        return token is not None and token[0] in TOUCH_POSE_CLIPS

    @property
    def brush_visible(self):
        return (self.last_action == "brush" and self.dense_token is not None
                and self.dense_token[0] in BRUSH_POSE_CLIPS
                and self.gesture_exit is None and not self.exit_segments)

    def brush_release_duration(self, token):
        if not token or token[0] not in BRUSH_POSE_CLIPS:
            return DURATIONS[Action.BRUSH_EXIT]
        steps=sum(abs(b-a) for _,a,b in brush_landing_segments(self.clips,token))
        return (steps+1)/self.clips.fps

    def _brush_exit_frame(self, age: float) -> Image.Image | None:
        if self.brush_exit_from is None:
            return self.clips.frame("brush-exit", age) or self.clips.frame("pet-exit", age)
        segments=brush_landing_segments(self.clips,self.brush_exit_from)
        if not segments:return self.clips.frame("brush-exit",age)
        step=max(0,int(age*self.clips.fps+1e-6))
        for name, first, last in segments:
            distance = abs(last - first)
            if step < distance:
                index = first + step * (1 if last >= first else -1)
                return self.clips.frame(name, index / self.clips.fps)
            step -= distance
        name, _, last = segments[-1]
        return self.clips.frame(name, last / self.clips.fps)

    def _brush_frame(self, age: float) -> Image.Image | None:
        enter_seconds = self.clips.count("pet-enter") / self.clips.fps
        if self.brush_resume_from:
            name, index = self.brush_resume_from
            if name == "pet-enter":
                age += index / self.clips.fps
            elif name == "brush-exit":
                last = self.clips.count(name) - 1
                toward_loop = index <= last - index
                steps = index if toward_loop else last - index
                elapsed = max(0, int(age * self.clips.fps + 1e-6))
                if elapsed <= steps:
                    index += -elapsed if toward_loop else elapsed
                    return self.clips.frame(name, index / self.clips.fps)
                age -= (steps + 1) / self.clips.fps
                if toward_loop:
                    join = self.clips.specs[name].get("brush_join", 8)
                    age += enter_seconds + (join + 1) / self.clips.fps
            else:
                age += enter_seconds + index / self.clips.fps
        if age < enter_seconds - 1e-7:
            return self.clips.frame("pet-enter", age)
        return (self.clips.frame("brush", age - enter_seconds, loop=True)
                or self.clips.frame("pet-loop", age - enter_seconds, loop=True))

    def full_stretch_available(self) -> bool:
        # Probe the first real frame once at selection time. The clip
        # library owns page caching, fallback atlases and repair cooldowns.
        name = "rest-stretch"
        return (self.clips.count(name) == round(self.clips.fps*DURATIONS[Action.IDLE_FULL_STRETCH])
                and self.clips.detail_frame((name, 0)) is not None
                and self.clips.frame(name, 0.) is not None)

    def _idle_performance_frame(self, action: str, age: float) -> Image.Image:
        base = self.images["idle", 0]
        if action == Action.IDLE_FULL_STRETCH.value:
            return self.clips.frame("rest-stretch", age) or base
        if action == Action.IDLE_STRETCH.value:
            # Raise and lower both paws along the same short shoulder stretch.
            if age < 1.20:
                frame = PoseTrack("idle-shoulder", 0, 27, .91).index(age)
            else:
                frame = PoseTrack("idle-shoulder", 27, 0, .95).index(age - 1.20)
            return self.clips.frame("idle-shoulder", frame / self.clips.fps) or base
        if action == Action.IDLE_CHEEK.value:
            # Pause with the paw planted on the cheek before lowering it.
            track = (PoseTrack("idle-cheek", 0, 17, .56) if age < .91 else
                     PoseTrack("idle-cheek", 17, 0, .54))
            frame = track.index(age if age < .91 else age - .91)
            return self.clips.frame(track.clip, frame / self.clips.fps) or base
        pose = self._idle_turn(base, action, age)
        if self.use_detail and ("idle", 0) in self.daily_detail:
            pose = pose.copy()
            pose.info["daily_detail"] = self._idle_turn(self.daily_detail["idle", 0], action, age)
        return pose

    def _idle_turn(self, base, action, age):
        # Stay within the existing silhouette below the chin. The cap, face and
        # original eye patches move together while both short paws stay planted.
        scale = base.width // 192
        gain = 0.57 if self.calm_sleep else 1.0
        if action == "idle_look":
            left = idle_arc(age, 0, 0.54, 0.28, 0.49)
            right = idle_arc(age, 0.90, 0.60, 0.40, 0.75)
            turn = (right - left) * gain
            x, y = 8.6 * turn, -2.1 * abs(turn)
            base = shift_idle_eyes(base, 3.3 * turn, -0.8 * abs(turn))
        elif action == "idle_doze":
            dip = idle_arc(age, 0, 0.82, 1.10, 0.98)
            eyelid = round(8 * idle_arc(age, 0.16, 0.55, 1.26, 0.65))
            if eyelid:
                blink = (self.clips.detail_frame(("idle-blink", eyelid)) if scale == 2 else
                         self.clips.frame("idle-blink", eyelid / self.clips.fps))
                if blink is not None:
                    base = with_eyelids(base, blink)
            x, y = -2.1 * dip * gain, 9.2 * dip * gain
        else:
            down = idle_arc(age, 0, 0.55, 0.74, 0.86)
            x, y = -5.5 * down, 7.4 * down
            base = shift_idle_eyes(base, -2.3 * down, 3.4 * down)
        if abs(x) + abs(y) < 0.035:
            return base
        return self._warp_head(base, (96, 75, 100, 90), (96 + x, 75 + y, 100, 90), floor=125)

    def invite_orange_box(self) -> tuple[int, int, int] | None:
        """Return the prop rectangle for the invitation frame on screen."""
        if not self.dense_token or self.dense_token[0] != "act-invite_play":
            return None
        name, index = self.dense_token
        track = self.clips.specs.get(name, {}).get("orange_grip", ())
        if index >= len(track):
            return None
        x, y, side = track[index]
        return round(x - side / 2), round(y - side / 2), side

    def changing_expression(self, now):
        """Only the short handoff needs precise ticks, never a looping face."""
        if self.expression_join is None or not self.last_action.startswith("expression-"):
            return False
        _, index, _, anchor, join, tail = self.expression_join
        duration = tail[2]/EXPRESSION_TAIL_FPS if tail else 0.
        if join is not None:
            duration += _expression_settle(index, anchor) + EXPRESSION_JOIN_SECONDS
        return 0 <= now-self.expression_started_at < duration

    def _loop_expression(self, name, age):
        pose = self.clips.frame(name, age, loop=True)
        # A pause or a long render can skip an entire prepared transition.
        self.clips.cancel_expected()
        return pose

    def _dense_frame(self, action: str, age: float, *, pose_worker=None) -> Image.Image | None:
        previous=self.last_action
        if action != "release":
            self.queued_tap_release = False
        if action == "lift" and previous != "lift":
            token = self.dense_token
            self.lift_bridge = token if token and (token[0].startswith(("nest-", "sleep-", "work-nap-")) or token[0] == 'wake') else None
            self.carried_pose = (self.clips.frame(token[0], token[1]/30).copy()
                                 if previous == "feed" and token and token[0].startswith('feed-') else None)
        elif action not in {"lift", "land"}:
            self.carried_pose = None
        if action == "land" and previous != "land":
            bridge_end = self._bridge_duration()
            self.land_partial = ((self.last_lift_age, bridge_end) if previous == "lift"
                                 and self.last_lift_age < bridge_end + 0.4 else None)
        if action == "wake" and previous != "wake":
            self.wake_reverse = self.interrupted_descent()
            self.wake_breath = (self._sleep_frame(self.last_sleep_age)
                                if previous in {"sleep","work_nap"} and self.sleep_family=="sleep"
                                and self.last_sleep_age>=self.sleep_enter_seconds else None)
            self.wake_family = self.sleep_family if previous in {"sleep", "work_nap"} else "sleep"
            self.wake_enter_seconds = self.sleep_enter_seconds if self.wake_family == "nest" else 1.5
            self.wake_from = min(self.wake_enter_seconds, self.last_sleep_age) if previous in {"sleep", "work_nap"} else self.wake_enter_seconds
        if action == "contact" and previous != "contact":
            self.contact_from = self.last_highfive_age if previous == "highfive" else None
        if action in {"release", "cuddle", "work_cuddle"} and previous != action:
            # A release can arrive before the first pet frame after waking.
            self.pet_release_from = self.last_pet_age if previous == "pet" else 0.0
        if action == "brush-exit" and previous != action:
            token = self.dense_token
            self.brush_exit_from = (
                token if previous == "brush" and token and token[0] in BRUSH_POSE_CLIPS
                else None
            )
        if action == "brush" and previous != action:
            token = self.dense_token
            self.brush_resume_from = (
                token if previous == "brush-exit" and token and token[0] in BRUSH_POSE_CLIPS else None
            )
        # An interrupted grip resumes the very same offer, including the
        # last part of the carry stride which led into the simplified pose.
        if action == "deliver" and previous not in {"deliver", "recovery-tracking"}:
            self.deliver_from=self.last_carry_age if previous=="carry" else 0.0
        if action=="nod" and previous=="deliver":self.finishing_fetch=True
        elif action!="nod":self.finishing_fetch=False
        self.last_action=action
        if action in IDLE_PERFORMANCE_NAMES:
            return self._idle_performance_frame(action, age)
        if action.startswith("expression-"):
            if previous != action:
                self.expression_started_at = self.last_time
                self.expression_join = None
                token = self.dense_token
                if previous.startswith("expression-") and token:
                    old,index=token
                    # A second notification during a join starts from the pose
                    # reached on screen, finishing only its short remaining arc.
                    tail=None
                    if old.startswith("join-"):
                        tail=(old,index,6-index%7)
                        old,index="expression-"+old.rsplit("-",1)[1],0
                    if old.startswith("notice-"):
                        tail=(old,index,self.clips.count(old)-1-index)
                        old,index=old.replace("notice-","expression-",1),0
                    if old.startswith("expression-"):
                        count=self.clips.count(old)
                        anchors=[round(k*(count-1)/4) for k in range(5)]
                        slot=min(range(5),key=lambda k:abs(anchors[k]-index))
                        join="join-"+old.removeprefix("expression-")+"-"+action.removeprefix("expression-")
                        if old==action:
                            self.expression_join=(old,index,0,index,None,tail)
                        elif self.clips.count(join):
                            self.expression_join=(old,index,slot,anchors[slot],join,tail)
            elapsed=max(0,self.last_time-self.expression_started_at)
            if self.expression_join:
                old,index,slot,anchor,join,tail=self.expression_join
                if tail:
                    tail_name,start,steps=tail
                    if elapsed < steps/EXPRESSION_TAIL_FPS:
                        cell = start+int(elapsed*EXPRESSION_TAIL_FPS)
                        if (cell % 7 == 0 and tail_name.startswith("join-")
                                and self.dense_token == (tail_name, cell) and self.mixed is not None
                                and self.mixed.info.get("lulu_frame") == self.dense_token
                                and self.clips.reading_expression(tail_name)):
                            # A second change can arrive during the first
                            # decode. Keep the anchor and let that read finish.
                            return self.mixed
                        pose = self.clips.frame(tail_name, cell/30)
                        self.clips.expect_expression(join or action, pose_worker)
                        return pose
                    elapsed -= steps/EXPRESSION_TAIL_FPS
                if join is None:
                    return self._loop_expression(action, index/30+elapsed)
                settle = _expression_settle(index, anchor)
                if elapsed<settle:
                    self.clips.expect_expression(join, pose_worker)
                    sample=round(index+(anchor-index)*elapsed/settle)
                    return self.clips.frame(old,sample/30)
                elapsed-=settle
                if elapsed < EXPRESSION_JOIN_SECONDS:
                    step = min(5, int(elapsed*30+1e-6))
                    # A Tk tick can be just early, then the following one
                    # just late. Allow one millisecond only for a pose we've
                    # already shown. Do not skip an unseen pose or the end.
                    previous_frame = self.dense_token
                    if (step < 5 and (step+1)/30-elapsed <= .001 and previous_frame
                            and previous_frame[0] == join
                            and 0 <= previous_frame[1]-(slot*7+step) <= 1):
                        step += 1
                    if step == 0 and self.clips.expect_expression(join, pose_worker):
                        # Frame zero is the outgoing pose. Reuse that exact
                        # anchor while the rest of the transition decodes.
                        pose = self.clips.copy_loaded_frame((old, anchor))
                        if pose is not None:
                            pose.info["lulu_frame"] = (join, slot*7)
                            return pose
                    pose = self.clips.frame(join, (slot*7+step)/30)
                    self.clips.expect_expression(action, pose_worker)
                    return pose
                return self._loop_expression(action, elapsed-EXPRESSION_JOIN_SECONDS)
            entry=action.replace("expression-", "notice-",1)
            entry_duration=self.clips.count(entry)/self.clips.fps
            if elapsed<entry_duration:
                self.clips.expect_expression(action, pose_worker)
                return self.clips.frame(entry,elapsed)
            return self._loop_expression(action, elapsed-entry_duration)
        if action == "wave":
            return self.clips.frame("friendly-wave",age)
        if action in {"pointer-left","pointer-right"}:
            return self.clips.frame(action,age)
        if action == "work_begin":
            if age < 1.6:
                return self.clips.frame("feed-open", .55 * max(0, 1-abs(age/.8-1)))
            return self.clips.frame("rest-look", .6 * max(0, 1-abs((age-1.6)/.6-1)))
        if action == "work_end":
            return (self.clips.frame("rest-stretch", age) if age < 3 else
                    self.clips.frame("rest-look", .6 * max(0, 1-abs((age-3)/.6-1))))
        if action == "work_breathe":
            return self.clips.frame("rest-look", .6 * max(0, 1-abs(age/2-1)))
        if action in {"work_stretch", "break_stretch"}:
            return self.clips.frame("rest-stretch", age)
        if action == "work_nap":
            self.sleep_family, self.sleep_enter_seconds, self.last_sleep_age = 'work-nap', 1.5, age
            if age < 1.5:
                return self.clips.frame("work-nap-enter", age)
            if age < WORK_NAP_WAKE_AT:
                return self.clips.frame("work-nap-loop", age-1.5, loop=True)
            return self.clips.frame("work-nap-wake", age-WORK_NAP_WAKE_AT)
        if action == "happy_wiggle":
            if age < 0.6:
                return self.clips.frame("dance-sway-left-short", age)
            if age < 1.2:
                return self.clips.frame("dance-sway-right-short", age - 0.6)
            return self.clips.frame("dance-cheer-short", age - 1.2)
        if action == "shy_glance":
            return self.clips.frame("rest-look", min(age, max(0.0, DURATIONS[Action.SHY_GLANCE] - age)))
        if action == "proud_orange":
            duration = DURATIONS[Action.PROUD_ORANGE]
            smile = max(0.0, min(1.0, age / 0.38, (duration - age) / 0.38))
            smile = smile * smile * (3 - 2 * smile)
            clip = "touch-relax-exit"
            neutral_at = max(0, self.clips.count(clip) - 1) / self.clips.fps
            return self.clips.frame(clip, (1 - smile) * neutral_at)
        if action == "story-cup-enter":
            return self.clips.frame("rest-cup-enter", age)
        if action == "story-cup-wait":
            return self.clips.frame("rest-cup-hold", age, loop=True)
        if action == "story-gift-invite":
            # Start on the same planted pose as either authored side.
            return self.clips.frame("ground-gift-right", 0)
        if action == "water_offer":
            return self.clips.frame("rest-cup-enter", age) if age < 1.2 else self.clips.frame("rest-cup-hold", age-1.2, loop=True)
        if action == "look_far_offer":
            return self.clips.frame("look-far", min(59 / 30, age % 5.4))
        if action == "toilet_offer":
            if age < 3:
                return self.clips.frame("rest-stretch", age)
            if age < 4.2:
                return self.clips.frame("friendly-wave", age - 3)
            return self.clips.frame("rest-look", min(35 / 30, (age - 4.2) % 3.6))
        if action == "invite_dance":
            return self.clips.frame("dance-routine-gentle", age)
        if action == "rest_offer":
            if age < 3:
                return self.clips.frame("rest-stretch", age)
            if age < 4.2:
                return self.clips.frame("rest-look", age - 3)
            if age < 5.4:
                return self.clips.frame("rest-cup-enter", age - 4.2)
            return self.clips.frame("rest-cup-hold", age - 5.4, loop=True)
        if action == "rest_close":
            return self.clips.frame("rest-cup-close", age)
        if action == "rest_stretch":
            return self.clips.frame("rest-stretch", age)
        if action == "rest_start":
            return (self.clips.frame("rest-cup-close", age) if age < 0.9 else
                    self.clips.frame("rest-stretch", age - 0.9))
        if action.startswith(("ground-", "dance-", "drink-", "story-")):
            return self.clips.frame(action, age)
        if action == "act-balance":
            # A dance interlude still presents its separate "balance" clip.
            return self.clips.frame(action, age) or self.clips.frame("balance", age) or self.images["idle", 0]
        if action in {"balance", "hat", "protect", "cap_guard", "hat_tilt"}:
            name = action if action == "balance" else "act-" + action
            return self.clips.frame(name, age) or self.images["idle", 0]
        if action == "sleep":
            if previous != "sleep" or age < self.last_sleep_age:
                self.sleep_family = "nest" if self.nest_active else "sleep"
                self.sleep_enter_seconds = (self.clips.count("nest-enter") / self.clips.fps or .8
                                            if self.sleep_family == "nest" else 1.5)
                self.nest_wake_first = 0
            self.last_sleep_age = age
            return self._sleep_frame(age)
        if action == "wake":
            if self.wake_reverse is not None:
                track = self.wake_reverse
                return self.clips.frame(track.clip, track.index(age) / self.clips.fps)
            settle = min(0.18, self.wake_enter_seconds - self.wake_from)
            if settle > 0 and age < settle:
                return self._sleep_frame(self.wake_from + age / settle * (self.wake_enter_seconds - self.wake_from))
            if self.wake_family == "nest":
                return self.clips.frame("nest-wake", max(0, age - settle) + self.nest_wake_first / self.clips.fps)
            wake_clip = "wake" if self.wake_family=="sleep" else self.wake_family+"-wake"
            pose = self.clips.frame(wake_clip, max(0, age - settle) * 1.6 / (1.6 - settle))
            if self.wake_breath is not None and pose is not None and age < .12:
                if age <= 0:
                    return self.wake_breath
                # Only subpixel breathing separates this loop phase from the first wake frame.
                image = Image.blend(self.wake_breath.convert("RGBa"), pose.convert("RGBa"),
                                    min(1.0,age/.12)).convert("RGBA")
                image.info.update(pose.info)
                return image
            return pose
        if action in {"highfive", "rhythm-highfive"}:
            self.last_highfive_age = age
            return self._highfive_frame(age)
        if action == "rhythm-contact":
            return self.clips.frame("contact", age)
        if action == "contact":
            start = self.contact_from
            end = 0.8 if start is not None and start < 0.8 else 2.5 if start is not None and 1.8 <= start < 2.5 else start
            remaining = end - start if start is not None else 0.0
            settle = min(0.15, remaining)
            if settle > 0 and age < settle:
                return self._highfive_frame(start + age / settle * remaining)
            return self.clips.frame("contact", max(0, age - settle) * 1.1 / (1.1 - settle))
        if action == "feed":
            if age < 1.6:
                return self.clips.frame("feed-open",age)
            if age < 4.0:
                return self.clips.frame("feed-eat",age-1.6)
            return self.clips.frame("feed-close",age-4.0)
        if action == "pouch_invite":
            return self.clips.frame("feed-open", age)
        if action == "pet":
            age += .10*min(1,age/.08)*max(0,1-age/1.2)
            self.last_pet_age=age
            return (self.clips.frame("touch-relax-enter",age) if age<1.2
                    else self.clips.frame("touch-relax-hold",age-1.2,loop=True))
        if action == "brush":
            return self._brush_frame(age)
        if action == "brush-exit":
            return self._brush_exit_frame(age)
        if action == "release":
            if self.queued_tap_release:
                # A tap completed during a turn or cup put-away still gets
                # a short forward-and-back response after the held pose ends.
                tap_age = min(age, max(0.0, 0.40 - age), 0.20)
                return self.clips.frame("touch-relax-enter", tap_age)
            if self.pet_release_from < 1.2:
                return self.clips.frame("touch-relax-enter", max(0, self.pet_release_from * (1 - age / 0.8)))
            return self.clips.frame("touch-relax-exit", age)
        if action == "cuddle":
            if age < .1:
                src=min(35,int(self.pet_release_from*30+1e-6))
                joined=self.clips.frame("cuddle-join",(src*4+min(3,round(age*30)))/30)
                if joined is not None:return joined
            # Each cuddle-join bank ends on the third authored nuzzle frame.
            return self.clips.frame("touch-nuzzle", age)
        if action == "work_cuddle":
            if age < WORK_CUDDLE_LEAD:
                start = self.pet_release_from
                if start >= 1.2:
                    return self.clips.frame("touch-relax-hold", 0)
                return self.clips.frame("touch-relax-enter", start + (1.2 - start) * age / WORK_CUDDLE_LEAD)
            return self.clips.frame("touch-nuzzle", age - WORK_CUDDLE_LEAD)
        if action == "boop":
            return self.clips.frame("touch-boop", age)
        if action == "fetch-prepare":
            return self.clips.frame("fetch-prepare", age) or self.images["idle", 0]
        if action == "lift":
            self.last_lift_age = age
            return self._lift_frame(age)
        if action == "land":
            if self.land_partial is not None:
                start, bridge_end = self.land_partial
                progress = min(1, max(0, age / 0.6))
                # Finish standing from the nest, or lower an incompletely lifted body.
                return self._lift_frame(start + (bridge_end - start) * progress)
            return self.clips.frame("land",age)
        if action == "chase":
            return self.clips.frame("pickup",0)
        if action=="carry":
            self.last_carry_age=age
            return self.clips.frame("carry",age,loop=True)
        if action=="deliver":
            phase=self.deliver_from%0.8
            remaining=0.8-phase
            settle=min(0.15,remaining) if self.deliver_from else 0.0
            if age<settle:return self.clips.frame("carry",phase+age/settle*remaining,loop=False)
            return self.clips.frame("deliver",max(0,age-settle))
        if action=="nod" and self.finishing_fetch:return self.clips.frame("fetch-end",age)
        if action=="pickup":return self.clips.frame(action,age)
        if action == "belly_peek":
            return self.clips.frame("act-belly_peek", age) or self.clips.frame("act-peek", age)
        return self.clips.frame("act-" + action, age)

    def shift_clock(self, delta: float) -> None:
        self.origin += delta
        self.changed_at += delta
        self.last_time += delta
        self.expression_started_at += delta
        if self.gesture_exit is not None:
            self.gesture_exit.start+=delta
            if self.gesture_exit.endpoint_at is not None:self.gesture_exit.endpoint_at+=delta
        if self.lift_pose_ready_at:self.lift_pose_ready_at+=delta
        if self.cup_lift is not None:
            self.cup_lift.stow.start += delta
        self.exit_started_at += delta
        self.exit_finishes_at += delta
        if self.exit_endpoint_at is not None:
            self.exit_endpoint_at += delta
        if self.gait.last_at is not None:
            self.gait.last_at += delta
        if self.gait.neutral_at:
            self.gait.neutral_at += delta

    def interrupted_descent(self) -> PoseTrack | None:
        if self.last_action not in {"sleep", "work_nap"} or not self.dense_token:
            return None
        name, index = self.dense_token
        if name not in {"sleep-enter", "nest-enter", "work-nap-enter"} or index >= self.clips.count(name) - 1:
            return None
        return PoseTrack(name, index, 0, max(.10, index / self.clips.fps))

    def wake_presentation_duration(self) -> float | None:
        descent = self.interrupted_descent()
        if descent is not None:
            return descent.duration
        if self.last_action == "sleep" and self.sleep_family == "nest":
            return max(1, self.clips.count("nest-wake") - self.nest_wake_first) / self.clips.fps
        return None

    def begin_setdown(self) -> bool:
        token = self.dense_token
        if token and token[0] == "lift-loop":
            self.cup_lift = None
        if (self.last_action != "lift" or self.carried_pose is not None or self.lift_bridge is not None
                or self.cup_lift is not None
                or self.exit_segments or not token):
            return False
        clip, index = token
        if clip == "lift-enter" and index < self.clips.count(clip) - 1:
            self.setdown = PoseTrack(clip, index, 0, max(0.14, min(0.28, index / 30 + 0.065)))
        elif clip in {"lift-loop", "lift-enter", "land"}:
            first = index if clip == "land" else 0
            last = self.clips.count("land") - 1
            if last < 1 or first > last:
                return False
            self.setdown = PoseTrack("land", first, last, max(0.16, (last - first + 1) / 30))
        else:
            return False
        self.regrip = None
        return True

    def begin_regrip(self) -> None:
        if self.last_action == "land" and self.dense_token and self.dense_token[0] in {"land", "lift-enter"}:
            clip, index = self.dense_token
            end = 0 if clip == "land" else self.clips.count(clip) - 1
            # The HWND follows the hand immediately; keep the visible landing
            # reversal at authored speed even on a coarse presentation tick.
            self.regrip = PoseTrack(clip, index, end, max(0.12, abs(end - index) / self.clips.fps))
        elif self.last_action == "lift" and self.dense_token and self.dense_token[0] in {"lift-enter", "lift-loop"}:
            clip, index = self.dense_token
            end = self.clips.count(clip) - 1
            self.regrip = PoseTrack(clip, index, end, max(1, end - index) / self.clips.fps)
        else:
            self.regrip = None
        self.setdown = None
        if self.regrip is not None:
            self.lift_bridge = self.carried_pose = None

    def _ground_dense(self, image):
        frame = image.info.get("lulu_frame")
        if frame is None or not frame[0].startswith(("nest-", "ground-")):
            return image
        key = ("floor-anchor", frame)
        grounded = self.idle_cache.get(key)
        if grounded is None:
            box = image.getchannel("A").getbbox()
            if box is None:
                return image
            grounded = Image.new("RGBA", image.size)
            grounded.alpha_composite(image, (0, GROUND_Y - box[3]))
            grounded.info.update(image.info)
            self.idle_cache[key] = grounded
            while len(self.idle_cache) > 48:
                self.idle_cache.popitem(last=False)
        self.idle_cache.move_to_end(key)
        return grounded

    def display_detail(self, base, token):
        """Resolve the same corrected layer for playback, hover and exits."""
        detail = self.clips.detail_frame(token)
        if detail is None:
            return None
        if token[0] == "expression-waiting" and self.waiting_arm is not None:
            return self.waiting_arm.apply(detail)
        if token[0] == "notice-waiting" and 4 <= token[1] < 8:
            return folded_paws(base, detail)
        return expression_detail(base, detail)

    def _parked_layers(self, base, detail, ambient, eyes):
        """Reuse one exact eye and head pose, before the live breath transform."""
        head = (96+ambient.head_x, 75+ambient.head_y, 100, 90)
        request = head, eyes, self._smooth_edges
        if self._parked_look is not None:
            source, high, previous, layers = self._parked_look
            if source is base and high is detail and previous == request:
                return layers
        # A moving pointer uses the normal paired path. Do not quantize
        # coordinates or fill a cache with transient poses.
        if self._last_look != request:
            self._last_look = request
            return None

        def prepare(image):
            if eyes is not None:
                image = shift_idle_eyes(image, *eyes)
            return self._warp_head(image, (96, 75, 100, 90), head, floor=125)

        layers = prepare(base), prepare(detail) if detail is not None else None
        self._parked_look = base, detail, request, layers
        return layers

    def _disable_parallel_pose(self):
        self.pose_worker_failed = True
        logging.getLogger(__name__).warning("Parallel pose rendering failed. Rebuilding the detail layer locally.",
                                            exc_info=True)

    def render(self, key: tuple[str, int], now: float, action: str, age: float = 0.0,
               calm: bool = False, still: bool = False, prop: int | None = None,
               motion: MotionStyle = MotionStyle(), head_offset: float = 0.0, nest: bool = False,
               doze_period: float | None = 45, touch_pose: LiveTouchPose | None = None,
               eyes: tuple[float, float] | None = None, ambient: AmbientPose | None = None,
               allow_happy_return: bool = False, reduced: bool = False,
               prop_position: tuple[float, float] | None = None, single_pose_idle: bool = False,
               pose_worker=None, fixed_gaze: bool = False) -> Image.Image:
        if not action.startswith("expression-"):
            self.clips.cancel_expected()
        ambient = ambient if action in {"none", "expression-waiting", "fetch_run", "recovery-carry"} and not still else None
        dt = max(0.0, min(0.1, now - self.last_time))
        if now < self.last_time:
            self.origin = now
            self.changed_at = now
        self.last_time = now
        self.live_film_token = None
        if self.happy_return is not None:
            returning = self.happy_return
            if allow_happy_return and now < returning.end + 1 / self.clips.fps:
                if self.last_action == "expression-happy":
                    returning.start = now
                image, token = returning.frame(self.clips, now)
                if image is not None:
                    self.target = key
                    self.current_landmark = self.landmarks[key]
                    self.previous = self.mood_join = None
                    self.mixed = image
                    self.last_dense_pose = image
                    self.last_action = action
                    self.dense_token = token
                    self.raw_dense = image.info.get("lulu_frame") == token and image is not returning.first_pose
                    self.alpha = image.getchannel("A")
                    self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                    return image
            self.happy_return = None
        if self.gesture_exit is not None:
            image,token=self.gesture_exit.frame(self.clips,now)
            if image is not None:
                if image is not self.gesture_exit.first_pose:
                    image = self._ground_dense(image)
                self.dense_token=token
                self.last_dense_pose = image
                self.raw_dense = (self.gesture_exit.first_raw if image is self.gesture_exit.first_pose
                                  else image.info.get("lulu_frame") == token)
                self.alpha=image.getchannel("A")
                return image
        if self.dance_exit is not None and self.exit_segments:
            image = self._exit_frame(now)
            if image is not None:
                # The turn belongs to the previous pose, while the window
                # already follows the hand. Incoming eyes, props, squash and
                # lift do not modify a grounded exit or its exact neutral frame.
                self.target = ("idle", 0)
                self.current_landmark = self.landmarks[self.target]
                self.previous = self.mood_join = None
                self.mixed = image
                self.last_dense_pose = image
                self.dense_token = image.info["lulu_frame"]
                self.raw_dense = True
                self.alpha = image.getchannel("A")
                self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                self.airborne_setdown = False
                return image
            self.dance_exit = None
            self.exit_segments = []
            self.exit_finishes_at = now
        if not action.startswith("ground-") or self.exit_segments:
            image = self._exit_frame(now)
            if image is None and (self.exit_endpoint_at is not None
                                  and now - self.exit_endpoint_at < 1 / self.clips.fps):
                image = self.mixed
            if image is not None:
                # The outgoing body owns the entire frame, including its hands
                # and props. The next action has not begun to render yet.
                image = self._ground_dense(image)
                self.mixed = image
                self.last_dense_pose = image
                self.dense_token = image.info.get("lulu_frame")
                self.raw_dense = self.dense_token is not None
                self.alpha = image.getchannel("A")
                self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                self.airborne_setdown = False
                return image
        if self.dance_skip_land:
            if action == "land":
                # The user released before a lift was ever presented.
                key, action, motion, ambient = ("idle", 0), "none", MotionStyle(), None
            else:
                self.dance_skip_land = False
        prior_dense = self.dense_token
        prior_action = self.last_action
        self.raw_dense=False
        self.nest_active = nest
        self.calm_sleep = calm
        self.doze_period = doze_period
        if action=="lift":
            ready=max(self.exit_finishes_at,self.lift_pose_ready_at)
            dense_age=max(0,min(age,now-ready))
            if self.lift_pose_ready_at and dense_age<.14:
                # Inertia accumulated while the HWND was moving must not be
                # applied to the first newly visible frame all at once.
                u=dense_age/.14
                u=u*u*(3-2*u)
                motion=replace(motion,lift=motion.lift*u,sway=motion.sway*u,
                               squash=motion.squash*u,lean=motion.lean*u,
                               stride=motion.stride*u,kick=motion.kick*u)
        else:
            self.lift_pose_ready_at=0.0
            dense_age=age
        self.recovery_token=None
        if action.startswith("recovery-"):
            # The filmed pickup and carry already contain the game orange.
            # A separate, clickable orange is drawn over the clean offer body.
            self.gait.last_at=None
            self.gait.yaw=0
            waiting = action in {"recovery-ready", "recovery-tracking"}
            clip = {"recovery-ready": "recovery-offer", "recovery-tracking": "recovery-game-release"}.get(action, action)
            gait_image = (self.loaded_gait.sample(ambient, now) if action == "recovery-carry"
                          else self.recovery_clips.frame(clip, 99 if action == "recovery-ready" else age))
            if gait_image is None and action == "recovery-tracking":
                gait_image = self.recovery_clips.frame("recovery-release", age)
            if gait_image is not None:
                self.airborne_setdown = False
                self.recovery_token=gait_image.info.get("lulu_frame")
                self.last_action=action
                self.dense_token=self.recovery_token
                if waiting:
                    breath = 0 if reduced else .55 * sin((now - self.origin) * 2 * pi / 2.8)
                    gaze = (0.0, 0.0) if reduced or eyes is None else eyes

                    def track(image):
                        image = shift_idle_eyes(image, *gaze)
                        return self._warp_head(image, (96, 75, 100, 90), (96, 75 + breath, 100, 90), floor=125)

                    rendered = track(gait_image)
                    detail = self.recovery_clips.detail_frame(self.recovery_token) if self.use_detail else None
                    if detail is not None:
                        rendered.info["daily_detail"] = track(detail)
                    self.raw_dense = False
                    self.alpha = rendered.getchannel("A")
                    self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                    self.last_dense_pose = rendered
                    return rendered
                self.last_dense_pose = gait_image
                self.raw_dense=True
                self.alpha=gait_image.getchannel("A")
                return gait_image
        else:
            self.loaded_gait.last_token = None
            gait_image=self.gait.sample(ambient,now)
        if action == "lift" and self.gait.neutral_at and self.gait.neutral_at > now-dense_age:
            dense_age = max(0,now-self.gait.neutral_at)
        planted = False
        track = self.setdown if action == "land" else self.regrip if action == "lift" else None
        self.airborne_setdown = False
        cup_tuck = 0.0
        if (action not in {"lift", "land"}
                or action == "land" and self.dense_token and self.dense_token[0] == "lift-loop"):
            self.cup_lift = None
        using_track = track is not None and touch_pose is None
        if self.cup_lift is not None:
            cup = self.cup_lift
            dense = self._cup_lift_frame(action, now, age, dt)
            cup_tuck = cup.tuck
            if action == "land":
                self.airborne_setdown = cup_tuck > .035 or cup.lift_age > .12
                retained = max(0.0, 1.0 - age / .18)
                prior = self.last_lift_motion
                motion = replace(motion, lift=prior.lift * retained, sway=prior.sway * retained,
                                 grip=prior.grip, stride=0.0, lean=0.0, squash=motion.squash * .4)
        elif using_track:
            index = track.index(dense_age)
            dense = self.clips.frame(track.clip, index / self.clips.fps)
            if action=="lift" and dense_age>track.duration:
                dense=self.clips.frame("lift-loop",dense_age-track.duration,loop=True)
            self.last_action = action
            planted = ((track.clip == "land" and index >= 8)
                       or (action == "land" and track.clip == "lift-enter" and index <= 4))
            if action == "land":
                # Let the suspended pose settle without adding a walking step.
                retained = max(0.0, 1.0 - age / min(0.23, track.duration))
                prior = self.last_lift_motion
                self.airborne_setdown = not planted
                motion = replace(motion, lift=prior.lift * retained if not planted else 0.0,
                                 sway=prior.sway * retained, stride=0.0, lean=0.0, kick=0.0,
                                 squash=motion.squash * 0.40, grip=prior.grip)
            else:
                progress = min(1.0, dense_age / track.duration)
                motion = replace(motion, lift=motion.lift * progress, sway=motion.sway * progress,
                                 stride=0.0, lean=0.0)
                self.last_lift_age = index / 30 if track.clip == "lift-enter" else 0.4
        elif gait_image is not None:
            dense = None
            self.last_action = action
        elif touch_pose is None:
            if reduced and action == "brush":
                # Advance into an expressive held pose, with no repeating brush motion.
                dense = self.clips.frame("pet-enter", min(.40, dense_age))
                self.last_action = action
            else:
                dense = self._dense_frame(action, dense_age, pose_worker=pose_worker)
            if action == "land":
                motion = replace(motion, grip=self.last_lift_motion.grip)
        else:
            clip = "touch-relax-enter"
            age_at_pose = max(0, self.clips.count(clip) - 1) / self.clips.fps * touch_pose.relax
            dense = self.clips.frame(clip, age_at_pose)
            self.last_action = action
            if action == "lift":
                self.lift_bridge = self.carried_pose = None
                self.last_lift_age = dense_age
            elif action == "pet":
                self.last_pet_age = age_at_pose
        if action == "lift":
            self.last_lift_motion = motion
        elif action != "land":
            self.setdown = self.regrip = None
        if dense is not None:
            dense = self._ground_dense(dense)
        visible_clip = gait_image if gait_image is not None else dense
        self.dense_token = visible_clip.info.get("lulu_frame") if visible_clip is not None else None
        # The two rest-stretch atlases are different performances. Select
        # the take on entry and let any subsequent gesture/ground exit
        # inherit it. The toilet offer uses the transformed standard take.
        if self.dense_token and self.dense_token[0] == "rest-stretch":
            if (self.stretch_detail is None or prior_action != action
                    or not prior_dense or prior_dense[0] != "rest-stretch"):
                prefer_detail = action == Action.IDLE_FULL_STRETCH.value or (
                    self.use_detail and action != Action.TOILET_OFFER.value)
                self.stretch_detail = prefer_detail and self.clips.detail_frame(self.dense_token) is not None
        else:
            self.stretch_detail = None
        if (prop == 1 and self.dense_token is not None and self.dense_token[0] == f"act-{action}"
                and self.clips.specs[self.dense_token[0]].get("baked_prop")):
            # The same visible leaf travels with the paw during playback and interruption.
            prop = None
        if dense is None and self.mood_join is not None:
            # A reduced-motion mood may advance a legacy key while the
            # current authored edge is still visible. Finish that edge first.
            if now - self.changed_at < self.duration:
                key = self.target
            else:
                self.mixed = self.images[self.target]
                self.current_landmark = self.landmarks[self.target]
                self.mood_join = None
        if key != self.target:
            edge = MOOD_JOINS.get((self.target,key)) if dense is None and self.mixed is self.images.get(self.target) else None
            self.mood_join = edge
            changed_clip = self.target is not None and key[0] != self.target[0]
            self.previous = (self.last_dense_pose if dense is None and prior_dense
                             and self.last_dense_pose is not None else self.mixed)
            self.previous_landmark = head_landmark(self.previous) if self.previous is not self.mixed else self.current_landmark
            self.duration = 0.17 if ambient is not None and changed_clip else 0.10
            if key[0] in {"gaze", "attention"}:
                self.duration = 0.09 if action == "none" else 0.14
            self.target = key
            if edge is not None:
                self.duration = .22
            self.changed_at = now
        target = self.images[key]
        target_landmark = self.landmarks[key]
        weight = 1. if still and fixed_gaze else min(1.0, max(0.0, (now - self.changed_at) / self.duration))
        weight = weight * weight * (3 - 2 * weight)
        if self.previous is not None and self.previous_landmark is not None and weight < 1.0:
            self.current_landmark = tuple(a + (b - a) * weight for a, b in zip(self.previous_landmark, target_landmark))
            # Keep one complete opaque pose, with a continuously moving head anchor.
            # Cross-fading independently drawn faces creates extra eyes and limbs.
            source, anchor = ((self.previous, self.previous_landmark) if weight < 0.5
                              else (target, target_landmark))
            registered = None
            if self.mood_join is not None and dense is None:
                clip,start,step=self.mood_join
                registered=self.clips.frame(clip,(start+step*round(weight*8))/self.clips.fps)
            self.mixed = registered if registered is not None else self._warp_head(source, anchor, self.current_landmark)
            if self.use_detail and action == "none" and dense is None and registered is None:
                source_detail = source.info.get("daily_detail") or self.detail_by_image.get(id(source))
                if source_detail is None and source.info.get("lulu_frame"):
                    source_detail = self.display_detail(source, source.info["lulu_frame"])
                if source_detail is not None:
                    self.mixed.info["daily_detail"] = self._warp_head(source_detail, anchor, self.current_landmark)

        else:
            self.mixed = target
            self.current_landmark = target_landmark
        invite_orange = self.invite_orange_box() if action == "invite_play" and prop == 0 else None
        if invite_orange is not None:
            # Use the authored transform for both the paw and its hit target.
            left, top, side = invite_orange
            rendered = dense
            if side >= 4:
                piece = self.props[0]
                if side != piece.width:
                    piece = piece.resize((side, side), Image.Resampling.LANCZOS)
                rendered = dense.copy()
                rendered.alpha_composite(piece, (left, top))
            self.mixed = rendered
            self.alpha = rendered.getchannel("A")
            self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
            self.raw_dense = rendered is dense
            if not self.raw_dense:
                rendered.info["lulu_render"] = (*self.dense_token, "orange")
            self.last_dense_pose = rendered
            return rendered
        planted_motion=(motion.lift<0.005 and motion.stride<0.005 and abs(motion.sway)<0.0001
                    and abs(motion.lean)<0.005 and motion.kick<0.005)
        stationary = planted_motion and abs(motion.squash) < 0.0005
        breathing_hold = self.dense_token is not None and self.dense_token[0] in {"touch-relax-hold", "act-invite_play"}
        filmed_nest = self.dense_token is not None and self.dense_token[0] in {"nest-enter", "nest-settle"}
        if (gait_image is None and dense is not None and prop is None and (stationary or action == "feed") and touch_pose is None and not breathing_hold
                and (action != "sleep" or filmed_nest)
                and action not in {"lift","land","work_nap","work_breathe","highfive","toilet_offer"}):
            if action == "expression-waiting" and ambient is not None:
                self.mixed = dense
                rendered = shift_idle_eyes(dense, *eyes, waiting=True) if eyes is not None else dense
                if abs(ambient.head_x) + abs(ambient.head_y) >= 0.045:
                    rendered = self._warp_head(rendered, (96, 75, 100, 90),
                                         (96 + ambient.head_x, 75 + ambient.head_y, 100, 90), floor=125)
                detail = self.display_detail(dense, self.dense_token) if self.use_detail else None
                if detail is not None:
                    if eyes is not None:
                        detail = shift_idle_eyes(detail, *eyes, waiting=True)
                    if abs(ambient.head_x) + abs(ambient.head_y) >= .045:
                        detail = self._warp_head(detail, (96, 75, 100, 90),
                                           (96 + ambient.head_x, 75 + ambient.head_y, 100, 90), floor=125)
                    rendered = rendered.copy()
                    rendered.info["daily_detail"] = detail
                self.alpha = rendered.getchannel("A")
                self.last_dense_pose = rendered
                self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                return rendered
            if abs(head_offset) >= 0.015:
                # The authored dense pose already breathes; only move the head under the hand.
                offset = max(-3.0, min(3.0, head_offset))
                rendered = self._warp_head(dense, (96, 75, 100, 90), (96 + offset, 75, 100, 90), floor=125)
                self.alpha = rendered.getchannel("A")
                self.last_dense_pose = rendered
                self.transform = (1.0, 1.0, 0.0, 0.0, 0.0)
                return rendered
            self.mixed=dense
            self.last_dense_pose = dense
            self.alpha=dense.getchannel("A")
            self.transform=(1.0,1.0,0.0,0.0,0.0)
            self.raw_dense=True
            return dense
        t = now - self.origin
        breathe = sin(t * 2 * pi / (4.0 if action == "sleep" else 2.8))
        sx, sy, dx, dy, angle = 1.0 + breathe * 0.003, 1.0 + breathe * 0.006, 0.0, 0.0, 0.0
        if ambient is not None:
            sx = 1.0 + ambient.breath * BREATH_X
            sy = 1.0 + ambient.breath * BREATH_Y
        if action in {"pet", "release"} and touch_pose is None:
            angle = sin(t * 3.6) * 0.012
            dx = sin(t * 3.6) * 0.8
        elif action == "feed":
            sy += sin(age * 10) * 0.003
        elif action == "dance":
            envelope = min(1.0, age / 0.25, max(0.0, (3.8 - age) / 0.3))
            angle = sin(age * 9) * 0.075 * envelope
            dx = sin(age * 4.5) * 3 * envelope
            dy = -abs(sin(age * 9)) * 7 * envelope
        elif action == "tickle":
            envelope = min(1.0, age / 0.15, max(0.0, (2.2 - age) / 0.25))
            angle = sin(age * 18) * 0.035 * envelope
            dx = sin(age * 18) * 2 * envelope
            sy += sin(age * 18) * 0.007 * envelope
        elif action in {"contact", "wave"}:
            dy = -sin(min(age, 0.7) / 0.7 * pi) * 2
        elif action == "nuzzle":
            pulse = sin(min(1.0, age / 1.2) * pi)
            dx, dy, angle = pulse * 4, -pulse, pulse * -0.02
        elif action == "nod":
            sy -= sin(min(1.0, age / 0.9) * pi) * 0.014
        elif action == "carry":
            dy = -abs(sin(motion.phase)) * motion.stride * 1.5
        elif action in {"work_stretch", "break_stretch"}:
            envelope = sin(min(1.0, age / 3.0) * pi)
            sy += envelope * 0.018
            angle = sin(age * 2) * envelope * 0.018
        elif action in {"work_nap", "work_breathe"}:
            sy = 1 + sin(age * 2 * pi / 2.7) * 0.010
        elif action == "inspect":
            angle = sin(min(1.0, age / 0.65) * pi) * 0.035
        elif action == "fumble":
            angle = sin(age * 8) * 0.022
        if calm:
            sx, sy = 1 + (sx - 1) * 0.4, 1 + (sy - 1) * 0.4
        if still:
            sx, sy, dx, dy, angle = 1.0, 1.0, 0.0, 0.0, 0.0
        strength = 1 - exp(-dt * 22)
        self.transform = tuple(a + (b - a) * strength
                               for a, b in zip(self.transform, (sx, sy, dx, dy, angle)))
        sx, sy, dx, dy, angle = self.transform
        sx += motion.squash * 0.55 - motion.lift * 0.009
        sy += motion.lift * 0.012 - motion.squash
        dy -= motion.lift * 1.5 + abs(sin(motion.phase)) * motion.stride * 0.6
        grip = motion.grip if action in {"lift", "land"} and not planted else None
        angle += (-motion.sway if grip is not None else motion.sway) + motion.lean * 0.012
        if planted:
            dx, angle = 0.0, 0.0
        idle_key = None
        if (gait_image is None and action == "none" and dense is None and prop is None and (eyes is None or fixed_gaze)
                and touch_pose is None and stationary
                and (ambient is None or not ambient.eyelid and not ambient.scan and not ambient.pouch_sway
                     and ambient.stride < 0.015 and abs(ambient.head_x) + abs(ambient.head_y) < 0.045)
                and abs(head_offset) < 0.015 and weight >= 1
                and abs(dx) < 0.005 and abs(dy) < 0.005 and abs(angle) < 0.00001):
            # Sub-tenth-pixel breathing steps retain 30 Hz presentation with bounded reuse.
            sx = round(sx / IDLE_SCALE_STEP) * IDLE_SCALE_STEP
            sy = round(sy / IDLE_SCALE_STEP) * IDLE_SCALE_STEP
            # The same breathing pose can be requested on either side of
            # 100% after a resize or a move to a different DPI monitor.
            idle_key = ("idle-render", key, sx, sy, eyes, self.use_detail)
            cached = self.idle_cache.get(idle_key)
            if cached is not None:
                self.idle_cache.move_to_end(idle_key)
                self.alpha = cached.getchannel("A")
                return cached
        a, b = cos(angle) / sx, sin(angle) / sx
        d, e = -sin(angle) / sy, cos(angle) / sy
        cx, cy = grip if grip is not None else (96.0, 187.0)
        c = cx - a * (cx + dx) - b * (cy + dy)
        f = cy - d * (cx + dx) - e * (cy + dy)
        base = dense if dense is not None else self.mixed
        if gait_image is not None:
            base=gait_image
        if ambient is not None and ambient.scan and key == ("idle",0) and gait_image is None:
            look=round(8+8*ambient.scan)
            glance=(self.clips.frame("scan-blink",(look*9+ambient.eyelid)/self.clips.fps) if ambient.eyelid
                    else self.clips.frame("idle-look",look/self.clips.fps))
            if glance is not None:
                base=glance
        elif ambient is not None and ambient.eyelid and key == ("idle",0):
            eyelids = self.clips.frame("idle-blink",ambient.eyelid/self.clips.fps)
            if eyelids is not None:
                base = with_eyelids(target, eyelids)
                if self.use_detail and key in self.daily_detail:
                    lids = self.clips.detail_frame(("idle-blink", ambient.eyelid))
                    if lids is not None:
                        base.info["daily_detail"] = with_eyelids(self.daily_detail[key], lids)
        if touch_pose is not None and touch_pose.film_frame >= 0 and dense is not None:
            level = min(4, round(4 * touch_pose.film_weight))
            if action == "lift" and 0 < round(8*touch_pose.film_weight) < 8:
                index = 7*round(touch_pose.film_frame*14/44)+round(8*touch_pose.film_weight)-1
                frame = self.nuzzle_clips.frame("nuzzle-to-lift",index/self.nuzzle_clips.fps)
                if frame is not None:
                    base = frame
                    self.live_film_token = frame.info.get("lulu_frame")
            elif level:
                index = 4 * touch_pose.film_frame + level - 1
                frame = self.nuzzle_clips.frame("gemini-nuzzle", index / self.nuzzle_clips.fps)
                if frame is not None:
                    base = frame
                    self.live_film_token = frame.info.get("lulu_frame")
        detail = None
        if self.stretch_detail and base is dense:
            # Preserve the same film when a landing or press still needs a
            # small transform, instead of falling back to a different pose.
            detail = self.display_detail(base, self.dense_token)
        elif (self.use_detail and action in {"none", "work_breathe", "full"} and planted_motion and gait_image is None
                and prop is None and touch_pose is None
                and (ambient is None or ambient.stride < .015)):
            frame_token = base.info.get("lulu_frame")
            if "daily_detail" in base.info:
                detail = base.info["daily_detail"]
            elif frame_token:
                detail = self.display_detail(base, frame_token)
            elif base is target:
                detail = self.daily_detail.get(key)
        parked = None
        if (key == ("idle", 0) and action == "none" and dense is None and stationary and weight >= 1 and base is target
                and ambient is not None and not ambient.eyelid and not ambient.scan and not ambient.pouch_sway
                and not ambient.stride and abs(ambient.head_x)+abs(ambient.head_y) >= .045
                and gait_image is None and prop is None and touch_pose is None and abs(head_offset) < .015):
            parked = self._parked_layers(base, detail, ambient, eyes)
        if parked is not None:
            base, detail = parked
        elif eyes is not None and key[0] == "waiting" and action in {"none", "expression-waiting"}:
            if detail is not None:
                detail = shift_idle_eyes(detail, *eyes, waiting=True)
            base = shift_idle_eyes(base, *eyes, waiting=True)
        elif eyes is not None and action == "none" and dense is None and key == ("idle", 0):
            if detail is not None:
                detail = shift_idle_eyes(detail, *eyes)
            base = shift_idle_eyes(base if ambient is not None and (ambient.eyelid or ambient.scan) else target, *eyes)
        elif eyes is not None and action == "fetch-prepare":
            base = shift_idle_eyes(base, *eyes)
        if ambient is not None and ambient.pouch_sway and action == "none" and key == ("idle", 0):
            base = sway_accessory(base, ambient.pouch_sway, standing=True)
            if detail is not None:
                detail = sway_accessory(detail, ambient.pouch_sway, standing=True)
        elif grip is not None and abs(motion.sway) > .001:
            # The loose pouch follows the suspended feet while the strap stays attached.
            base = sway_accessory(base, motion.sway * 30)
        elif action in {'lift', 'land', 'none', 'work_breathe'} and abs(motion.sway) > .001:
            base = sway_accessory(base, -motion.sway * 8)
        detail_job = None
        detail_head = None
        if touch_pose is not None:
            base = self._warp_head(base, (96, 75, 100, 90),
                             (96 + touch_pose.x, 75 + touch_pose.y, 100, 90), floor=125)
        elif abs(head_offset) >= 0.015:
            offset = max(-3.0, min(3.0, head_offset))
            if detail is not None:
                detail = self._warp_head(detail, (96, 75, 100, 90), (96 + offset, 75, 100, 90), floor=125)
            base = self._warp_head(base, (96, 75, 100, 90), (96 + offset, 75, 100, 90), floor=125)
        elif parked is None and ambient is not None and gait_image is None:
            # Move the cap and leaf with the original head. Keep the lower
            # torso, diagonal strap and asymmetrical pouch anchored.
            head_x = ambient.head_x + ambient.heading * ambient.stride * 2.0
            head_y = ambient.head_y + abs(ambient.heading) * ambient.stride * 0.6
            if abs(head_x) + abs(head_y) >= 0.045:
                head = (96 + head_x, 75 + head_y, 100, 90)
                if detail is not None:
                    detail_head = head
                    if pose_worker is not None and not self.pose_worker_failed:
                        # Keep the decoded source until the paired layer has
                        # completed, so even this frame can fall back intact.
                        try:
                            matrix = (a, b, 2*c, d, e, 2*f)
                            if not self._smooth_edges and detail.size == (384, 416):
                                detail_job = _submit_gaze(pose_worker, detail, head, matrix)
                            else:
                                # Edge smoothing needs neighbouring pixels
                                # across the seam. Keep the full layer intact.
                                make_head = partial(self._warp_head, detail, (96, 75, 100, 90), head, floor=125)
                                detail_job = pose_worker.submit(_detail_gaze, make_head, matrix)
                        except Exception:
                            self._disable_parallel_pose()
                base = self._warp_head(base, (96, 75, 100, 90), head, floor=125)
        if (detail is not None and detail_head is None and action == "none"
                and pose_worker is not None and not self.pose_worker_failed):
            # The idle body still breathes with a stationary head. Its 2x
            # layer is independent of the 1x grip pose and contains no Tk
            # objects. Join it below before publishing or caching this frame.
            try:
                detail_job = pose_worker.submit(transform_pose, detail, detail.size, (a, b, 2*c, d, e, 2*f))
            except Exception:
                self._disable_parallel_pose()
        if prop is not None and 0 <= prop < len(self.props):
            base = base.copy()
            piece = self.props[prop]
            if action == "stow":
                progress = min(1.0, max(0.0, age / 0.65))
                progress = progress * progress * (3 - 2 * progress)
                size = max(8, round(48 * (1 - 0.7 * progress)))
                piece = piece.resize((size, size), Image.Resampling.LANCZOS)
                center_x, center_y = 96 - 36 * progress, 126 + 19 * progress
                base.alpha_composite(piece, (round(center_x - size / 2), round(center_y - size / 2)))
            else:
                x, y = prop_position or (96, 126)
                base.alpha_composite(piece, (round(x - piece.width / 2), round(y - piece.height / 2)))
        matrix = (a, b, c, d, e, f)
        if self._smooth_edges:
            rendered = transform_sprite(base, target.size, Image.Transform.AFFINE, matrix, smooth_edges=True)
        else:
            rendered = transform_pose(base, target.size, matrix)
        if gait_image is None and ambient is not None and ambient.stride >= 0.015:
            # Each step has a supported foot and a swinging foot. The mesh
            # reaches neither the pouch nor the other leg's inner seam.
            mesh = []
            for left, right in ((0, 38), (38, 64), (64, 96), (96, 128), (128, 154), (154, 192)):
                center = 64 if left < 96 else 128
                sign = 1 if center == 64 else -1
                step = max(0.0, sin(ambient.step_phase) * sign) * ambient.stride
                reach = cos(ambient.step_phase) * sign * ambient.heading * step * 5.0
                for top, bottom in ((158, 187), (187, 208)):
                    def step_point(x, y):
                        vertical = max(0.0, min(1.0, (y - 158) / 29.0))
                        lateral = max(0.0, 1.0 - abs(x - center) / 32.0)
                        blend = vertical * lateral
                        return x - reach * blend, y + step * 7.5 * blend
                    mesh.append(((left, top - 158, right, bottom - 158),
                                 (*step_point(left, top), *step_point(left, bottom),
                                  *step_point(right, bottom), *step_point(right, top))))
            apply_foot_mesh(rendered, mesh)
        elif motion.stride > 0.01 or motion.lift > 0.01 or motion.kick > 0.01 or cup_tuck > 0:
            # Opposite feet move around a fixed waist; the body is never duplicated.
            mesh = []
            foot_drag = motion.sway * 36 if grip is not None else 0.0
            bands = ((0, 96, 1), (96, 192, -1))
            if cup_tuck > 0:
                bands = ((0, 56, 1), (56, 96, 1), (96, 134, -1), (134, 192, -1))
            for left, right, sign in bands:
                foot = max(0.0, sin(motion.phase) * sign) * motion.stride * 3
                foot += sin(t * 8 + sign) * motion.lift * 0.8
                tuck = cup_tuck * (5.6 if sign == 1 else 7.8)
                for top, bottom in ((158, 187), (187, 208)):
                    def point(x, y):
                        influence = max(0.0, min(1.0, (y - 158) / 29))
                        center_fade = abs(x - 96) / 96
                        selected = sign == (1 if motion.kick_direction < 0 else -1)
                        kick = motion.kick * influence * center_fade if selected else 0.0
                        tucked = tuck * influence * min(1.0, abs(x - 96) / 28)
                        return (x - foot_drag * influence * center_fade - motion.kick_direction * 6 * kick,
                                y + foot * influence * center_fade + tucked + 2 * kick)
                    mesh.append(((left, top - 158, right, bottom - 158),
                                 (*point(left, top), *point(left, bottom),
                                  *point(right, bottom), *point(right, top))))
            apply_foot_mesh(rendered, mesh)
        if using_track:
            bounds = rendered.getchannel("A").point(ALPHA_TABLE).getbbox()
            if bounds:
                shift = GROUND_Y - bounds[3]
                if shift and (planted or shift < 0):
                    grounded = Image.new("RGBA", rendered.size)
                    grounded.paste(rendered, (0, shift))
                    rendered = grounded
        if detail_job is not None:
            try:
                rendered.info["daily_detail"] = detail_job.result()
            except Exception:
                self._disable_parallel_pose()
                detail_job = None
        if detail_job is None and detail is not None:
            if detail_head is not None:
                detail = self._warp_head(detail, (96, 75, 100, 90), detail_head, floor=125)
            rendered.info["daily_detail"] = transform_pose(detail, detail.size, (a, b, 2*c, d, e, 2*f))
        self.alpha = rendered.getchannel("A")
        if self.dense_token is not None:
            self.last_dense_pose = rendered
        if idle_key is not None:
            rendered.info["lulu_render"] = idle_key
            if single_pose_idle and len(self.idle_cache) >= 48:
                victim = min(self.idle_cache, key=lambda k: breath_span(k) if k[-1] == self.use_detail else -1.)
                del self.idle_cache[victim]
            self.idle_cache[idle_key] = rendered
            while len(self.idle_cache) > 48:
                self.idle_cache.popitem(last=False)
        return rendered
