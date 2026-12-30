"""SkyHover's own mouse and keyboard, for working beside a person who uses the same PC.

Windows has one mouse pointer and one front window. A step is therefore done in the gentlest way the
program takes, also while the person only looks on or uses the same window:

1. sent straight to the program's window, which moves nothing and leaves the person's window in front;
2. pressed through Windows' accessibility interface;
3. with the real mouse and keyboard, borrowed for a moment while the person's hands are off, and given back.

Which programs take the first way is known by the kind of window. It is never tried out: a click that
is only noticed late would be done twice.

The same place knows which window SkyHover works in, and the one monitor it may use, if the user chose one.
"""

from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from ctypes import wintypes

Area = tuple[int, int, int, int]  # left, top, width, height

QUIET_S = 0.4  # hands off for this long before the mouse is borrowed
QUIET_KEYS_S = 0.9  # and this long after typing
BORROW_WAIT_S = 25.0
SHARED_WAIT_S = 3.0  # the same while they are in SkyHover's window, where a job is what they are waiting for
AWAY_S = 180.0  # somebody who has not touched the PC for this long is not using it
WATCH_S = 2.5  # a window that opens this soon after a step came from that step
WATCH_OPEN_S = 10.0  # programs take longer to start
CHAR_GAP_S = 0.004

# Windows that take clicks and the wheel sent to them while another window is in front. Tried on each:
# Chrome, Edge and Electron programs, Qt programs, Windows Forms. A web page only takes text while it is in front.
_TAKES_RE = re.compile(r"^(?:Chrome_RenderWidgetHostHWND$|Qt\d+QWindow|WindowsForms10\.)")
_TAKES_TEXT_RE = re.compile(r"^(?:Qt\d+QWindow|WindowsForms10\.)")
# These use Qt but look at the real mouse and at held keys
_REAL_MOUSE_ONLY = frozenset({"fusion360", "blender", "freecad", "obs64", "krita", "maya"})

_WM_KEYDOWN, _WM_KEYUP, _WM_CHAR = 0x100, 0x101, 0x102
_WM_MOUSEMOVE, _WM_LDOWN, _WM_LUP, _WM_WHEEL, _WM_HWHEEL = 0x200, 0x201, 0x202, 0x20A, 0x20E
_PLAIN_KEYS = {
    "return": 0x0D, "tab": 0x09, "delete": 0x08, "escape": 0x1B, "forwarddelete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "space": 0x20,
}  # fmt: skip
_EXTENDED = frozenset({0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28})


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    u.GetForegroundWindow.restype = u.GetTopWindow.restype = u.GetWindow.restype = wintypes.HWND
    u.SetForegroundWindow.argtypes = u.IsWindow.argtypes = u.IsIconic.argtypes = u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsZoomed.argtypes, u.ShowWindow.argtypes = [wintypes.HWND], [wintypes.HWND, ctypes.c_int]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    u.GetWindowDC.argtypes, u.GetWindowDC.restype = [wintypes.HWND], wintypes.HDC
    u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    return u


class _GuiThread(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", wintypes.HWND), ("focus", wintypes.HWND),
        ("capture", wintypes.HWND), ("menu", wintypes.HWND), ("move", wintypes.HWND), ("caret", wintypes.HWND), ("rc", wintypes.RECT),
    ]  # fmt: skip


# Windows --------------------------------------------------------------------------------------


def front() -> int:
    return int(_user32().GetForegroundWindow() or 0) if sys.platform == "win32" else 0


def root_at(x: float, y: float) -> int:
    """The window that is on top at a point of the desktop."""
    u = _user32()
    return int(u.GetAncestor(u.WindowFromPoint(wintypes.POINT(int(x), int(y))), 2) or 0)


def under_pointer() -> int:
    return root_at(*pointer_at()) if sys.platform == "win32" else 0


def rect_of(hwnd: int) -> tuple[int, int, int, int]:
    """left, top, right, bottom"""
    box = wintypes.RECT()
    if sys.platform == "win32" and hwnd:
        _user32().GetWindowRect(hwnd, ctypes.byref(box))
    return box.left, box.top, box.right, box.bottom


def usable(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    u = _user32()
    return bool(u.IsWindow(hwnd) and u.IsWindowVisible(hwnd) and not u.IsIconic(hwnd))


def visible_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Without the see-through edge that Windows counts as part of a window."""
    box = wintypes.RECT()
    if ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(box), ctypes.sizeof(box)):
        return rect_of(hwnd)
    return box.left, box.top, box.right, box.bottom


def inside(hwnd: int, area: Area) -> bool:
    """Whether the middle of a window is on this monitor."""
    left, top, right, bottom = rect_of(hwnd)
    x, y = (left + right) / 2, (top + bottom) / 2
    return right > left and area[0] <= x < area[0] + area[2] and area[1] <= y < area[1] + area[3]


def to_front(hwnd: int, wait_s: float = 0.4) -> bool:
    """Bring a window forward, and make sure that it is there.

    Windows only lets a program do this that had the last input, so an empty mouse movement goes first.
    It moves nothing, and it carries the mark of SkyHover's own input.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    u = _user32()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)
    until = time.monotonic() + wait_s
    for _ in range(2):
        if front() == hwnd:
            return True
        _nudge(u)
        u.SetForegroundWindow(hwnd)
        while front() != hwnd and time.monotonic() < until:
            time.sleep(0.002)
    return front() == hwnd


def _nudge(u) -> None:
    from freefall.act import windows as ff

    event = (ff.INPUT * 1)(ff._mouse_input(ff.MOUSEEVENTF_MOVE))
    u.SendInput(1, event, ctypes.sizeof(ff.INPUT))


def show(hwnd: int) -> None:
    """Bring a minimised window back without putting it in front."""
    if usable(hwnd) or sys.platform != "win32":
        return
    _user32().ShowWindow(hwnd, 4)


def whereabouts(hwnd: int, monitors: Sequence[tuple[str, Area]]) -> str:
    """"monitor 2, full screen", for the model. Full screen is a window without its bar over a whole monitor."""
    if sys.platform != "win32" or not hwnd:
        return ""
    if _user32().IsIconic(hwnd):
        return "minimized"
    name, area = next(((name, area) for name, area in monitors if inside(hwnd, area)), ("", (0, 0, 0, 0)))
    full = bool(area[2]) and rect_of(hwnd) == (area[0], area[1], area[0] + area[2], area[1] + area[3]) and not _user32().IsZoomed(hwnd)
    return ", ".join(part for part in (f"monitor {name}" if name and len(monitors) > 1 else "", "full screen" if full else "") if part)


def move_to(hwnd: int, area: Area) -> bool:
    """Put a window on a monitor, as large as it was if it fits, without bringing it forward."""
    if sys.platform != "win32" or not usable(hwnd):
        return False
    u = _user32()
    full = bool(u.IsZoomed(hwnd))
    if full:
        u.ShowWindow(hwnd, 4)  # restore, not in front
    left, top, right, bottom = rect_of(hwnd)
    width, height = min(right - left, area[2]), min(bottom - top, area[3])
    x, y = area[0] + (area[2] - width) // 2, area[1] + (area[3] - height) // 2
    u.SetWindowPos(hwnd, None, x, y, width, height, 0x0004 | 0x0010)  # same depth, not in front
    if full:
        u.ShowWindow(hwnd, 3)
    return inside(hwnd, area)


def picture_of(hwnd: int):
    """A window as it looks with nothing in front of it, or None."""
    if sys.platform != "win32":
        return None
    from PIL import Image

    u, g = _user32(), ctypes.WinDLL("gdi32")
    g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [wintypes.HDC], wintypes.HDC
    g.CreateCompatibleBitmap.argtypes, g.CreateCompatibleBitmap.restype = [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP
    g.SelectObject.argtypes, g.SelectObject.restype = [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ
    g.DeleteObject.argtypes, g.DeleteDC.argtypes = [wintypes.HGDIOBJ], [wintypes.HDC]
    g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    left, top, right, bottom = rect_of(hwnd)
    width, height = right - left, bottom - top
    if width < 2 or height < 2:
        return None
    screen = u.GetWindowDC(hwnd)
    memory = g.CreateCompatibleDC(screen)
    bitmap = g.CreateCompatibleBitmap(screen, width, height)
    before = g.SelectObject(memory, bitmap)
    try:
        if not u.PrintWindow(hwnd, memory, 2):  # 2: also what the graphics card draws
            return None
        head = (ctypes.c_uint32 * 10)(40, width, (-height) & 0xFFFFFFFF, 1 | 32 << 16)
        pixels = ctypes.create_string_buffer(width * height * 4)
        g.SelectObject(memory, before)
        if not g.GetDIBits(memory, bitmap, 0, height, pixels, head, 0):
            return None
        return Image.frombytes("RGB", (width, height), pixels.raw, "raw", "BGRX")
    finally:
        g.SelectObject(memory, before)
        g.DeleteObject(bitmap)
        g.DeleteDC(memory)
        u.ReleaseDC(hwnd, screen)


def _child_at(x: int, y: int) -> tuple[int, int]:
    """(the innermost window at a point, the window it belongs to)"""
    u = _user32()
    child = int(u.WindowFromPoint(wintypes.POINT(x, y)) or 0)
    return child, int(u.GetAncestor(child, 2) or 0)


def _kind(hwnd: int) -> str:
    name = ctypes.create_unicode_buffer(128)
    _user32().GetClassNameW(hwnd, name, 128)
    return name.value


def takes_messages(hwnd: int, text: bool = False) -> bool:
    """Whether this kind of window is known to take clicks, or `text`, that are sent to it."""
    if sys.platform != "win32" or not hwnd or not (_TAKES_TEXT_RE if text else _TAKES_RE).match(_kind(hwnd)):
        return False
    return not follows_mouse(hwnd)


def follows_mouse(hwnd: int) -> bool:
    """Whether this program draws and measures from where the real mouse is."""
    from .uia import _process_name_for_pid, process_of

    return re.sub(r"\.exe$", "", _process_name_for_pid(process_of(hwnd)).lower()) in _REAL_MOUSE_ONLY


def _pair(x: int, y: int) -> int:
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


def send_click(x: int, y: int, work: int) -> int:
    """Click a spot of the window `work` that can be seen. Returns the part that got it, or 0: nothing was sent."""
    child, root = _child_at(x, y)
    if root != work or not takes_messages(child):
        return 0
    u, at = _user32(), wintypes.POINT(x, y)
    u.ScreenToClient(child, ctypes.byref(at))
    where = _pair(at.x, at.y)
    if not u.PostMessageW(child, _WM_MOUSEMOVE, 0, where):
        return 0  # a program running as administrator
    u.PostMessageW(child, _WM_LDOWN, 1, where)
    time.sleep(0.03)
    u.PostMessageW(child, _WM_LUP, 0, where)
    return child


def send_move(x: int, y: int, work: int) -> bool:
    """Tell the program the pointer is there, for what appears under it."""
    child, root = _child_at(x, y)
    if root != work or not takes_messages(child):
        return False
    u, at = _user32(), wintypes.POINT(x, y)
    u.ScreenToClient(child, ctypes.byref(at))
    return bool(u.PostMessageW(child, _WM_MOUSEMOVE, 0, _pair(at.x, at.y)))


def send_wheel(x: int, y: int, dx: int, dy: int, work: int) -> bool:
    """Turn the wheel there, in notches: `dy` below zero scrolls down, `dx` above zero to the right."""
    child, root = _child_at(x, y)
    if root != work or not takes_messages(child):
        return False
    u, sent = _user32(), True
    for message, notches in ((_WM_WHEEL, dy), (_WM_HWHEEL, dx)):
        if notches:
            sent = bool(u.PostMessageW(child, message, ((notches * 120) & 0xFFFF) << 16, _pair(x, y))) and sent
    return sent


def keyboard_focus(work: int) -> int:
    """The part of a window in front that the keys go to, or 0."""
    if sys.platform != "win32" or not work:
        return 0
    u, info = _user32(), _GuiThread()
    info.cbSize = ctypes.sizeof(_GuiThread)
    found = int(info.focus or 0) if u.GetGUIThreadInfo(u.GetWindowThreadProcessId(work, None), ctypes.byref(info)) else 0
    return found if found and int(u.GetAncestor(found, 2) or 0) == work else 0


def belongs(part: int, work: int) -> bool:
    return bool(part) and usable(part) and int(_user32().GetAncestor(part, 2) or 0) == work


def disabled(hwnd: int) -> bool:
    """A window that waits for a dialog of its own."""
    return bool(hwnd) and not ctypes.WinDLL("user32").IsWindowEnabled(wintypes.HWND(hwnd))


def send_text(target: int, text: str, stopped: Callable[[], bool]) -> str:
    """Type into it. Returns "" or why it stopped half way."""
    u = _user32()
    for ch in text.replace("\r\n", "\n"):
        if stopped():
            return "stopped by kill switch"
        if ch in "\n\t":
            send_key(target, "return" if ch == "\n" else "tab")
        else:
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                if not u.PostMessageW(target, _WM_CHAR, raw[i] | raw[i + 1] << 8, 1):
                    return "the program does not take the text"
        time.sleep(CHAR_GAP_S)
    return ""


def send_key(target: int, key: str) -> bool:
    """One key alone, such as Enter. Shortcuts need the real keyboard."""
    vk = _PLAIN_KEYS.get(key)
    if vk is None:
        return False
    u = _user32()
    word = 1 | u.MapVirtualKeyW(vk, 0) << 16 | (1 << 24 if vk in _EXTENDED else 0)
    ok = bool(u.PostMessageW(target, _WM_KEYDOWN, vk, word))
    time.sleep(0.01)
    u.PostMessageW(target, _WM_KEYUP, vk, ctypes.c_long(word | 3 << 30).value)
    return ok


def pointer_at() -> tuple[int, int]:
    at = wintypes.POINT()
    _user32().GetCursorPos(ctypes.byref(at))
    return at.x, at.y


def put_pointer(x: int, y: int) -> None:
    from freefall.act import windows as ff

    ff.WindowsBackend().post(ff.OSEvent("mouse_move", float(x), float(y)))


# Who works where ------------------------------------------------------------------------------


class Hands:
    """Which window SkyHover works in and which one the person uses. Safe to use from any thread."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self.on = False  # the job has its own mouse and keyboard
        self.borrowing = False  # the real ones are SkyHover's for a moment
        self.reset()

    def reset(self, on: bool = False) -> None:
        with self._lock:
            self.on, self.borrowing = on, False
            self.work = 0  # where SkyHover works
            self.person = 0  # where the person works, once that is somewhere else
            self.spot: tuple[int, int] | None = None  # that click, if it was sent and not made with the real mouse
            self.part = 0  # the part of the window that SkyHover clicked last, where text goes
            self._keys = self._moves = self._clicks = self._chose = self._acted = self._watch_until = -1e9

    # What the person does -----------------------------------------------------------------------

    def used(self, kind: str, window: int, keycode: int | None = None) -> bool:
        """The person clicked, typed or moved the mouse. True if that was in SkyHover's window, so it must make way."""
        now = self._now()
        with self._lock:
            if kind in ("mouse_move", "mouse_drag"):
                self._moves = now
                return False
            if kind == "key_down":
                self._keys = now
            if kind == "mouse_down" or keycode == 0x0D:
                self._clicks = now
            self._moves = now
            if not self.on or self.borrowing or not self.work or not window:
                return True
            if window == self.work:
                self.person = 0
                self._chose = now
                return True
            if kind == "key_down" and window != self.person and now < self._watch_until:
                return False  # a window SkyHover just opened came in front of what they were typing
            self.person, self._chose = window, now
            return False

    def quiet(self) -> bool:
        """Whether the person's hands are off mouse and keyboard right now."""
        now = self._now()
        return now - self._keys >= QUIET_KEYS_S and now - self._moves >= QUIET_S

    @property
    def keys_quiet(self) -> bool:
        return self._now() - self._keys >= QUIET_KEYS_S

    @property
    def just_clicked(self) -> bool:
        """The person may have opened something themselves a moment ago."""
        return self._now() - self._clicks < 1.5

    @property
    def beside(self) -> bool:
        """The person works in another window at the moment."""
        return bool(self.on and self.person and self.work and self.person != self.work and self._now() - max(self._moves, self._keys) < AWAY_S)

    # What SkyHover does -------------------------------------------------------------------------

    def choose(self, in_front: int, ours: Callable[[int], bool] = lambda hwnd: False, exists: Callable[[int], bool] = usable) -> int:
        """The window to work in, given the one in front. `ours` knows windows that a step of ours opened."""
        with self._lock:
            if not self.on:
                return in_front
            if self.work and not exists(self.work):
                self.work = 0
            if self.person and not exists(self.person):
                self.person = 0
            if not self.work or not in_front or in_front == self.work:
                self.work = self.work or in_front
                return self.work
            if in_front == self.person:
                return self.work
            if not ours(in_front) and self._chose > self._acted:  # they went to another window
                self.person = in_front
                return self.work
            self.work, self.part, self.spot = in_front, 0, None
            return in_front

    def go(self, window: int) -> None:
        """Work in this window from now on."""
        with self._lock:
            if self.on and window and window != self.work:
                self.work, self.part, self.spot = window, 0, None
                if self.person == window:
                    self.person = 0

    def theirs(self, window: int) -> None:
        """This window is off limits for SkyHover, so whoever uses it is the person."""
        with self._lock:
            if self.on and window:
                self.person = window

    def acted(self, watch_s: float = WATCH_S) -> None:
        with self._lock:
            self._acted = self._now()
            self._watch_until = max(self._watch_until, self._acted + watch_s)

    @property
    def watching(self) -> bool:
        return self._now() < self._watch_until


def new_ones(before: Iterable[int], now: Sequence[tuple[int, str, str]]) -> list[int]:
    """Windows that were not there before, the front one first."""
    known = set(before)
    return [hwnd for hwnd, _title, _app in now if hwnd not in known]


# Keys that act on the whole PC rather than on a window. With one monitor to stay on, they are not used.
_EVERYWHERE = (frozenset({"cmd"}), frozenset({"rightcmd"}), frozenset({"option", "tab"}), frozenset({"option", "escape"}), frozenset({"control", "escape"}))


def reaches_everywhere(keys: Iterable[str]) -> bool:
    pressed = {re.sub(r"^right(?=option|control|shift)", "", k) for k in keys}
    return any(chord <= pressed for chord in _EVERYWHERE)
