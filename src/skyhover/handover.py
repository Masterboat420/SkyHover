"""Who has the mouse and keyboard during a job: the person or the model.

Taking over pauses the job instead of ending it. While the person has control nothing the model
wants is carried out; when they give it back, the model looks at the screen again first. A click
or key press while the model is only thinking does not need that: it waits until the person is
done for a moment and then looks again by itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable
from ctypes import wintypes

from freefall.safety.killswitch import KillSwitch

IDLE_S = 1.2  # hands off for this long means the person is done
GIVE_UP_S = 30 * 60.0  # a job nobody comes back to
_MODIFIERS = frozenset({0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6)})  # Shift, Ctrl, Alt, Windows
_VK_SPACE = 0x20

_GO_ON_RE = re.compile(
    r"^\W*(?:(?:ok|okay|yes|yeah|yep|please|now|you can|alright|oui|bon|maintenant|tu peux)\W+)*"
    r"(?:carry on|go on|continue|keep going|resume|go ahead|your turn|you do (?:it|the rest)|do the rest|take over|give back|"
    r"take it from here|i'?m done|vas[- ]y|reprends|à toi|a toi|fais le reste|poursuis|j'ai fini)"
    r"(?:\W+(?:please|now|then|from (?:here|there)|with it|s'il te pla[iî]t|maintenant))*\W*$",
    re.I,
)


def says_go_on(text: str) -> bool:
    """Whether the whole request is only a word to carry on."""
    return bool(_GO_ON_RE.match(text))


class Handover:
    """Safe to use from any thread."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self.held = False
        self.who = ""  # "you" at the PC, or the phone's name
        self.count = 0  # how often control was taken in this job
        self.note = ""  # what they said when giving it back
        self._touched = self._looked = 0.0
        self._touches = 0

    def reset(self) -> None:
        with self._lock:
            self.held, self.who, self.count, self.note = False, "", 0, ""
            self._touches = 0
            self._touched = self._looked = self._now()

    def take(self, who: str = "you") -> bool:
        """The person takes control. True if they did not have it yet."""
        with self._lock:
            self._touched = self._now()
            if self.held:
                return False
            self.held, self.who, self.note = True, who, ""
            self.count += 1
            return True

    def give_back(self, note: str = "") -> bool:
        with self._lock:
            if not self.held:
                return False
            self.held, self.note = False, note.strip()
            return True

    def touched(self) -> None:
        """The person used the PC while the model was not acting."""
        with self._lock:
            self._touches += 1
            self._touched = self._now()

    def looked(self) -> None:
        """The model gets a new picture of the screen, so earlier touches no longer matter."""
        with self._lock:
            self._looked = self._now()

    def used_within(self, seconds: float) -> bool:
        """Whether the person has clicked or typed in this job, and not long ago."""
        return self._touches > 0 and self._now() - self._touched < seconds

    @property
    def out_of_date(self) -> bool:
        """The screen may have changed since the model last saw it."""
        return self._touched > self._looked

    async def returned(self, stopped: Callable[[], bool], limit_s: float = GIVE_UP_S) -> bool:
        """Wait until the person gives control back. False if the job was stopped or forgotten."""
        until = self._now() + limit_s
        while self.held:
            if stopped() or self._now() >= until:
                return False
            await asyncio.sleep(0.05)
        return not stopped()

    async def hands_off(self, stopped: Callable[[], bool], idle_s: float = IDLE_S) -> bool:
        """Wait until the person has not touched anything for a moment. False if stopped or taken over."""
        while (left := self._touched + idle_s - self._now()) > 0:
            if stopped() or self.held:
                return False
            await asyncio.sleep(min(0.1, max(0.01, left)))
        return not stopped() and not self.held


class Brake:
    """What a step checks before each click or key: a stop, or the person taking over."""

    def __init__(self, killswitch: KillSwitch, handover: Handover) -> None:
        self._killswitch, self._handover = killswitch, handover

    @property
    def stopped(self) -> bool:
        return self._killswitch.stopped or self._handover.held

    @property
    def reason(self) -> str | None:
        return self._killswitch.reason or ("You took over" if self._handover.held else None)

    def trigger(self, reason: str) -> None:
        self._killswitch.trigger(reason)


def is_shortcut(keycode: int | None) -> bool:
    """Keys that call SkyHover rather than use the PC: modifiers alone, or Ctrl/Alt with Space."""
    if keycode in _MODIFIERS:
        return True
    if keycode != _VK_SPACE or sys.platform != "win32":
        return False
    state = ctypes.WinDLL("user32").GetAsyncKeyState
    return bool(state(0x11) & 0x8000 or state(0x12) & 0x8000)


def in_own_window(kind: str, own: Iterable[int]) -> bool:
    """Whether this click or key goes to SkyHover itself, such as its Stop button."""
    if sys.platform != "win32":
        return False
    with contextlib.suppress(Exception):
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = user32.WindowFromPoint.restype = user32.GetAncestor.restype = wintypes.HWND
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        if kind == "key_down":
            hwnd = user32.GetForegroundWindow()
        else:
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            hwnd = user32.GetAncestor(user32.WindowFromPoint(point), 2)  # GA_ROOT
        return int(hwnd or 0) in set(own)
    return False


# Which programs a job may use ---------------------------------------------------------------

# Parts of Windows itself that every job passes through
_SHELL = frozenset(
    "explorer searchhost searchapp startmenuexperiencehost shellexperiencehost textinputhost applicationframehost "
    "shellhost pickerhost openwith".split()
)


def _plain(app: str) -> str:
    return re.sub(r"\.exe$", "", app.strip().lower())


class AppGuard:
    """Asks before a job goes into a program the user may not expect it in."""

    def __init__(self) -> None:
        self.start(set())

    def start(self, allowed: Iterable[str], *, ask_new: bool = False) -> None:
        self._allowed = {_plain(a) for a in allowed if a}
        self._ask_new = ask_new

    def allow(self, app: str) -> None:
        self._allowed.add(_plain(app))

    def needs_leave(self, app: str, title: str, request: str, private: Callable[[str, str], bool]) -> str:
        """Why the user should be asked before anything is done in `app`, or ""."""
        name = _plain(app)
        if not name or name in _SHELL or name in self._allowed:
            return ""
        if private(app, title):
            return "This program holds passwords"
        if self._ask_new and name not in re.sub(r"[^a-z0-9 ]", "", request.lower()).split():
            return "This job hasn't used this program yet"
        return ""
