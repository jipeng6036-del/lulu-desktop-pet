"""Display-only corrections for the local expression atlases."""

from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter


# Some 2x expression frames retain the outline of the neutral portrait.
# The matching 1x frame has the correct expression and raised arm.
_BROW = (126, 90, 252, 140)
_RIGHT_BROW = (190, 90, 252, 140)
_MUZZLE = (154, 166, 222, 220)
_FACE_FUR = (70, 68, 310, 268)
_RAISED_PAW = (202, 220, 300, 344)
_CHEEK_ARM = (162, 146, 322, 334)
_SMILE = (142, 152, 234, 224)
_CLOSED_EYES = (86, 68, 268, 158)
_POUCH_BLINK = (82, 262, 170, 316)
_REPAINT = {_CHEEK_ARM, _SMILE, _CLOSED_EYES, _POUCH_BLINK}
_EXPRESSION_PATCHES = {
    "expression-failed": (_BROW, _MUZZLE, _RAISED_PAW, _FACE_FUR),
    "expression-crying": (_BROW, _MUZZLE, _RAISED_PAW, _FACE_FUR),
    "expression-angry": (_BROW, _MUZZLE, _FACE_FUR),
    "expression-thinking": (_RIGHT_BROW, _MUZZLE, _RAISED_PAW),
    "expression-talking": (_RAISED_PAW,),
}
LONG_EXPRESSIONS = frozenset({"expression-angry", "expression-thinking", "expression-waiting"})
PREPARED_EXPRESSIONS = LONG_EXPRESSIONS | {"expression-crying", "expression-failed"}
SINGLE_BODY_EXPRESSIONS = frozenset({
    "expression-crying", "expression-failed", "expression-happy", "expression-talking",
    "expression-thinking", "expression-angry",
    # The six transitions retain the actual waving wrist on their first
    # frame, including the same one-pixel fringe at fractional scales.
    "join-happy-waiting", "join-happy-crying", "join-happy-angry", "join-happy-thinking",
    "join-happy-talking", "join-happy-failed",
})
_FUR_RED = [max(0, min(255, (v-194)*9)) for v in range(256)]
_FUR_GREEN = [max(0, min(255, (v-65)*10)) for v in range(256)]
_FUR_BLUE = [max(0, min(255, (158-v)*7)) for v in range(256)]
_SIDE_RED = [max(0, min(255, (v-145)*10)) for v in range(256)]
_SIDE_GREEN = [max(0, min(255, (v-32)*17)) for v in range(256)]
_INTERIOR = [max(0, min(255, (v-192)*5)) for v in range(256)]
_FINE_TEXTURE = [128 + max(-4, min(4, round(.68*(v-128)))) for v in range(256)] * 4


@lru_cache(maxsize=10)
def _expression_area(box, speaking=False):
    if box == _FACE_FUR:
        # Cover the full patch edge below the mouth and between the brows.
        # Let the original cheek colour take over before the outer contour.
        mask = Image.new("L", (384, 416))
        draw = ImageDraw.Draw(mask)
        draw.ellipse((115, 87, 265, 190), fill=255)
        draw.ellipse((105, 137, 274, 252), fill=255)
        return mask.filter(ImageFilter.GaussianBlur(9)).crop(box)

    left, top, right, bottom = box
    mask = Image.new("L", (right-left, bottom-top))
    draw = ImageDraw.Draw(mask)
    if box == _RAISED_PAW:
        # The speaking gesture crosses farther toward the middle of the
        # shorts. Keep the pufferfish pouch and the outside contour intact.
        points = ([(230, 236), (264, 238), (277, 308), (249, 339), (211, 337), (205, 293)] if speaking else
                  [(216, 232), (269, 222), (289, 259), (287, 315), (248, 342), (220, 308), (237, 278), (210, 265)])
        draw.polygon([(x-left, y-top) for x, y in points], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(5))
        # Fade out over the hem, before the first frame row of either shoe.
        fade = Image.new("L", (1, bottom-top))
        fade.putdata([min(255, max(0, (332-y)*22)) for y in range(top, bottom)])
        return ImageChops.multiply(mask, fade.resize(mask.size, Image.Resampling.NEAREST))
    if box == _CHEEK_ARM:
        points = [(178, 253), (234, 216), (259, 174), (288, 161), (309, 184),
                  (310, 300), (263, 331), (213, 298), (182, 276)]
        draw.polygon([(x-left, y-top) for x, y in points], fill=255)
    elif box == _SMILE:
        draw.ellipse((7, 7, 85, 67), fill=255)
    elif box == _CLOSED_EYES:
        for x in (135, 219):
            draw.ellipse((x-left-41, 6, x-left+41, 83), fill=255)
    elif box == _POUCH_BLINK:
        draw.ellipse((10, 6, 79, 46), fill=255)
    elif box in (_BROW, _RIGHT_BROW):
        for x in (155, 225):
            if x >= left:
                draw.ellipse((x-left-24, 6, x-left+24, 45), fill=255)
        if box == _RIGHT_BROW:
            # As the thinking pose tilts, the old arc moves up and left.
            draw.ellipse((0, 0, 42, 36), fill=255)
    else:
        draw.ellipse((5, 5, 63, 49), fill=255)
    return mask.filter(ImageFilter.GaussianBlur(4))


def expression_detail(base: Image.Image, detail: Image.Image) -> Image.Image:
    token = base.info.get("lulu_frame")
    areas = _EXPRESSION_PATCHES.get(token[0]) if token else None
    if token and token[0] == "idle-cheek" and 1 <= token[1] < 18:
        # The mouth closes before the smile. Lulu and the pouch blink
        # together only at the top of the gesture. Leave open eyes sharp.
        areas = (_CHEEK_ARM,)
        if token[1] >= 3:
            areas += (_SMILE if token[1] >= 11 else _MUZZLE,)
        if token[1] >= 16:
            areas += (_CLOSED_EYES, _POUCH_BLINK)
    if not areas or base.size != (192, 208) or detail.size != (384, 416):
        return detail
    output = detail.copy()
    source = base.convert("RGBa")
    for area in areas:
        arm = area == _RAISED_PAW
        shape = _expression_area(area, token[0] == "expression-talking")
        # Resize from the full frame so the Lanczos support at each crop's
        # boundary matches the source. Only restore colour, never alpha.
        patch = source.resize(shape.size, Image.Resampling.LANCZOS,
                              box=tuple(v//2 for v in area)).convert("RGBA")
        r, g, b, alpha = patch.split()
        weight = ImageChops.darker(shape, alpha.point(_INTERIOR))
        if area not in _REPAINT:
            # Protect moving pupils, dark lips, white highlights and tears.
            warm = ImageChops.darker(g.point(_SIDE_GREEN if arm else _FUR_GREEN), b.point(_FUR_BLUE))
            fur = ImageChops.darker(r.point(_SIDE_RED if arm else _FUR_RED), warm)
            weight = ImageChops.darker(weight, fur)
        if area == _FACE_FUR:
            # Restore just the fine texture from the cleaned pose. Limiting
            # its amplitude keeps old contour lines out of the new colour.
            high = output.crop(area)
            texture = ImageChops.subtract(high, high.filter(ImageFilter.GaussianBlur(1.25)), offset=128)
            patch = ImageChops.add(patch, texture.point(_FINE_TEXTURE), offset=-128)
        patch.putalpha(detail.crop(area).getchannel("A"))
        output.paste(patch, area[:2], weight)
    return output


@lru_cache(maxsize=2)
def _arm_mask(folded):
    if folded:
        area = (94, 196, 308, 340)
        points = [(107, 222), (132, 218), (185, 223), (217, 235), (272, 208), (293, 221),
                  (294, 307), (259, 326), (213, 306), (186, 275), (136, 275), (110, 280)]
    else:
        area = (180, 224, 300, 334)
        points = [(183, 248), (217, 224), (273, 224), (292, 257), (279, 311),
                  (254, 332), (236, 305), (217, 284), (186, 284)]
    left, top, right, bottom = area
    mask = Image.new("L", (right-left, bottom-top))
    ImageDraw.Draw(mask).polygon([(x-left, y-top) for x, y in points], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(4 if folded else 4.5))
    if folded:
        # Keep the pouch's face crisp below the tucked paw.
        mask.paste(0, (0, 280-top, 184-left, bottom-top))
    return area, mask


def _arm_patch(base, detail, *, folded):
    area, mask = _arm_mask(folded)
    original = detail.crop(area)
    source = base.resize(mask.size, Image.Resampling.LANCZOS, box=tuple(v//2 for v in area))
    weight = ImageChops.darker(mask, source.getchannel("A").point(_INTERIOR))
    source.putalpha(original.getchannel("A"))
    return area, Image.composite(source, original, weight)


def folded_paws(base: Image.Image, detail: Image.Image) -> Image.Image:
    """Use the matching pose for each intro frame, not the loop's anchor."""
    if base.size != (192, 208) or detail.size != (384, 416):
        return detail
    area, patch = _arm_patch(base, detail, folded=True)
    output = detail.copy()
    output.paste(patch, area[:2])
    return output


class WaitingArm:
    """The 2x waiting loop uses the standing portrait below row 224."""

    def __init__(self, standing: Image.Image, detail: Image.Image):
        self.area, self.patch = _arm_patch(standing, detail, folded=False)
        self.source = detail.crop(self.area).tobytes()

    def apply(self, detail: Image.Image) -> Image.Image:
        # Only replace the identical registered pixels. A different pose,
        # a fallback or a newer atlas must be allowed to move its own arm.
        if detail.size != (384, 416) or detail.crop(self.area).tobytes() != self.source:
            return detail
        output = detail.copy()
        output.paste(self.patch, self.area[:2])
        return output
