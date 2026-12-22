"""Mouse and keyboard from the phone. Marked as a person's input, so it counts as taking over."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterable
from ctypes import wintypes

PHONE_TAG = 0x05C7D2A0  # not the agent's own mark
ULONG_PTR = ctypes.c_size_t

KEYS = {
    "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "win": 0x5B, "printscreen": 0x2C, **{f"f{n}": 0x6F + n for n in range(1, 13)},
}  # fmt: skip
MODS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
_EXTENDED = frozenset({0x2E, 0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x21, 0x22, 0x5B, 0x2C})
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ULONG_PTR)]  # fmt: skip


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ULONG_PTR)]


class _Either(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _Either)]


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _Input:
    return _Input(0, _Either(mouse=_Mouse(dx, dy, data & 0xFFFFFFFF, flags, 0, PHONE_TAG)))


def _key(vk: int, up: bool = False) -> _Input:
    return _Input(1, _Either(key=_Key(vk, 0, (2 if up else 0) | (1 if vk in _EXTENDED else 0), 0, PHONE_TAG)))


def _char(unit: int, up: bool = False) -> _Input:
    return _Input(1, _Either(key=_Key(0, unit, 4 | (2 if up else 0), 0, PHONE_TAG)))


def _send(events: list[_Input]) -> bool:
    """False if Windows refused, as it does on the lock screen."""
    if sys.platform != "win32" or not events:
        return True
    array = (_Input * len(events))(*events)
    return ctypes.WinDLL("user32", use_last_error=True).SendInput(len(events), array, ctypes.sizeof(_Input)) == len(events)


class Touch:
    """What one phone holds down, so that nothing stays pressed when it goes away."""

    def __init__(self, send=_send) -> None:
        self._send = send
        self._held: set[str] = set()
        self._at: tuple[float, float] | None = None  # finer than whole pixels, so that slow movement adds up

    @staticmethod
    def position() -> tuple[int, int]:
        point = wintypes.POINT()
        if sys.platform == "win32":
            ctypes.WinDLL("user32").GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    @staticmethod
    def _desktop() -> tuple[int, int, int, int]:
        metric = ctypes.WinDLL("user32").GetSystemMetrics
        return metric(76), metric(77), max(2, metric(78)), max(2, metric(79))

    def move_to(self, x: float, y: float, area: tuple[int, int, int, int]) -> bool:
        """Put the pointer at a place on the desktop, kept inside `area` (left, top, width, height)."""
        left, top, width, height = area
        x, y = min(max(x, left), left + width - 1), min(max(y, top), top + height - 1)
        self._at = x, y
        dl, dt, dw, dh = self._desktop()
        # The middle of the pixel: Windows rounds down, which would pull small movements left and up
        nx, ny = int((round(x) - dl + 0.5) * 65536 / dw), int((round(y) - dt + 0.5) * 65536 / dh)
        return self._send([_mouse(0x0001 | 0x8000 | 0x4000, nx, ny)])

    def move_by(self, dx: float, dy: float, area: tuple[int, int, int, int]) -> bool:
        x, y = now = self.position()
        if self._at is not None and (round(self._at[0]), round(self._at[1])) == now:
            x, y = self._at
        return self.move_to(x + dx, y + dy, area)

    def button(self, name: str, down: bool) -> bool:
        if name not in _BUTTONS or down == (name in self._held):
            return True
        (self._held.add if down else self._held.discard)(name)
        return self._send([_mouse(_BUTTONS[name][0 if down else 1])])

    def click(self, name: str = "left", times: int = 1) -> bool:
        if name not in _BUTTONS:
            return True
        down, up = _BUTTONS[name]
        self._held.discard(name)
        return self._send([_mouse(f) for _ in range(max(1, min(3, times))) for f in (down, up)])

    def wheel(self, dx: float, dy: float) -> bool:
        """Positive `dy` shows what is further down."""
        limit = 1200
        events = []
        if dy:
            events.append(_mouse(0x0800, data=int(max(-limit, min(limit, -dy)))))
        if dx:
            events.append(_mouse(0x1000, data=int(max(-limit, min(limit, dx)))))
        return self._send(events)

    def text(self, text: str) -> bool:
        events = []
        for char in text.replace("\r\n", "\n")[:2000]:
            if char in "\n\t":
                vk = 0x0D if char == "\n" else 0x09
                events += [_key(vk), _key(vk, True)]
            elif char.isprintable():
                raw = char.encode("utf-16-le")
                units = [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]
                events += [_char(u) for u in units] + [_char(u, True) for u in units]
        return self._send(events)

    def key(self, name: str, mods: Iterable[str] = ()) -> bool:
        """A key with others held, such as c with ctrl. Unknown names are ignored."""
        name = str(name).lower()
        vk = KEYS.get(name) or (ord(name.upper()) if len(name) == 1 and name.isascii() and name.isalnum() else 0)
        if not vk:
            return True
        held = [MODS[m] for m in dict.fromkeys(mods) if m in MODS and MODS[m] != vk]
        return self._send([*map(_key, held), _key(vk), _key(vk, True), *(_key(m, True) for m in reversed(held))])

    def release(self) -> None:
        for name in list(self._held):
            self.button(name, False)


def blocked_by_windows() -> str:
    """Why clicks would not arrive now: "locked", "admin" (a program with more rights), or ""."""
    if sys.platform != "win32":
        return ""
    user32, kernel32, advapi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    desk = user32.OpenInputDesktop(0, False, 0x0001)
    if not desk:
        return "locked"  # the lock screen or a permission prompt is showing
    try:
        name = ctypes.create_unicode_buffer(64)
        user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        user32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), None)
        if name.value.lower() != "default":
            return "locked"
    finally:
        user32.CloseDesktop(desk)
    if ctypes.WinDLL("shell32").IsUserAnAdmin():
        return ""
    user32.GetForegroundWindow.restype = wintypes.HWND
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), ctypes.byref(pid))
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    process = kernel32.OpenProcess(0x1000, False, pid.value) if pid.value else None
    if not process:
        return ""
    try:
        token = wintypes.HANDLE()
        advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
            return "admin"  # it may not even be looked at
        try:
            elevated, size = wintypes.DWORD(), wintypes.DWORD()
            advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
            advapi32.GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(size))
            return "admin" if elevated.value else ""
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(process)


def keep_awake(on: bool, screen: bool = False) -> None:
    """Ask Windows not to sleep while phone control is on. Belongs to the calling thread."""
    if sys.platform == "win32":
        ctypes.WinDLL("kernel32").SetThreadExecutionState(ctypes.c_uint(0x80000000 | (0x1 if on else 0) | (0x2 if on and screen else 0)))
