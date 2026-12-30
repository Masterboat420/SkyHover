"""Buttons, fields and lists of any program, by name, through Windows UI Automation.

All COM work happens on one worker thread that stays alive, so a control found while reading
the screen can still be used a moment later. If a program blocks a call (some do while they
show a dialog), that thread is abandoned and replaced.
"""

from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

ROLES: dict[int, str] = {
    50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Link", 50007: "ListItem",
    50011: "MenuItem", 50013: "RadioButton", 50015: "Slider", 50016: "Spinner", 50019: "Tab", 50024: "TreeItem",
    50029: "Row", 50030: "Document", 50031: "SplitButton", 50035: "Header",
}  # fmt: skip
FIELDS = ("Edit", "ComboBox", "Spinner", "Document")
_MANY = {"ListItem", "TreeItem", "Row", "Link", "Header"}  # long lists must not crowd out the rest
MAX_CONTROLS, MAX_OF_MANY = 150, 45

# UI Automation property and pattern numbers
_TYPE, _NAME, _AUTO_ID, _RECT, _ENABLED, _PASSWORD, _OFFSCREEN, _HELP = 30003, 30005, 30011, 30001, 30010, 30019, 30022, 30013
_VALUE, _READONLY, _SELECTED, _TOGGLE = 30045, 30046, 30079, 30086
_RANGE, _RANGE_MIN, _RANGE_MAX, _BAR, _TEXT = 30047, 30049, 30050, 50012, 50020
_INVOKE_P, _VALUE_P, _EXPAND_P, _SELECT_P, _SCROLL_P, _TOGGLE_P = 10000, 10002, 10005, 10010, 10017, 10015


@dataclass
class Control:
    role: str
    name: str
    rect: tuple[int, int, int, int]  # on the desktop: left, top, right, bottom
    value: str = ""
    state: str = ""  # on, off, selected
    enabled: bool = True
    password: bool = False
    ref: Any = field(default=None, repr=False, compare=False)  # the live control, for the worker thread only

    @property
    def centre(self) -> tuple[int, int]:
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


def match(controls: Sequence[Control], name: str, role: str = "", nth: int = 1) -> Control | None:
    """The control a saved step means: same name and kind, else the only one that comes close."""
    want = name.strip().casefold()
    same = [c for c in controls if c.name.casefold() == want]
    exact = [c for c in same if not role or c.role.casefold() == role.casefold()] or same
    if exact:
        return exact[min(nth, len(exact)) - 1]
    if not want:
        return None
    kind = [c for c in controls if not role or c.role.casefold() == role.casefold()]
    # "Layer 1" means "Layer 1 (2 mm)", not "Layer 10". Only a single candidate is safe to use.
    word = re.escape(want)
    for pattern in (rf"^{word}(?!\w)", rf"(?<!\w){word}(?!\w)", word):
        close = [c for c in kind if re.search(pattern, c.name.casefold())]
        if close:
            return close[0] if len(close) == 1 else None
    return None


def position(controls: Sequence[Control], control: Control) -> int:
    """1 for the first control with this name and kind, 2 for the second..."""
    twins = [c for c in controls if (c.name, c.role) == (control.name, control.role)]
    return next((n for n, c in enumerate(twins, 1) if c is control), 1)


class Controls:
    def __init__(self) -> None:
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._local = threading.local()

    def _run(self, work: Callable[..., Any], *args: Any, timeout: float) -> Any:
        """Run on the worker. Raises TimeoutError if the program does not answer in time."""
        with self._lock:
            if self._pool is None:
                import comtypes  # noqa: F401  (its first import must not happen on the worker, see ScreenCache)

                self._pool = ThreadPoolExecutor(1, "skyhover-controls", initializer=self._start)
            pool = self._pool
        future: Future = pool.submit(work, *args)
        try:
            return future.result(timeout)
        except FutureTimeout:
            with self._lock:
                if self._pool is pool:
                    self._pool = None
            pool.shutdown(wait=False, cancel_futures=True)
            raise TimeoutError("the program is not answering") from None

    def _start(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitializeEx(0)
        if getattr(sys, "frozen", False):
            comtypes.client.gen_dir = None
        self._local.mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=self._local.mod.IUIAutomation)
        self._local.uia = uia
        kinds = None
        for kind in ROLES:
            one = uia.CreatePropertyCondition(_TYPE, kind)
            kinds = one if kinds is None else uia.CreateOrCondition(kinds, one)
        self._local.wanted = uia.CreateAndCondition(kinds, uia.CreatePropertyCondition(_OFFSCREEN, False))
        cache = uia.CreateCacheRequest()
        for prop in (_TYPE, _NAME, _AUTO_ID, _RECT, _ENABLED, _PASSWORD, _HELP, _VALUE, _READONLY, _SELECTED, _TOGGLE):
            cache.AddProperty(prop)
        self._local.cache = cache

    # Reading ---------------------------------------------------------------------------

    def read(self, hwnds: Sequence[int], *, budget_ms: float = 400.0) -> list[Control]:
        """Visible controls of these windows, the first window's popups included by the caller."""
        if sys.platform != "win32" or not hwnds:
            return []
        try:
            return self._run(self._read, list(hwnds), budget_ms / 1000.0, timeout=1.5)
        except Exception:
            return []

    def _read(self, hwnds: list[int], budget_s: float) -> list[Control]:
        deadline = time.perf_counter() + budget_s
        out: list[Control] = []
        seen: set[tuple] = set()
        counts: dict[str, int] = {}
        for hwnd in hwnds:
            try:
                found = self._local.uia.ElementFromHandle(hwnd).FindAllBuildCache(4, self._local.wanted, self._local.cache)
            except Exception:
                continue
            for i in range(found.Length):
                if len(out) >= MAX_CONTROLS or time.perf_counter() > deadline:
                    return out
                try:
                    control = self._describe(found.GetElement(i))
                except Exception:
                    continue
                if control is None or (key := (control.role, control.name, control.rect)) in seen:
                    continue
                counts[control.role] = counts.get(control.role, 0) + 1
                if control.role in _MANY and counts[control.role] > MAX_OF_MANY:
                    continue
                seen.add(key)
                out.append(control)
        return out

    @staticmethod
    def _describe(el: Any) -> Control | None:
        role = ROLES.get(int(el.CachedControlType), "")
        box = el.CachedBoundingRectangle
        rect = (int(box.left), int(box.top), int(box.right), int(box.bottom))
        if not role or rect[2] - rect[0] <= 2 or rect[3] - rect[1] <= 2:
            return None
        password = bool(el.CachedIsPassword)
        name = " ".join(str(el.CachedName or el.CachedHelpText or "").split())
        if not name:
            auto = str(el.CachedAutomationId or "").strip()
            name = auto if auto and not auto.isdigit() else ""
        if not name and role not in ("Edit", "ComboBox", "Spinner"):
            return None
        value = state = ""
        if role in FIELDS and not password:
            value = " ".join(str(el.GetCachedPropertyValue(_VALUE) or "").split())[:200]
        toggle = el.GetCachedPropertyValueEx(_TOGGLE, True)
        if role in ("CheckBox", "Button", "MenuItem") and isinstance(toggle, int) and not isinstance(toggle, bool):
            state = {0: "off", 1: "on"}.get(toggle, "")
        elif el.GetCachedPropertyValueEx(_SELECTED, True) is True:
            state = "selected"
        return Control(role, name[:120], rect, value, state, bool(el.CachedIsEnabled), password, el)

    def progress(self, hwnd: int) -> tuple[list[float], list[str]]:
        """(how far its progress bars are, in percent, and the texts in it). Works for a covered window too."""
        if sys.platform != "win32":
            return [], []
        try:
            return self._run(self._progress, hwnd, timeout=1.5)
        except Exception:
            return [], []

    def _progress(self, hwnd: int) -> tuple[list[float], list[str]]:
        uia, deadline = self._local.uia, time.perf_counter() + 0.6
        cache = uia.CreateCacheRequest()
        for prop in (_TYPE, _NAME, _RANGE, _RANGE_MIN, _RANGE_MAX):
            cache.AddProperty(prop)
        kinds = uia.CreateOrCondition(uia.CreatePropertyCondition(_TYPE, _BAR), uia.CreatePropertyCondition(_TYPE, _TEXT))
        wanted = uia.CreateAndCondition(kinds, uia.CreatePropertyCondition(_OFFSCREEN, False))
        found = uia.ElementFromHandle(hwnd).FindAllBuildCache(4, wanted, cache)
        bars: list[float] = []
        texts: list[str] = []
        for i in range(min(found.Length, 400)):
            if time.perf_counter() > deadline:
                break
            el = found.GetElement(i)
            name = " ".join(str(el.CachedName or "").split())
            if int(el.CachedControlType) == _BAR:
                value, low, high = (el.GetCachedPropertyValue(p) for p in (_RANGE, _RANGE_MIN, _RANGE_MAX))
                if isinstance(value, (int, float)) and isinstance(high, (int, float)) and high > (low or 0):
                    bars.append(100.0 * (value - (low or 0)) / (high - (low or 0)))
            if name:
                texts.append(name[:200])
        return bars, texts

    def focused(self) -> Control | None:
        """The control the keyboard is on."""
        if sys.platform != "win32":
            return None
        try:
            return self._run(lambda: self._describe(self._local.uia.GetFocusedElementBuildCache(self._local.cache)), timeout=0.5)
        except Exception:
            return None

    def at(self, x: int, y: int) -> tuple[Control, int] | None:
        """The button, link or field under a point of the desktop, and its process number."""
        if sys.platform != "win32":
            return None
        try:
            return self._run(self._at, x, y, timeout=0.5)
        except Exception:
            return None

    def _at(self, x: int, y: int) -> tuple[Control, int] | None:
        el = self._local.uia.ElementFromPointBuildCache(wintypes.POINT(x, y), self._local.cache)
        walker = self._local.uia.ControlViewWalker
        for _ in range(4):  # the point may be on the text or the icon inside a button
            if not el:
                return None
            if (control := self._describe(el)) is not None:
                return control, int(el.CurrentProcessId)
            el = walker.GetParentElementBuildCache(el, self._local.cache)
        return None

    # Using -----------------------------------------------------------------------------

    def where(self, control: Control, behind: bool = False) -> tuple[int, int] | None:
        """Where a click on it lands right now, or None if it is hidden, covered (unless `behind` is fine) or gone."""
        if control.ref is None:
            return control.centre
        try:
            return self._run(self._where, control, behind, timeout=1.0)
        except Exception:
            return None

    def _where(self, control: Control, behind: bool = False) -> tuple[int, int] | None:
        el = control.ref
        if el.CurrentIsOffscreen:
            return None
        box = el.CurrentBoundingRectangle
        control.rect = (int(box.left), int(box.top), int(box.right), int(box.bottom))
        x, y = control.centre
        if behind:
            return x, y
        user32 = ctypes.WinDLL("user32")
        user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        on_top = user32.WindowFromPoint(wintypes.POINT(x, y))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(on_top), ctypes.byref(pid))
        return (x, y) if on_top and pid.value == el.CurrentProcessId else None

    def activate(self, control: Control) -> bool:
        """Press, select or open it without the mouse, for one that cannot be clicked where it is."""
        if control.ref is None:
            return False
        try:
            return bool(self._run(self._activate, control.ref, timeout=2.5))
        except TimeoutError:
            return True  # typical when pressing it opened a dialog
        except Exception:
            return False

    def _activate(self, el: Any) -> bool:
        mod = self._local.mod
        for pattern, interface, use in (
            (_SCROLL_P, mod.IUIAutomationScrollItemPattern, None),
            (_TOGGLE_P, mod.IUIAutomationTogglePattern, "Toggle"),  # before Invoke, which some check boxes only half support
            (_INVOKE_P, mod.IUIAutomationInvokePattern, "Invoke"),
            (_SELECT_P, mod.IUIAutomationSelectionItemPattern, "Select"),
            (_EXPAND_P, mod.IUIAutomationExpandCollapsePattern, "Expand"),
        ):
            found = el.GetCurrentPattern(pattern)
            if not found:
                continue
            usable = found.QueryInterface(interface)
            if use is None:
                try:
                    usable.ScrollIntoView()
                except Exception:
                    pass
                continue
            getattr(usable, use)()
            return True
        return False

    def focus(self, control: Control) -> bool:
        """Put the text cursor in a field without the mouse. False if it isn't there afterwards."""
        if control.ref is None:
            return False
        try:
            return bool(self._run(self._focus, control.ref, timeout=1.5))
        except Exception:
            return False

    def _focus(self, el: Any) -> bool:
        el.SetFocus()
        until = time.monotonic() + 0.3
        while not el.CurrentHasKeyboardFocus:
            if time.monotonic() > until:
                return False
            time.sleep(0.01)
        return True

    def fill(self, control: Control, text: str, focus: bool = True) -> bool:
        """Replace a field's text at once. False if the program does not take it that way."""
        if control.ref is None:
            return False
        try:
            return bool(self._run(self._fill, control, text, focus, timeout=2.5))
        except Exception:
            return False

    def _fill(self, control: Control, text: str, focus: bool = True) -> bool:
        found = control.ref.GetCurrentPattern(_VALUE_P)
        if not found:
            return False
        value = found.QueryInterface(self._local.mod.IUIAutomationValuePattern)
        if value.CurrentIsReadOnly:
            return False
        if focus:
            control.ref.SetFocus()
        value.SetValue(text)
        if control.password:
            return True  # its content cannot, and should not, be read back
        return " ".join(str(value.CurrentValue or "").split()) == " ".join(text.split())


def popups(hwnd: int, exclude: Sequence[int] = ()) -> list[int]:
    """Menus, drop-downs and dialogs of the same program that are open above a window."""
    if sys.platform != "win32" or not hwnd:
        return []
    user32 = ctypes.WinDLL("user32")
    target = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(target))
    above: list[int] = []
    reached = False

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _each(other, _lparam):
        nonlocal reached
        if other == hwnd:
            reached = True
            return False
        if other in exclude or not user32.IsWindowVisible(wintypes.HWND(other)):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(other), ctypes.byref(pid))
        box = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(other), ctypes.byref(box))
        if pid.value == target.value and box.right - box.left > 20 and box.bottom - box.top > 10:
            above.append(other)
        return True

    user32.EnumWindows(_each, 0)
    return above[:4] if reached else []


shared = Controls()
