"""Pack selected base atlases into deterministic, pixel-identical WebP pages."""

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lulu_pet.clip_library import ClipLibrary


NAMES = ("act-balance", "sleep-enter", "sleep-loop", "wake", "rest-stretch", "look-far",
         "gait-left", "gait-right", "nuzzle-to-lift")


def build_pages(assets: Path, output: Path, name: str):
    library = ClipLibrary(assets)
    spec = library.specs[name]
    source = spec["file"]
    frames = library._decode(name, source, spec["frames"])
    filename = Path(source).stem + "-pages.zip"
    output.mkdir(parents=True, exist_ok=True)
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for index, frame in enumerate(frames):
            page = BytesIO()
            frame.save(page, format="WEBP", lossless=True, method=2, exact=True)
            archive.writestr(ZipInfo(f"{index}.webp"), page.getvalue())
    with ZipFile(data) as archive:
        for index, frame in enumerate(frames):
            with Image.open(BytesIO(archive.read(f"{index}.webp"))) as decoded:
                if decoded.size != frame.size or decoded.convert("RGBA").tobytes() != frame.tobytes():
                    raise ValueError(f"Pixel mismatch in {name} frame {index}")
    path = output / filename
    with path.open("xb") as stream:
        stream.write(data.getbuffer())
    return {"file": source, "frames": len(frames), "pages": filename,
            "sha256": hashlib.sha256(data.getbuffer()).hexdigest(), "bytes": len(data.getbuffer())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh directory for the verified page archives")
    args = parser.parse_args()
    print(json.dumps({name: build_pages(ROOT/"assets/lulu/clips", args.output, name) for name in NAMES}, indent=2))
