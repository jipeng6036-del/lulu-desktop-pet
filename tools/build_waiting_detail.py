"""Build the 2x waiting loop from the matching two-paw pose.

Offline art tool. Run with Python 3.11, Pillow 13, numpy 2.4 and OpenCV 5,
using the project root as the working directory. The desktop pet loads only
the finished, lossless frames and has no OpenCV dependency.
"""

import argparse
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo

from PIL import Image


CLIP = "expression-waiting"
ENTRY = "notice-waiting"
BASENAME = CLIP + "-motion22-2x"


def ramp(size, start, end):
    source = Image.new("L", (1, size[1]))
    source.putdata([int(min(1, max(0, (y-start)/(end-start)))*255) for y in range(size[1])])
    return source.resize(size, Image.Resampling.NEAREST)


def registered_frames(clips):
    """Retain the head motion, anchoring the pouch and both hands together."""
    import cv2
    import numpy as np

    from lulu_pet.desktop_image import ALPHA_CUTOFF
    from lulu_pet.expression_art import folded_paws

    if (clips.count(CLIP), clips.count(ENTRY), clips.columns, clips.fps) != (72, 8, 8, 30):
        raise ValueError("Unexpected waiting clip layout")
    first = clips.frame(ENTRY, 7/clips.fps)
    portrait = clips.detail_frame((ENTRY, 7))
    if first is None or portrait is None:
        raise ValueError("The waiting entry needs both resolutions")
    portrait = folded_paws(first, portrait)
    body = ramp(first.size, 80, 100)
    chest = ramp(portrait.size, 170, 204)
    src = np.asarray(first.convert("RGBa"))
    hd = np.asarray(portrait.convert("RGBa"))

    def gray(image):
        return cv2.cvtColor(image[:, :, :3], cv2.COLOR_RGB2GRAY)

    ref = gray(src)
    y, x = np.indices(src.shape[:2], dtype=np.float32)
    top, left = np.indices(hd.shape[:2], dtype=np.float32)
    for i in range(clips.count(CLIP)):
        pose = clips.frame(CLIP, i/clips.fps)
        if pose is None:
            raise ValueError(f"Missing frame {i}")
        if i in (0, clips.count(CLIP)-1):
            if pose.tobytes() != first.tobytes():
                raise ValueError("The entry and the loop must share their end pose")
            yield portrait
            continue

        # The registration recipe follows docs/motion22-art/build_art.py,
        # using a matching start pose instead of the neutral portrait.
        pose = Image.composite(first, pose, body)
        low = np.asarray(pose.convert("RGBa"))
        flow = cv2.calcOpticalFlowFarneback(gray(low), ref, None, .5, 4, 13, 4, 5, 1.2, 0)
        proxy = cv2.remap(src, x+flow[:, :, 0], y+flow[:, :, 1], cv2.INTER_LINEAR)
        error = np.max(np.abs(proxy.astype(float)-low), axis=2)
        mask = Image.fromarray(np.uint8(np.clip((error-15)/45, 0, 1)*255))
        flow = cv2.resize(flow, portrait.size)*2
        rgba = cv2.remap(hd, left+flow[:, :, 0], top+flow[:, :, 1], cv2.INTER_CUBIC)
        moved = Image.frombytes("RGBa", portrait.size, rgba.tobytes()).convert("RGBA")
        moved = Image.composite(pose.resize(portrait.size, Image.Resampling.LANCZOS),
                                moved, mask.resize(portrait.size, Image.Resampling.BILINEAR))
        frame = Image.composite(portrait, moved, chest)

        # A subpixel ear motion can strand a single clickable dot when
        # Windows turns the soft edge into an opaque/transparent mask.
        alpha = np.array(frame.getchannel("A"))
        hits = (alpha >= ALPHA_CUTOFF).astype(np.uint8)
        neighbours = cv2.filter2D(hits, -1, np.ones((3, 3), np.uint8))
        isolated = (hits == 1) & (neighbours == 1)
        if isolated.any():
            alpha[isolated] = ALPHA_CUTOFF-1
            frame.putalpha(Image.fromarray(alpha))
        yield frame


def build(root: Path, output: Path):
    from lulu_pet.clip_library import ClipLibrary

    clips = ClipLibrary(root/"assets/lulu/clips")
    try:
        frames = list(registered_frames(clips))
    finally:
        clips.close()
    width, height = frames[0].size
    atlas = Image.new("RGBA", (width*clips.columns, height*(len(frames)//clips.columns)))
    output.mkdir(parents=True)
    options = dict(format="WEBP", lossless=True, exact=True, method=4)
    with ZipFile(output/(BASENAME+".zip"), "x") as archive:
        for i, image in enumerate(frames):
            block = BytesIO()
            image.save(block, **options)
            archive.writestr(ZipInfo(f"{i}.webp"), block.getvalue())
            atlas.paste(image, (i % clips.columns * width, i // clips.columns * height))
    with (output/(BASENAME+".webp")).open("xb") as stream:
        atlas.save(stream, **options)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new directory for the atlas and pages")
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd()/"src"))
    build(Path.cwd(), args.output)
