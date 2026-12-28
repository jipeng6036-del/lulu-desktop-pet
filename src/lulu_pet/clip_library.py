"""Bounded lazy cache for pre-baked, transparent, continuous animation atlases."""

from collections import OrderedDict
from collections.abc import Iterable
import json
from io import BytesIO
from zipfile import ZipFile, BadZipFile
import logging
from pathlib import Path
import time
import zlib

from lulu_pet.interaction import GaitTargets

from PIL import Image


LOGGER=logging.getLogger(__name__)
PREPARED_FRAME_LIMIT = 192
PAGE_ARCHIVE_LIMIT = 4
PAGE_CACHE_LIMIT = 18
RECHECK_SECONDS = 5


class ClipLibrary:
    def __init__(self, root: Path, cache_limit: int = 2, *, compact: bool = False,
                 page_cache_limit: int = PAGE_CACHE_LIMIT) -> None:
        self.root=root
        self.cache_limit=max(1,cache_limit)
        self.page_cache_limit = max(1, page_cache_limit)
        self.compact = compact
        self.cache=OrderedDict()
        self.prepared = {}
        self.failed = {}
        self.specs={}
        self.pages=OrderedDict()
        self._page_archives: OrderedDict[str, ZipFile] = OrderedDict()
        self._page_sources = {}
        self.unavailable_pages=set()
        self._broken_archives = {}
        self.detail_key=None
        self.detail_atlas=None
        self.detail_failed = {}
        self.fps=30
        self.columns=8
        try:
            data=json.loads((root/"manifest.json").read_text(encoding="utf-8"))
            if (data["version"] != 1 or data["size"] != [192,208] or data["fps"] != 30
                    or data["columns"] != 8 or not isinstance(data["clips"],dict)):
                raise ValueError("Unsupported continuous clip manifest")
            self.specs=data["clips"]
        except (OSError,ValueError,KeyError,TypeError) as error:
            LOGGER.warning("Continuous clips unavailable; using legacy poses: %s",error)

    def _page(self, name, index, filename, size):
        # On-demand images avoid decoding an entire gait on the Tk menu callback.
        if not isinstance(filename,str) or Path(filename).name != filename or filename in self.unavailable_pages:
            return None
        key=(filename,name,index)
        if key in self.pages:
            self.pages.move_to_end(key)
            return self.pages[key]
        try:
            archive = self._page_archives.get(filename)
            if archive is None:
                archive = ZipFile(self.root / filename)
                self._page_archives[filename] = archive
                if len(self._page_archives) > PAGE_ARCHIVE_LIMIT:
                    _, old = self._page_archives.popitem(last=False)
                    old.close()
            self._page_archives.move_to_end(filename)
            with Image.open(BytesIO(archive.read(f"{index}.webp"))) as im:
                if im.size != size:
                    raise ValueError("Unexpected motion frame size")
                frame=im.convert("RGBA")
        except (OSError, ValueError, KeyError, RuntimeError, EOFError, BadZipFile, zlib.error):
            self.unavailable_pages.add(filename)
            self._broken_archives[filename] = self._file_state(filename)
            broken = self._page_archives.pop(filename, None)
            if broken is not None:
                broken.close()
            # No frame from this archive can be reached while the atlas is
            # the fallback. Drop both references, including partially filled loops.
            for key in tuple(self.pages):
                if key[0] == filename:
                    del self.pages[key]
            for clip, cached in tuple(self.cache.items()):
                if isinstance(cached, dict) and self.specs[clip].get("pages") == filename:
                    del self.cache[clip]
            return None
        frame.info["lulu_frame"]=(name,index)
        self.pages[key]=frame
        self.trim_pages(self.page_cache_limit)
        return frame

    def trim_pages(self, limit):
        """Retain the most recently used decoded poses, without reopening archives."""
        limit = max(0, limit)
        while len(self.pages) > limit:
            self.pages.popitem(last=False)

    def close(self) -> None:
        """Release cached page archives and decoded images."""
        while self._page_archives:
            _, archive = self._page_archives.popitem()
            archive.close()
        self.pages.clear()
        self._page_sources.clear()
        self.cache.clear()
        self.prepared.clear()
        self.failed.clear()
        self.detail_failed.clear()
        self.unavailable_pages.clear()
        self._broken_archives.clear()
        self.detail_key = None
        self.detail_atlas = None

    def _file_state(self, file):
        try:
            info = (self.root / file).stat()
            return file, info.st_size, info.st_mtime_ns, info.st_ino
        except (OSError, ValueError):
            return file, None

    def _check_archive(self, file):
        # A bad ZIP may have been repaired before its fallback atlas was
        # evicted. Check the ZIP's own failure stamp on that cache miss.
        if isinstance(file, str) and file in self._broken_archives:
            if self._file_state(file) != self._broken_archives[file]:
                self.unavailable_pages.discard(file)
                del self._broken_archives[file]

    def _source_state(self, name, detail):
        spec = self.specs[name]
        sources = ("detail_pages", "detail_file") if detail else ("pages", "file", "fallback_file")
        state = []
        for key in sources:
            file = spec.get(key)
            if not isinstance(file, str) or not file or Path(file).name != file:
                continue
            state.append(self._file_state(file))
        return state

    def _waiting_for_repair(self, name, *, detail=False):
        # Only failed clips stat their sources, and only while requested.
        # Never reopen an unchanged broken atlas on the animation clock.
        failures = self.detail_failed if detail else self.failed
        retry_at, previous = failures[name]
        now = time.monotonic()
        if now < retry_at:
            return True
        if self._source_state(name, detail) == previous:
            failures[name] = now + RECHECK_SECONDS, previous
            return True
        del failures[name]
        if not detail:
            self._page_sources.pop(name, None)
        return False

    def hit_targets(self, token):
        if not token:
            return None
        name, index = token
        anchors = self.specs.get(name, {}).get("hit_targets", ())
        if 0 <= index < len(anchors):
            return GaitTargets(*anchors[index])
        return None

    def detail_frame(self, token):
        """Read source detail only for an unmodified sprite at a larger desktop scale."""
        if not isinstance(token,tuple) or len(token)!=2:
            return None
        name,index=token
        spec=self.specs.get(name,{})
        file=spec.get("detail_file")
        if not file or (name in self.detail_failed and self._waiting_for_repair(name, detail=True)):
            return None
        count=spec["frames"]
        if type(index) is not int or not 0<=index<count:
            return None
        if self._broken_archives and name != self.detail_key:
            self._check_archive(spec.get("detail_pages"))
        frame = self.detail_page(name, index)
        if frame is not None:
            return frame
        if name!=self.detail_key:
            try:
                if Path(file).name!=file or not file.endswith(".webp"):
                    raise ValueError("Invalid detail atlas filename")
                with Image.open(self.root/file) as image:
                    if image.size!=(384*self.columns,416*((count+self.columns-1)//self.columns)):
                        raise ValueError("Invalid detail atlas size")
                    self.detail_atlas=image.convert("RGBA")
                self.detail_key=name
            except (OSError,ValueError,TypeError):
                self.detail_failed[name] = time.monotonic()+RECHECK_SECONDS, self._source_state(name, True)
                return None
        x=index%self.columns*384
        y=index//self.columns*416
        return self.detail_atlas.crop((x,y,x+384,y+416))

    def detail_page(self, name: str, index: int) -> Image.Image | None:
        """Read a single authored detail page without loading an atlas on a miss."""
        spec = self.specs.get(name, {})
        filename = spec.get("detail_pages")
        count = spec.get("frames")
        if type(count) is not int or not 0 <= index < count:
            return None
        return self._page(name, index, filename, (384, 416)) if filename else None

    def count(self, name: str) -> int:
        return self.specs.get(name,{}).get("frames",0)

    def prepare(self, names: Iterable[str], *, frame_limit: int = PREPARED_FRAME_LIMIT) -> None:
        """Decode small, frequently entered clips before interactive playback."""
        remaining = frame_limit - sum(len(frames) for frames in self.prepared.values())
        for name in names:
            count = self.count(name)
            if self.specs.get(name,{}).get("pages"):
                continue
            if name in self.prepared or type(count) is not int or not 0 < count <= remaining:
                continue
            if self.frame(name, 0) is not None:
                self.prepared[name] = self.cache.pop(name)
                remaining -= count

    def _decode(self, name, file, count):
        if not isinstance(file, str) or Path(file).name != file or not file.endswith(".webp"):
            raise ValueError("Unsafe atlas filename")
        with Image.open(self.root / file) as atlas:
            expected = (192 * self.columns, 208 * ((count + self.columns - 1) // self.columns))
            if atlas.size != expected:
                raise ValueError("Unexpected atlas dimensions")
            atlas = atlas.convert("RGBA")
            frames = []
            for index in range(count):
                left, top = index % self.columns * 192, index // self.columns * 208
                frame = atlas.crop((left, top, left + 192, top + 208))
                if self.compact:
                    box = frame.getchannel("A").getbbox() or (0,0,1,1)
                    frame = frame.crop(box)
                    frame.info["origin"] = box[:2]
                frame.info["lulu_frame"] = (name, index)
                frames.append(frame)
        return frames

    def _base_page(self, name, spec, index, loop):
        filename = spec["pages"]
        source = spec.get("file")
        # Validate a replacement before either cache can serve it. A changed
        # source invalidates the page selection even with an open ZIP handle.
        identity = source, filename, spec["frames"]
        selection = self._page_sources.get(name)
        if selection is None or selection[0] != identity:
            self.cache.pop(name, None)
            usable = ("fallback_file" not in spec or
                      isinstance(source, str) and Path(source).name == source and (self.root / source).is_file())
            self._page_sources[name] = selection = identity, usable
        if not selection[1]:
            return None
        cached = self.cache.get(name)
        if cached is not None:
            if not isinstance(cached, dict):
                return None  # Already using a full atlas after a page failure.
            self.cache.move_to_end(name)
            if index in cached:
                return cached[index]
        elif self._broken_archives:
            self._check_archive(filename)
        frame = self._page(name, index, filename, (192, 208))
        if frame is None:
            self.cache.pop(name, None)
        elif loop and not self.compact and spec["frames"] > self.page_cache_limit and self.cache_limit > 0:
            # Fill long loops lazily under the same atlas budget. A small
            # rolling page cache alone would decode every frame on every lap.
            self.cache.setdefault(name, {})[index] = frame
            while len(self.cache) > self.cache_limit:
                self.cache.popitem(last=False)
        return frame

    def frame(self, name: str, age: float, loop: bool = False) -> Image.Image | None:
        if name not in self.specs or (name in self.failed and self._waiting_for_repair(name)):
            return None
        spec=self.specs[name]
        count=spec.get("frames")
        if spec.get("pages") and type(count) is int and 0<count<=180:
            index=max(0,int(age*self.fps+1e-6))
            index=index%count if loop else min(count-1,index)
            frame=self._base_page(name, spec, index, loop)
            if frame is not None:return frame
        if name not in self.prepared and not isinstance(self.cache.get(name), list):
            # A frame-indexed loop is not a complete atlas. It cannot be
            # indexed by list length when the caller disables page loading.
            self.cache.pop(name, None)
            try:
                spec=self.specs[name]
                count=spec["frames"]
                if type(count) is not int or not 1 <= count <= 180:
                    raise ValueError("Invalid atlas length")
                try:
                    frames = self._decode(name, spec["file"], count)
                except (OSError, ValueError, KeyError) as error:
                    if "fallback_file" not in spec:
                        raise
                    LOGGER.warning("Clip %s preferred atlas unavailable; using original atlas: %s", name, error)
                    frames = self._decode(name, spec["fallback_file"], count)
                self.cache[name]=frames
                while len(self.cache)>self.cache_limit:
                    self.cache.popitem(last=False)
            except (OSError,ValueError,KeyError,TypeError) as error:
                self.failed[name] = time.monotonic()+RECHECK_SECONDS, self._source_state(name, False)
                LOGGER.warning("Clip %s failed; using legacy pose: %s",name,error)
                return None
        frames = self.prepared.get(name)
        if frames is None:
            self.cache.move_to_end(name)
            frames = self.cache[name]
        index=max(0,int(age*self.fps+1e-6))
        index=index%len(frames) if loop else min(len(frames)-1,index)
        frame = frames[index]
        if not self.compact:
            return frame
        canvas = Image.new("RGBA",(192,208))
        canvas.paste(frame,frame.info["origin"])
        canvas.info["lulu_frame"] = frame.info["lulu_frame"]
        return canvas
