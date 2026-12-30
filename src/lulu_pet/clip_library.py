"""Bounded lazy cache for pre-baked, transparent, continuous animation atlases."""

from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import Future
from dataclasses import dataclass
import json
from io import BytesIO
from zipfile import ZipFile, BadZipFile
import logging
from pathlib import Path
from threading import Lock
import time
from weakref import ref
import zlib

from lulu_pet.interaction import GaitTargets

from PIL import Image


LOGGER=logging.getLogger(__name__)
PREPARED_FRAME_LIMIT = 192
PAGE_ARCHIVE_LIMIT = 4
PAGE_CACHE_LIMIT = 18
RECHECK_SECONDS = 5


@dataclass(frozen=True)
class _ExpectedAtlas:
    key: tuple[str, str, int]
    stamp: tuple
    future: Future


class _DetailArchives:
    """Share only archive health between readers, never their images or open files."""

    def __init__(self):
        self._lock = Lock()
        self._changes = {}
        self.failures = 0

    def failed(self, file, version, signature):
        with self._lock:
            current = self._changes.get(file)
            if current is None or current[0] == version and current[1] is None:
                self._changes[file] = version + 1, signature, time.monotonic() + RECHECK_SECONDS
                self.failures += 1

    def changed(self, opened, versions):
        with self._lock:
            return [file for file in opened
                    if file in self._changes and versions.get(file, 0) != self._changes[file][0]]

    def read(self, file, stat, *, check=False):
        with self._lock:
            current = self._changes.get(file)
        if current is None:
            return 0, None
        version, failed, check_at = current
        if failed is None or not check and time.monotonic() < check_at:
            return version, failed
        # Never hold the cross-thread lock across I/O, including on recovery.
        signature = stat(file)
        with self._lock:
            if self._changes[file] is current:
                if signature != failed:
                    self._changes[file] = version + 1, None, 0
                else:
                    self._changes[file] = version, failed, time.monotonic() + RECHECK_SECONDS
            return self._changes[file][:2]


class ClipLibrary:
    def __init__(self, root: Path, cache_limit: int = 2, *, compact: bool = False,
                 page_cache_limit: int = PAGE_CACHE_LIMIT) -> None:
        self.root=root
        self.cache_limit=max(1,cache_limit)
        self.page_cache_limit = max(1, page_cache_limit)
        self.compact = compact
        self.cache=OrderedDict()
        self.prepared = {}
        self._expected = None
        self._retiring_read = None
        self.failed = {}
        self.specs={}
        self.pages=OrderedDict()
        self._page_archives: OrderedDict[str, ZipFile] = OrderedDict()
        self._opened_states = {}
        self._page_sources = {}
        self.unavailable_pages=set()
        self._broken_archives = {}
        self._detail_archives = _DetailArchives()
        self._detail_versions = {}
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
                # Stamp the file before opening it. Recording the path after a
                # decode error could blacklist a replacement we never read.
                self._opened_states[filename] = self._file_state(filename)
                archive = ZipFile(self.root / filename)
                self._page_archives[filename] = archive
                if len(self._page_archives) > PAGE_ARCHIVE_LIMIT:
                    retired, old = self._page_archives.popitem(last=False)
                    del self._opened_states[retired]
                    old.close()
            self._page_archives.move_to_end(filename)
            with Image.open(BytesIO(archive.read(f"{index}.webp"))) as im:
                if im.size != size:
                    raise ValueError("Unexpected motion frame size")
                frame=im.convert("RGBA")
        except (OSError, ValueError, KeyError, RuntimeError, EOFError, BadZipFile, zlib.error):
            self.unavailable_pages.add(filename)
            self._broken_archives[filename] = self._opened_states[filename]
            self._drop_archive(filename)
            return None
        frame.info["lulu_frame"]=(name,index)
        self.pages[key]=frame
        self.trim_pages(self.page_cache_limit)
        return frame

    def _drop_archive(self, filename):
        broken = self._page_archives.pop(filename, None)
        self._opened_states.pop(filename, None)
        if broken is not None:
            broken.close()
        # Drop both references, including partially filled loops.
        for key in tuple(self.pages):
            if key[0] == filename:
                del self.pages[key]
        for clip, cached in tuple(self.cache.items()):
            if isinstance(cached, dict) and self.specs[clip].get("pages") == filename:
                del self.cache[clip]

    def detail_reader(self):
        """Create a background reader that observes the same fallback decisions."""
        reader = ClipLibrary(self.root)
        reader._detail_archives = self._detail_archives
        return reader

    @property
    def detail_failures(self):
        return self._detail_archives.failures

    def release_stale_details(self):
        """Release failed handles even when the next pose uses a different ZIP."""
        for file in self._detail_archives.changed(self._page_archives, self._detail_versions):
            self._drop_archive(file)

    def detail_version(self, name, *, check=False):
        """Retire local handles and cached poses on their owning thread."""
        file = self.specs.get(name, {}).get("detail_pages")
        if not isinstance(file, str):
            return 0
        version, failed = self._detail_archives.read(file, self._file_state, check=check)
        if self._detail_versions.get(file, 0) != version:
            self._drop_archive(file)
            self._detail_versions[file] = version
            if failed is not None:
                self.unavailable_pages.add(file)
                self._broken_archives[file] = failed
            else:
                self.unavailable_pages.discard(file)
                self._broken_archives.pop(file, None)
                self.detail_failed.pop(name, None)
                if name == self.detail_key:
                    self.detail_key = self.detail_atlas = None
        return version

    def trim_pages(self, limit):
        """Retain the most recently used decoded poses, without reopening archives."""
        limit = max(0, limit)
        while len(self.pages) > limit:
            self.pages.popitem(last=False)

    def close(self) -> None:
        """Release cached page archives and decoded images."""
        self.cancel_expected()
        while self._page_archives:
            _, archive = self._page_archives.popitem()
            archive.close()
        self._opened_states.clear()
        self.pages.clear()
        self._page_sources.clear()
        self.cache.clear()
        self.prepared.clear()
        self.failed.clear()
        self.detail_failed.clear()
        self.unavailable_pages.clear()
        self._broken_archives.clear()
        self._detail_versions.clear()
        self._detail_archives = _DetailArchives()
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
        self.detail_version(name)
        spec=self.specs.get(name,{})
        file=spec.get("detail_file")
        if not file or (name in self.detail_failed and self._waiting_for_repair(name, detail=True)):
            return None
        count=spec["frames"]
        if type(index) is not int or not 0<=index<count:
            return None
        if self._broken_archives and name != self.detail_key:
            # The fallback atlas may have been evicted before the retry timer.
            self.detail_version(name, check=True)
        frame = self.detail_page(name, index)
        if frame is not None:
            return frame
        if name!=self.detail_key:
            # Keep the stamp of the atlas we tried, even if its replacement
            # becomes visible while Pillow is reporting a failed open.
            sources = self._source_state(name, True)
            try:
                if Path(file).name!=file or not file.endswith(".webp"):
                    raise ValueError("Invalid detail atlas filename")
                with Image.open(self.root/file) as image:
                    if image.size!=(384*self.columns,416*((count+self.columns-1)//self.columns)):
                        raise ValueError("Invalid detail atlas size")
                    self.detail_atlas=image.convert("RGBA")
                self.detail_key=name
            except (OSError,ValueError,TypeError):
                self.detail_failed[name] = time.monotonic()+RECHECK_SECONDS, sources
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
        if not isinstance(filename, str) or not filename:
            return None
        # A retry deadline can pass during a miss. Give a newly healthy
        # archive one read before considering a missing fallback atlas.
        for _ in range(2):
            version = self.detail_version(name)
            frame = self._page(name, index, filename, (384, 416))
            if frame is None and filename in self._broken_archives:
                self._detail_archives.failed(filename, version, self._broken_archives[filename])
            if self.detail_version(name) == version:
                return frame
            if filename in self.unavailable_pages:
                return None
        return None

    def count(self, name: str) -> int:
        return self.specs.get(name,{}).get("frames",0)

    def copy_loaded_frame(self, token):
        """Give a decoder its own pose without I/O or changing atlas recency."""
        name, index = token
        frames = self.prepared.get(name) or self.cache.get(name)
        if self.compact or not isinstance(frames, list) or not 0 <= index < len(frames):
            return None
        return frames[index].copy()

    def cancel_expected(self):
        if self._expected is not None:
            future = self._expected.future
            if not future.cancel() and not future.done():
                # The executor still owns this read. Keep its slot reserved
                # but never retain the completed pixels or adopt them later.
                self._retiring_read = ref(future)
            self._expected = None

    def reading_expression(self, name):
        planned = self._expected
        return planned is not None and planned.key[0] == name and not planned.future.done()

    def expect_expression(self, name, worker):
        """Read just the next atlas. Only frame() may admit it to the LRU."""
        if (worker is None or self.compact or name in self.cache or name in self.prepared
                or name in self.failed or not name.startswith(("join-", "expression-"))):
            return False
        spec = self.specs.get(name, {})
        file, count = spec.get("file"), spec.get("frames")
        if (spec.get("pages") or type(count) is not int or not 1 <= count <= 72
                or not isinstance(file, str) or Path(file).name != file or not file.endswith(".webp")):
            return False
        key = name, file, count
        previous = self._expected
        if previous is not None:
            if previous.key == key:
                return not previous.future.done()
            self.cancel_expected()
        if self._retiring_read is not None:
            retiring = self._retiring_read()
            if retiring is not None and not retiring.done():
                return False
            self._retiring_read = None
        stamp = self._file_state(file)
        try:
            future = worker.submit(self._decode, *key)
        except (OSError, RuntimeError):
            return False
        self._expected = _ExpectedAtlas(key, stamp, future)
        return True

    def _take_expected(self, name, file, count):
        planned = self._expected
        if planned is None or planned.key[0] != name:
            return None
        if planned.key != (name, file, count) or not planned.future.done():
            self.cancel_expected()
            return None
        self._expected = None
        if self._file_state(file) != planned.stamp:
            return None
        try:
            return planned.future.result()
        except Exception:
            # Foreground loading retains all normal validation, fallbacks
            # and repair checks. Failed speculation never marks a clip bad.
            return None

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
                    frames = self._take_expected(name, spec["file"], count)
                    if frames is None:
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
