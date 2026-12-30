"""Per-monitor work areas. Coordinates use the same DPI context as the Tk process."""

from __future__ import annotations

from dataclasses import dataclass
import os
import sys

from lulu_pet.movement import Point


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def contains(self, point: Point) -> bool:
        return self.x <= point.x < self.right and self.y <= point.y < self.bottom

    def overlap(self, other: Rect) -> int:
        width = min(self.right, other.right) - max(self.x, other.x)
        height = min(self.bottom, other.bottom) - max(self.y, other.y)
        return max(0, width) * max(0, height)

    def clamp(self, point: Point, width: int = 0, height: int = 0) -> Point:
        return Point(round(max(self.x, min(point.x, max(self.x, self.right-width)))),
                     round(max(self.y, min(point.y, max(self.y, self.bottom-height)))))


def beside_pet(work: Rect, actor: Rect, width: int, height: int, *, gap=8, targets=(),
               previous: Rect | None = None) -> Point:
    """Prefer above or below Lulu. Use the sides or corners on short displays."""
    middle = actor.x + (actor.width-width)//2
    center = actor.y + (actor.height-height)//2
    top, bottom = actor.y-height-gap, actor.bottom+gap
    left, right = actor.x-width-gap, actor.right+gap
    choices = ((middle, top), (middle, bottom), (left, center), (right, center),
               (left, top), (right, top), (left, bottom), (right, bottom),
               (work.x, work.y), (work.right-width, work.y),
               (work.x, work.bottom-height), (work.right-width, work.bottom-height))
    if previous is not None:
        # Keep following on the same side while it still fits. A one-pixel
        # step can otherwise send the hovered controls across the screen.
        if previous.right <= actor.x:
            choices = ((left, center), *choices)
        elif previous.x >= actor.right:
            choices = ((right, center), *choices)
        elif previous.bottom <= actor.y:
            choices = ((middle, top), *choices)
        elif previous.y >= actor.bottom:
            choices = ((middle, bottom), *choices)

    def penalty(point):
        card = Rect(point.x, point.y, width, height)
        blocked = sum(card.contains(Point(t.x+t.width//2, t.y+t.height//2)) for t in targets)
        return blocked, sum(card.overlap(zone) for zone in targets), card.overlap(actor)

    return min((work.clamp(Point(x, y), width, height) for x, y in choices), key=penalty)


@dataclass(frozen=True)
class Display:
    id: str
    work: Rect
    panel: Rect
    scale: float = 1.0
    primary: bool = False

    def sprite_size(self, percent: int) -> tuple[int, int]:
        factor = self.render_scale(percent)
        return round(192 * factor), round(208 * factor)

    def render_scale(self, percent: int) -> float:
        return min(self.scale*percent/100,max(0.1,(self.work.width-16)/192),max(0.1,(self.work.height-16)/208))


@dataclass(frozen=True)
class DesktopRegion:
    displays: tuple[Display, ...]

    def __post_init__(self) -> None:
        if not self.displays or any(d.work.width <= 0 or d.work.height <= 0 for d in self.displays):
            raise ValueError("At least one nonempty display is required")

    @property
    def primary(self) -> Display:
        return next((d for d in self.displays if d.primary), self.displays[0])

    @property
    def signature(self) -> tuple:
        return tuple((d.id,d.work,d.panel,d.scale,d.primary) for d in self.displays)

    def display(self, identifier: str | None) -> Display:
        return next((d for d in self.displays if d.id == identifier), self.primary)

    def for_point(self, point: Point) -> Display:
        inside = next((d for d in self.displays if d.work.contains(point)), None)
        if inside is not None:
            return inside
        def distance(display: Display) -> float:
            nearest = display.work.clamp(point)
            return (nearest.x-point.x)**2 + (nearest.y-point.y)**2
        return min(self.displays, key=distance)

    def for_window(self, origin: Point, width: int, height: int) -> Display:
        return self.for_point(Point(origin.x+width//2, origin.y+height//2))

    def contains_window(self, point: Point, width: int, height: int) -> bool:
        return any(d.work.x <= point.x and d.work.y <= point.y
                   and point.x+width <= d.work.right and point.y+height <= d.work.bottom for d in self.displays)

    def clamp(self, point: Point, width: int, height: int, lock_id: str | None = None) -> Point:
        display = self.display(lock_id) if lock_id else self.for_window(point,width,height)
        return display.work.clamp(point,width,height)


def enable_dpi_awareness() -> None:
    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass


def map_legacy_position(point: Point, legacy: DesktopRegion, current: DesktopRegion) -> Point:
    previous=legacy.for_point(point)
    target=current.display(previous.id)
    return Point(round(target.panel.x+(point.x-previous.panel.x)*target.panel.width/previous.panel.width),
                 round(target.panel.y+(point.y-previous.panel.y)*target.panel.height/previous.panel.height))


def legacy_displays() -> DesktopRegion:
    if os.name != "nt":
        return enumerate_displays()
    import ctypes
    user=ctypes.windll.user32
    try:
        user.SetThreadDpiAwarenessContext.argtypes=[ctypes.c_void_p]
        user.SetThreadDpiAwarenessContext.restype=ctypes.c_void_p
        previous=user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-1))
    except AttributeError:
        return enumerate_displays()
    try:
        return enumerate_displays()
    finally:
        if previous:user.SetThreadDpiAwarenessContext(previous)


def enumerate_displays(fallback_width: int = 1920, fallback_height: int = 1080) -> DesktopRegion:
    if sys.platform == "darwin":
        from lulu_pet.macos import displays

        region = displays()
        if region is not None:
            return region
    if os.name != "nt":
        rect=Rect(0,0,fallback_width,fallback_height)
        return DesktopRegion((Display("primary",rect,rect,1,True),))
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_=[("size",wintypes.DWORD),("monitor",wintypes.RECT),("work",wintypes.RECT),
                  ("flags",wintypes.DWORD),("device",wintypes.WCHAR*32)]

    user=ctypes.WinDLL("user32",use_last_error=True)
    user.GetMonitorInfoW.argtypes=[wintypes.HMONITOR,ctypes.POINTER(MonitorInfo)]
    user.GetMonitorInfoW.restype=wintypes.BOOL
    try:
        user.GetThreadDpiAwarenessContext.restype=ctypes.c_void_p
        user.GetAwarenessFromDpiAwarenessContext.argtypes=[ctypes.c_void_p]
        aware=user.GetAwarenessFromDpiAwarenessContext(user.GetThreadDpiAwarenessContext()) > 0
    except AttributeError:
        aware=False
    found=[]
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HMONITOR,wintypes.HDC,
                                    ctypes.POINTER(wintypes.RECT),wintypes.LPARAM)

    def visit(handle, dc, rect, data):
        info=MonitorInfo()
        info.size=ctypes.sizeof(info)
        if not user.GetMonitorInfoW(handle,ctypes.byref(info)):
            return True
        def area(value):
            return Rect(value.left,value.top,value.right-value.left,value.bottom-value.top)
        scale=1.0
        if aware:
            try:
                x,y=wintypes.UINT(),wintypes.UINT()
                dpi=ctypes.windll.shcore.GetDpiForMonitor
                dpi.argtypes=[wintypes.HMONITOR,ctypes.c_int,ctypes.POINTER(wintypes.UINT),ctypes.POINTER(wintypes.UINT)]
                if dpi(handle,0,ctypes.byref(x),ctypes.byref(y)) == 0:
                    scale=max(0.5,min(4.0,x.value/96))
            except (AttributeError,OSError):
                pass
        found.append(Display(info.device,area(info.work),area(info.monitor),scale,bool(info.flags&1)))
        return True

    callback=callback_type(visit)
    user.EnumDisplayMonitors.argtypes=[wintypes.HDC,ctypes.POINTER(wintypes.RECT),callback_type,wintypes.LPARAM]
    if not user.EnumDisplayMonitors(None,None,callback,0) or not found:
        rect=Rect(0,0,fallback_width,fallback_height)
        found=[Display("primary",rect,rect,1,True)]
    return DesktopRegion(tuple(found))
