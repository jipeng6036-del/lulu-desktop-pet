from __future__ import annotations

from enum import Enum
from typing import NamedTuple


class GaitTargets(NamedTuple):
    hat_x: int
    hat_y: int
    nose_x: int
    nose_y: int
    head_x: int
    head_y: int
    pouch_x: int
    pouch_y: int


class TouchTargets(NamedTuple):
    hat_x: int
    hat_y: int
    nose_x: int
    nose_y: int
    head_x: int
    rind: bytes


_HAT_RADIUS = 20
_HAT_SIDE = 2*_HAT_RADIUS + 1


class HitZone(str, Enum):
    HEAD = "head"
    BODY = "body"
    POUCH = "pouch"
    PALM = "palm"


def _seated_progress(pose: tuple | None) -> float:
    if not isinstance(pose, (tuple, list)) or len(pose) != 2 or type(pose[1]) is not int:
        return 0.0
    name, frame = pose
    if name == "sleep-enter":
        return max(0.0,min(1.0,(frame-25)/15))
    if name == "sleep-loop":
        return 1.0
    if name == "wake":
        return max(0.0,min(1.0,(31-frame)/19))
    if name == "nest-enter":
        return max(0.0, min(1.0, (frame - 12) / 10))
    if name in {"nest-loop", "nest-settle", "nest-doze"}:
        return 1.0
    if name == "nest-wake":
        return max(0.0, min(1.0, (27 - frame) / 18))
    return 0.0


def is_hat(x: float, y: float, width: float, height: float, pose: tuple | None = None) -> bool:
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    if isinstance(pose, TouchTargets):
        dx = round(192*x/width) - pose.hat_x
        dy = round(208*y/height) - pose.hat_y
        if abs(dx) > _HAT_RADIUS or not -26 <= dy <= 16:
            return False
        # Above the fruit the only opaque pixels are its leaf and stem.
        # At the lower rim, distinguish orange peel from the yellow brow.
        if dy <= -8 or (dx/14)**2 + (dy/8)**2 <= 1:
            return True
        i = (dy+_HAT_RADIUS)*_HAT_SIDE+dx+_HAT_RADIUS
        if pose.rind[i] == 128:
            # One antialiased peel pixel is allowed directly next to solid
            # orange. The neighbouring yellow forehead stays a head touch.
            return pose.rind[i-1 if dx > 0 else i+1] == 255
        return pose.rind[i] == 255
    if isinstance(pose, GaitTargets):
        return ((192*x/width-pose.hat_x)/18)**2 + ((208*y/height-pose.hat_y)/14)**2 <= 1
    center_y = 0.15 + 28 / 208 * _seated_progress(pose)
    return ((x / width - 0.5) / 0.11) ** 2 + ((y / height - center_y) / 0.08) ** 2 <= 1


def is_nose(x: float, y: float, width: float, height: float, pose: tuple | None = None) -> bool:
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    px, py = x / width * 192, y / height * 208
    if isinstance(pose, (GaitTargets, TouchTargets)):
        return ((px-pose.nose_x)/13)**2+((py-pose.nose_y)/9)**2 <= 1
    center_y = 91 + 35 * _seated_progress(pose)
    return ((px - 96) / 13) ** 2 + ((py - center_y) / 9) ** 2 <= 1


def touch_ear_centers(image):
    """Locate the two raised ear tips on Lulu's 192x208 touch pose."""
    if image is None or image.size != (192, 208):
        return None, None
    # Both nuzzle films lean away from the idle hit regions. Measure around
    # the cheeks, then follow each side's visible contour toward the crown.
    mask = image.getchannel("A").point([0]*96 + [255]*160)
    cheeks = mask.crop((0, 73, 192, 100)).getbbox()
    if not cheeks:
        return None, None
    middle = (cheeks[0]+cheeks[2])//2
    pixels = mask.tobytes()
    rows = [pixels[i:i+192] for i in range(0, 110*192, 192)]

    def tip(side):
        edge = [row.find(255) if side < 0 else row.rfind(255) for row in rows]
        span = [(x-middle)*side if x >= 0 else 0 for x in edge]
        best = center = None
        for y in range(33, 96):
            d = span[y]
            if not 20 <= d <= 60 or d < max(span[y-3:y+4]):
                continue
            # An ear protrudes abruptly and turns back toward the face.
            # Ignore a one-pixel cheek step unless the upper edge is steep.
            rise = d-min(span[y-10:y])
            fall = d-min(span[y+1:y+14])
            if rise < 8 or fall < 1 or (rise < 15 and fall < 2):
                continue
            x = edge[y] - 5*side
            score = d+min(5, fall), -abs(y-48)
            if rows[y][x] and (best is None or score > best):
                best, center = score, (x, y)
        if center is None:
            return None
        # The outer edge is often nearly vertical. One extra pixel of
        # coverage must not move the tap and the flick down the whole ear.
        x, y = center
        top = bottom = y
        while top > y-8 and abs(edge[top-1]-edge[y]) <= 1 and rows[top-1][x]:
            top -= 1
        while bottom < y+8 and abs(edge[bottom+1]-edge[y]) <= 1 and rows[bottom+1][x]:
            bottom += 1
        return x, (top+bottom)//2

    return tip(-1), tip(1)


def touch_targets(image, ears) -> TouchTargets | None:
    """Find the orange and nose on the 1x pose the player actually touched."""
    left, right = ears
    if left is None or right is None:
        return None
    x, y = (left[0]+right[0])/2, (left[1]+right[1])/2
    tilt = (right[1]-left[1])/3
    hat_x, hat_y = round(x+tilt), round(y-13)
    # The orange swings a little farther than the ears when Lulu turns.
    # Resolve its outline only at press time, on the original 1x sprite.
    left, top = hat_x-24, hat_y-15
    crown = image.crop((left, top, left+49, top+31))
    rind = crown.getchannel("B").point([255]*108+[128]*36+[0]*112)
    rind.paste(0, mask=crown.getchannel("R").point([255]*179+[0]*77))
    rind.paste(0, mask=crown.getchannel("G").point([0]*186+[255]*70))
    rind.paste(0, mask=crown.getchannel("A").point([255]*96+[0]*160))
    box = rind.point([0]*255+[255]).getbbox()
    if box:
        x0, y0, x1, y1 = box
        if 20 <= x1-x0 <= 38 and 12 <= y1-y0 <= 30:
            hat_x, hat_y = left+(x0+x1)//2, top+(y0+y1)//2
    u, v = hat_x-left-_HAT_RADIUS, hat_y-top-_HAT_RADIUS
    outline = rind.crop((u, v, u+_HAT_SIDE, v+_HAT_SIDE)).tobytes()
    nose_x, nose_y = round(x-tilt), round(y+48)
    # The smile moves independently of the ears as the eyes reopen.
    # Only inspect the muzzle, below the eyes, and ignore transparent art.
    u, v = nose_x-21, nose_y-14
    muzzle = image.crop((u, v, u+43, v+29))
    if muzzle.getchannel("A").getextrema()[0] >= 96:
        ink = muzzle.getchannel("R").point([255]*180 + [0]*76).getbbox()
        if ink:
            x0, y0, x1, y1 = ink
            if 4 <= x1-x0 <= 20 and 2 <= y1-y0 <= 12:
                nose_x, nose_y = u+(x0+x1)//2, v+(y0+y1)//2
    # Turning shifts the features more than the skull itself.
    head_x = round((2*x + .4*hat_x + .6*nose_x)/3)
    return TouchTargets(hat_x, hat_y, nose_x, nose_y, head_x, outline)


def ear_at_edge(center, side: int) -> bool:
    """The outer half of the 20 px ear patch runs out of canvas."""
    return center is not None and (center[0] < 10 if side < 0 else center[0] > 182)


def ear_side(x: float, y: float, width: float, height: float, pose: tuple | None = None, *, centers=None) -> int:
    """Return the side of an ear. The caller checks the painted alpha."""
    if isinstance(pose, GaitTargets) or _seated_progress(pose) > 0:
        return 0
    px, py = x * 192 / width, y * 208 / height
    for side, center in zip((-1, 1), centers or ((59, 47), (134, 47))):
        if center is None:
            continue
        radius = 11 if centers is None else 9
        if ear_at_edge(center, side) and (px-center[0])*side > 0:
            radius = 10
        if (px-center[0])**2 + (py-center[1])**2 <= radius**2:
            return side
    return 0


def hit_zone(x: int, y: int, width: int, height: int, pose: tuple | None = None,
             *, pouch_invite: bool = False) -> HitZone:
    """Classify a click using normalized coordinates so it scales with the window."""
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")

    normalized_x = x / width
    normalized_y = y / height
    if isinstance(pose,GaitTargets):
        px,py=normalized_x*192,normalized_y*208
        if pose.pouch_x>=0 and ((px-pose.pouch_x)/19)**2+((py-pose.pouch_y)/15)**2<=1:
            return HitZone.POUCH
        if is_hat(x,y,width,height,pose) or is_nose(x,y,width,height,pose):
            return HitZone.HEAD
        return HitZone.HEAD if ((px-pose.head_x)/55)**2+((py-pose.head_y)/45)**2<=1 else HitZone.BODY
    seated = _seated_progress(pose)
    if seated > 0:
        px, py = normalized_x * 192, normalized_y * 208
        if ((px - 60 - 31 * seated) / 22) ** 2 + ((py - 145 - 18 * seated) / 17) ** 2 <= 1:
            return HitZone.POUCH
        if ((px - 96) / 62) ** 2 + ((py - 66 - 35 * seated) / 56) ** 2 <= 1:
            return HitZone.HEAD
        return HitZone.BODY

    if isinstance(pose, TouchTargets):
        if is_hat(x, y, width, height, pose) or is_nose(x, y, width, height, pose):
            return HitZone.HEAD
        px, py = normalized_x*192, normalized_y*208
        cy = .4*pose.hat_y + .6*pose.nose_y
        # The far cheek stays broad as Lulu turns. Leave the lower edge
        # alone so that the shoulder and pouch remain independently usable.
        cheek = 72 <= py <= 106 and (px-pose.head_x)*(pose.nose_x-pose.head_x) < 0
        if ((px-pose.head_x)/(64 if cheek else 62))**2 + ((py-cy)/56)**2 <= 1:
            return HitZone.HEAD
    elif ((normalized_x - 0.5) / 0.32) ** 2 + ((normalized_y - 0.32) / 0.27) ** 2 <= 1:
        return HitZone.HEAD
    if pouch_invite:
        # During the invitation the pufferfish follows the paw down and
        # slightly left. The normal, generous standing target includes shorts.
        frame = pose[1] if pose and pose[0] == "feed-open" else 0
        down = max(0., min(1., (frame-8)/15))
        px, py = normalized_x*192, normalized_y*208
        body = ((px-65.5+4*down)/17.5)**2 + ((py-149-8*down)/15.5)**2
        fin = ((px-80.5+6*down)/5.)**2 + ((py-146-6*down)/5.5)**2
        return HitZone.POUCH if min(body, fin) <= 1 else HitZone.BODY
    if 0.19 <= normalized_x <= 0.48 and 0.58 <= normalized_y <= 0.83:
        return HitZone.POUCH
    return HitZone.BODY
