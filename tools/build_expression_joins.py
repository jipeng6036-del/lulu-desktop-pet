"""Rebuild standard-resolution expression transitions from Lulu's own poses.

Run from the project root. The originals are retained with the art sources,
and the output directory must be new. Nothing in the runtime is overwritten.
"""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


WIDTH, HEIGHT, COLUMNS = 192, 208, 8
WAVE = "join-happy-waiting"
TEARS = "join-waiting-crying"
POUCH_JOINS = ("join-waiting-thinking", "join-crying-thinking", "join-waiting-failed",
               "join-crying-failed", "join-waiting-talking", "join-thinking-waiting")


def cell(index):
    x, y = index % COLUMNS * WIDTH, index // COLUMNS * HEIGHT
    return x, y, x + WIDTH, y + HEIGHT


def offset(pose, x, y):
    shifted = Image.new("RGBA", pose.size)
    shifted.paste(pose, (x, y))
    return shifted


def inset(frame, pose, outline, softness):
    """Feather in premultiplied colour. Keep untouched pixels byte-exact."""
    mask = Image.new("L", frame.size)
    ImageDraw.Draw(mask).polygon(outline, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(softness))
    edge = Image.composite(pose.convert("RGBa"), frame.convert("RGBa"), mask).convert("RGBA")
    result = Image.composite(edge, frame, mask.point(lambda v: 255 if v else 0))
    return Image.composite(pose, result, mask.point(lambda v: 255 if v == 255 else 0))


def close_paws(group, elbow):
    """Pass the waving hand over the pouch before settling both paws."""
    folded = group[5]
    shoulder = [(18, 65), (49, 68), (58, 94), (69, 100), (66, 106), (60, 106),
                (52, 103), (35, 101), (18, 98)]
    trousers = [(20, 153), (45, 155), (55, 165), (72, 167), (89, 166), (93, 173),
                (79, 186), (54, 187), (26, 188)]
    right = [(115, 103), (132, 98), (149, 88), (168, 88), (171, 179),
             (147, 178), (134, 164), (124, 144), (112, 132), (116, 122), (123, 111)]

    arm = [(25, 93), (48, 92), (61, 97), (72, 114), (80, 116), (86, 124), (85, 134),
           (90, 141), (89, 151), (85, 159), (73, 167), (25, 166)]
    chest = [(76, 110), (85, 110), (95, 107), (103, 119), (88, 137), (75, 135),
             (73, 130), (76, 126)]
    bent = inset(group[3], offset(elbow, -3, -4), arm, 1.75)
    bent = inset(bent, group[3], chest, 3.35)
    bent = inset(bent, folded, shoulder, 1.7)
    bent = inset(bent, folded, trousers, 1.45)
    group[3] = inset(bent, offset(folded, 3, 0), right, 1.2)

    hand = [(26, 85), (44, 85), (55, 96), (71, 103), (91, 105), (97, 122), (93, 133),
            (92, 142), (88, 157), (72, 170), (52, 173), (25, 172)]
    near = inset(group[4], offset(folded, -2, 0), hand, 1.1)
    # The cheek has not followed the paw's two-pixel movement yet.
    cheek = [(30, 70), (55, 70), (62, 96), (56, 102), (32, 102)]
    near = inset(near, offset(folded, -1, 0), cheek, 2)
    near = inset(near, folded, trousers, 1.45)
    group[4] = inset(near, offset(folded, 1, 0), right, 1.2)


def lower_paws(group):
    """Keep the pouch intact as the head turns and the paws drop together."""
    chest = [(22, 91), (51, 95), (68, 103), (90, 108), (106, 108), (128, 96),
             (160, 92), (168, 172), (28, 172)]
    group[1] = inset(group[1], group[0], chest, 1.45)
    group[2] = inset(group[2], offset(group[0], 0, -1), chest, 1.45)
    sides = [(26, 109), (55, 106), (75, 118), (97, 120), (123, 113), (140, 103),
             (158, 102), (159, 172), (139, 172), (119, 162), (93, 165), (74, 168),
             (58, 169), (44, 170), (21, 168)]
    group[3] = inset(group[3], offset(group[5], 0, -1), sides, 1.25)
    group[4] = inset(group[4], group[5], sides, 1.25)


def pass_pouch(group, name, bank, elbow):
    """Keep the pouch face intact while the forearms pass in front of it."""
    _, before, after = name.split("-")
    # The other crying anchors have both hands down already.
    if before == "crying" and bank not in (1, 2):
        return
    original = group.copy()
    start, end = group[0], group[6]
    chest = [(24, 94), (47, 94), (61, 103), (83, 111), (111, 111), (133, 98), (161, 91),
             (168, 166), (138, 167), (117, 162), (83, 168), (46, 171), (25, 165)]
    left = [(22, 93), (46, 94), (60, 103), (74, 111), (84, 116), (95, 119), (96, 134),
            (94, 153), (85, 166), (64, 168), (54, 159), (24, 158)]
    right = [(110, 118), (119, 110), (135, 99), (166, 92), (166, 160), (134, 157),
             (122, 154), (108, 134)]
    shoulders = [(24, 96), (47, 96), (61, 104), (79, 113), (86, 116), (104, 116),
                 (118, 111), (135, 99), (161, 94), (165, 161), (126, 159), (90, 158),
                 (81, 166), (61, 169), (51, 160), (26, 160)]

    def place(index, pose, outline, dx=0, dy=0, softness=1.4):
        group[index] = inset(group[index], offset(pose, dx, dy), outline, softness)

    def reach(index, pose, inward, up):
        # Thinking uses its own authored hand on the cheek throughout.
        place(index, pose, left, inward, -up)
        if "thinking" not in (before, after):
            place(index, pose, right, -inward, -up)

    if before == "waiting":
        place(1, start, chest)
        place(2, start, chest, -1, -1)
    if after == "waiting":
        reach(2, start, 3, 2)
        place(3, end, chest, -1)
        place(3, elbow, left, 1, -2)
        place(4, end, chest, -2, -1)
        place(5, end, chest, -1)
    else:
        place(3, elbow, left if after == "thinking" else shoulders, -2 if before == "crying" else -1, -2)
        reach(4, end, 2 if after == "thinking" else 4, 2)
        reach(5, end, 1 if after == "thinking" else 2, 1)
        hem = [(16, 157), (57, 157), (66, 169), (82, 169), (95, 164), (130, 158),
               (163, 158), (160, 175), (19, 175)]
        place(5, end, hem, 0, -1, 1.35)

    # The raised-arm pose is the clean plate for the visible waistband.
    waist = [(21, 151), (55, 153), (64, 167), (77, 169), (89, 163)]
    if after == "thinking":
        waist += [(110, 166), (111, 173), (21, 173)]
    else:
        waist += [(123, 157), (136, 155), (170, 154), (173, 173), (21, 173)]
    cheek = [(123, 80), (169, 80), (164, 109), (134, 112), (122, 107)]
    for i in range(1, 6):
        if group[i] is original[i]:
            continue
        if 2 <= i <= 4:
            place(i, end if after == "waiting" else start, waist, softness=1.75)
        if (before if i < 3 else after) != "thinking":
            place(i, start if i < 3 else end, cheek, softness=2.45)
        if i == 3 and "thinking" in (before, after):
            # Soften the crease behind the bent paw using the unobstructed
            # chest in the thinking pose. Preserve the fingertips and strap.
            fold = [(65, 112), (73, 112), (86, 116), (91, 122), (85, 129), (76, 130), (72, 122)]
            place(i, start if before == "thinking" else end, fold, softness=3.25)
        if i == 3 and before == "waiting" and after in ("failed", "talking"):
            side = [(129, 141), (158, 140), (158, 162), (125, 163)]
            place(i, start, side, -1, 0, 1.6)
        # Never transfer a mouth, tear or foot from a donor pose.
        for box in ((0, 0, WIDTH, 91), (78, 83, 115, 109), (0, 177, WIDTH, HEIGHT)):
            group[i].paste(original[i].crop(box), box)


def build(root, output):
    clips = root / "assets/lulu/clips"
    sources = root / "docs/motion22-art"
    manifest = json.loads((clips / "manifest.json").read_text(encoding="utf-8"))
    specs = manifest["clips"]
    if manifest["columns"] != COLUMNS or manifest["size"] != [WIDTH, HEIGHT] or manifest["fps"] != 30:
        raise ValueError("Unexpected motion layout")
    with Image.open(clips / specs["expression-failed"]["file"]) as atlas:
        elbow = atlas.crop(cell(15)).convert("RGBA")
    output.mkdir(parents=True)
    for name in (WAVE, TEARS, *POUCH_JOINS):
        filename = name + ("-motion4.webp" if name in POUCH_JOINS else "-motion14.webp")
        if specs[name]["file"] != filename or specs[name]["frames"] != 35:
            raise ValueError(f"Unexpected transition: {name}")
        with Image.open(sources / ("original-" + filename)) as original:
            if original.size != (WIDTH * COLUMNS, HEIGHT * 5):
                raise ValueError(f"Unexpected sheet size: {name}")
            atlas = original.convert("RGBA")
        for start in range(0, 35, 7):
            group = [atlas.crop(cell(start+i)) for i in range(7)]
            if name == WAVE:
                close_paws(group, elbow)
            elif name == TEARS:
                lower_paws(group)
            else:
                pass_pouch(group, name, start // 7, elbow)
            for index in range(1, 6):
                atlas.paste(group[index], cell(start+index))
        with (output / filename).open("xb") as stream:
            atlas.save(stream, format="WEBP", lossless=True, exact=True, method=4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(Path.cwd(), parser.parse_args().output)
