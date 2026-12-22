"""Learning a task by watching the user do it once.

What is kept is which named buttons and fields were used, the text that was typed and the
programs that were opened. No pictures or video. Passwords are never read, and nothing is noted
in programs that hold them or in private browser windows.
"""

from __future__ import annotations

import contextlib
import ctypes
import queue
import re
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from ctypes import wintypes
from dataclasses import dataclass, field

from freefall.commands import quote

_WATCH_RE = re.compile(
    r"^\W*(?:(?:hey|ok|okay|please|now)\W+)*(?:watch (?:me(?: while i)?|how i|how to|this)|(?:let me|i'?ll|i will|i want to) show you(?: how (?:to|i))?|"
    r"learn (?:how )?(?:to|this)|regarde(?:[- ]moi)?(?: faire| comment (?:je )?)?|je (?:te|vais te) montre(?:r)?(?: comment)?)\b\W*(.*?)\W*$", re.I)  # fmt: skip
_FINISHED_RE = re.compile(r"^\W*(?:that'?s (?:it|all)|(?:i'?m )?(?:done|finished)|stop watching|the end|c'est (?:tout|bon|fini)|(?:j'ai )?(?:fini|termin[ée]))\W*$", re.I)
_MARKS = {"^": "\u0302", "\u00a8": "\u0308", "`": "\u0300", "\u00b4": "\u0301", "'": "\u0301", "~": "\u0303", "\u00b8": "\u0327"}
_KEYS = {
    0x0D: "enter", 0x09: "tab", 0x1B: "escape", 0x2E: "delete", 0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down", 0x24: "home",
    0x23: "end", 0x21: "pageup", 0x22: "pagedown", **{0x6F + n: f"f{n}" for n in range(1, 13)},
}  # fmt: skip
_MODS = {0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl", 0x12: "alt", 0xA4: "alt", 0xA5: "alt", 0x10: "shift", 0xA0: "shift", 0xA1: "shift", 0x5B: "win", 0x5C: "win"}


def asked_to_watch(text: str) -> str | None:
    """What the user is about to show ("send the report"), "" if they did not say, None if this is something else."""
    m = _WATCH_RE.match(text)
    if not m:
        return None
    what = m[1].strip()
    if re.match(r"^(?:the |a |an )?(?:film|movie|video|show|game|stream|youtube)\b", what, re.I):
        return None  # "watch this video"
    return what


def says_finished(text: str) -> bool:
    return bool(_FINISHED_RE.match(text))


@dataclass
class Seen:
    """The control under a click."""

    role: str = ""
    name: str = ""


@dataclass
class Lesson:
    """Turns what was seen into steps. Knows nothing of Windows, so it can be tested on its own."""

    goal: str = ""
    steps: list[str] = field(default_factory=list)
    skipped: int = 0  # things done where nothing is noted
    _shell_from: int | None = None  # the steps from here on only served to open a program
    _text: str = ""
    _secret: bool = False
    _app: str = ""
    _last_click: tuple[float, str] = (float("-inf"), "")

    def click(self, seen: Seen, *, right: bool = False, at: float = 0.0, spot: tuple[int, int] = (0, 0), shell: bool = False) -> None:
        self._flush()
        if shell and self._shell_from is None:
            self._shell_from = len(self.steps)
        elif not shell:
            self._shell_from = None
        what = f"{quote(seen.name)} [{seen.role}]" if seen.name and seen.role else ""
        line = f"{'right' if right else 'click'} {what}" if what else f"click {spot[0]} {spot[1]}" + (" right" if right else "")
        if not right and self.steps and self.steps[-1] == line and at - self._last_click[0] < 0.5 and self._last_click[1] == line:
            self.steps[-1] = f"double {what}" if what else f"double {spot[0]} {spot[1]}"
            self._last_click = (float("-inf"), "")
            return
        self.steps.append(line)
        self._last_click = (at, line)

    def char(self, text: str, *, secret: bool = False) -> None:
        if secret != self._secret and self._text:
            self._flush()
        self._secret = secret
        self._text += "*" if secret else text

    def key(self, name: str, mods: Iterable[str] = ()) -> None:
        mods = [m for m in ("ctrl", "alt", "shift", "win") if m in set(mods)]
        if name == "backspace" and not mods and self._text:
            self._text = self._text[:-1]
            return
        self._flush()
        line = "press " + "+".join([*mods, name])
        self.steps.append(line)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self._flush()
        if self.steps and (m := re.match(r"^scroll (\d+) (\d+) 0 (-?\d+)$", self.steps[-1])) and (int(m[3]) > 0) == (amount > 0):
            self.steps[-1] = f"scroll {m[1]} {m[2]} 0 {int(m[3]) + amount}"
        else:
            self.steps.append(f"scroll {x} {y} 0 {amount}")

    def window(self, app: str, name: str, *, was_open: bool) -> None:
        """Another program is in front. How it got there does not matter, only which one it is."""
        if app == self._app:
            return
        first, self._app = not self._app, app
        if self._shell_from is None and (first or not self.steps or not self.steps[-1].startswith("press alt+tab")):
            if first and not self.steps:
                self.steps.append(f"focus {quote(name)}")
            return
        self._flush()
        if self._shell_from is not None:
            del self.steps[self._shell_from :]
        elif self.steps[-1].startswith("press alt+tab"):
            self.steps.pop()
        self._shell_from = None
        self.steps.append(f"{'focus' if was_open else 'open'} {quote(name)}")

    def private(self) -> None:
        self._text = ""
        self.skipped += 1

    def _flush(self) -> None:
        text, self._text = self._text, ""
        if text:
            self.steps.append('type "{{password}}"' if self._secret else f"type {quote(text)}")

    def finish(self) -> list[str]:
        self._flush()
        if self._shell_from is not None:  # they only came back to the taskbar, perhaps to stop
            del self.steps[self._shell_from :]
        return self.steps


# For the model ---------------------------------------------------------------------------------


def lesson_block(name: str, steps: list[str], done: int = 0, problem: str = "") -> str:
    """How the user does it, for a model that has to do it in a screen that may look different."""
    rows = "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1))
    head = f"[SHOWN BY THE USER] They showed how they do this: {name}\n{rows}\n"
    if problem or done:
        return head + (
            f"These steps were just replayed. Steps 1 to {done} are done. " if done else "Replaying them stopped at step 1. "
        ) + f"Then: {problem or 'it could not go on'} Look at the screen and finish the job the same way, without repeating what is done."
    return head + "Do it the same way, and adapt it to what they ask for now. The screen may look different, so go by names and purpose."


_SMALL = frozenset("the a an to my for of in on and with please do it this that le la les un une des mon ma mes de du et".split())


def nearest(task: str, lessons: Iterable[tuple[str, list[str]]]) -> tuple[str, list[str]] | None:
    """The lesson that is about the same thing as `task`, if there is one."""
    asked = {w for w in re.findall(r"\w+", task.lower()) if w not in _SMALL}
    best, points = None, 0.0
    for name, steps in lessons:
        about = {w for w in re.findall(r"\w+", name.lower()) if w not in _SMALL}
        share = len(about & asked) / len(about) if about else 0.0
        if len(about) >= 2 and share >= 0.66 and share > points:
            best, points = (name, steps), share
    return best


# Watching -----------------------------------------------------------------------------------------


class _Mouse(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Watcher:
    """Follows the user's mouse and keyboard until `stop`. Listens only; nothing is held back or changed."""

    def __init__(
        self,
        lesson: Lesson,
        *,
        private: Callable[[str, str], bool],
        own: Callable[[], Iterable[int]],
        to_shot: Callable[[int, int], tuple[int, int]],
        on_step: Callable[[int], None] = lambda count: None,
        app_name: Callable[[str, int], str] = lambda app, pid: app,
    ) -> None:
        self.lesson = lesson
        self._private, self._own, self._to_shot, self._on_step, self._app_name = private, own, to_shot, on_step, app_name
        self._events: queue.Queue = queue.Queue()
        self._hook_thread = threading.Thread(target=self._hook, name="skyhover-watch-hook", daemon=True)
        self._worker = threading.Thread(target=self._work, name="skyhover-watch", daemon=True)
        self._hook_id = 0
        self._ready = threading.Event()
        self.error = ""

    def start(self) -> None:
        self._worker.start()
        self._hook_thread.start()
        self._ready.wait(2)

    def stop(self) -> list[str]:
        if self._hook_id:
            ctypes.WinDLL("user32").PostThreadMessageW(self._hook_id, 0x0012, 0, 0)
            self._hook_thread.join(2)
        self._events.put(None)
        self._worker.join(4)
        return self.lesson.finish()

    def _hook(self) -> None:
        user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")
        proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, proc, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

        def _mouse(code, wparam, lparam):
            if code >= 0 and wparam in (0x0201, 0x0204, 0x020A):
                info = _Mouse.from_address(lparam)
                self._events.put(("mouse", int(wparam), info.pt.x, info.pt.y, ctypes.c_short(info.data >> 16).value, time.monotonic()))
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def _keys(code, wparam, lparam):
            if code >= 0:
                info = _Key.from_address(lparam)
                self._events.put(("key", int(info.vk), int(info.scan), wparam in (0x0100, 0x0104), user32.GetKeyState(0x14) & 1))
            return user32.CallNextHookEx(None, code, wparam, lparam)

        keep = proc(_mouse), proc(_keys)
        module = kernel32.GetModuleHandleW(None)
        hooks = [user32.SetWindowsHookExW(kind, call, module, 0) for kind, call in ((14, keep[0]), (13, keep[1]))]
        self._hook_id = kernel32.GetCurrentThreadId()
        self._ready.set()
        if not all(hooks):
            self.error = "Windows didn't let me watch"
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
        for hook in hooks:
            if hook:
                user32.UnhookWindowsHookEx(hook)

    # The worker asks Windows what was touched. The hook itself must never wait.

    def _work(self) -> None:
        import comtypes
        import comtypes.client

        with contextlib.suppress(OSError):
            comtypes.CoInitializeEx(0)
        if getattr(sys, "frozen", False):
            comtypes.client.gen_dir = None
        mod = comtypes.client.GetModule("UIAutomationCore.dll")
        self._uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=mod.IUIAutomation)
        self._mod = mod
        user32 = ctypes.WinDLL("user32")
        mods: set[str] = set()
        accent, hover, count = "", (0, 0, Seen(), 0.0), 0
        opened = self._open_programs()
        typing_secret = [0.0, False]
        while True:
            try:
                event = self._events.get(timeout=0.12)
            except queue.Empty:
                point = wintypes.POINT()  # know the control before it is clicked: a menu is gone right after
                user32.GetCursorPos(ctypes.byref(point))
                if (point.x, point.y) != hover[:2]:
                    hover = (point.x, point.y, self._at(point.x, point.y), time.monotonic())
                self._look_in_front(opened)
                continue
            if event is None:
                return
            try:
                if event[0] == "mouse":
                    _kind, what, x, y, turn, at = event
                    app, title, pid, hwnd, shell = self._window_at(x, y)
                    if hwnd in set(self._own()):
                        continue
                    if self._private(app, title):
                        self.lesson.private()
                    elif what == 0x020A:
                        self.lesson.scroll(*self._to_shot(x, y), -turn)
                    else:
                        near = abs(hover[0] - x) < 4 and abs(hover[1] - y) < 4 and hover[2].name
                        self.lesson.click(hover[2] if near else self._at(x, y), right=what == 0x0204, at=at, spot=self._to_shot(x, y), shell=shell)
                    typing_secret[0] = 0.0
                else:
                    _kind, vk, scan, is_down, caps = event
                    if vk in _MODS:
                        (mods.add if is_down else mods.discard)(_MODS[vk])
                        continue
                    if not is_down:
                        continue
                    app, title, _pid, hwnd, _shell = self._window_in_front()
                    if hwnd in set(self._own()):
                        continue
                    if self._private(app, title):
                        self.lesson.private()
                        continue
                    held = mods - {"shift"}
                    if vk in _KEYS or vk == 0x08 or (held and held != {"ctrl", "alt"}):
                        name = _KEYS.get(vk) or ("backspace" if vk == 0x08 else chr(vk).lower() if 0x30 <= vk <= 0x5A else "")
                        if name and "win" not in mods:
                            self.lesson.key(name, mods if held or vk in _KEYS else ())
                        elif name and name != "":
                            self.lesson.key(name, mods)
                        accent = ""
                        typing_secret[0] = 0.0
                    else:
                        text, dead = self._letter(vk, scan, mods, caps)
                        if dead:
                            accent = text
                            continue
                        if accent and text:
                            text = unicodedata.normalize("NFC", text + _MARKS[accent]) if accent in _MARKS and text.isalpha() else accent + text
                            accent = ""
                        if text:
                            if time.monotonic() - typing_secret[0] > 2.0:
                                typing_secret[:] = [time.monotonic(), self._in_password()]
                            self.lesson.char(text, secret=typing_secret[1])
            except Exception:
                continue
            self._look_in_front(opened)
            if len(self.lesson.steps) != count:
                count = len(self.lesson.steps)
                self._on_step(count)

    def _look_in_front(self, opened: set[str]) -> None:
        with contextlib.suppress(Exception):
            app, title, pid, hwnd, shell = self._window_in_front()
            if app and not shell and hwnd not in set(self._own()) and not self._private(app, title):
                self.lesson.window(app, self._app_name(app, pid), was_open=app in opened)
                opened.add(app)

    def _in_password(self) -> bool:
        """Whether the keyboard is in a password field. When that cannot be told, it counts as one."""
        try:
            return bool(self._uia.GetFocusedElement().CurrentIsPassword)
        except Exception:
            return True

    def _at(self, x: int, y: int) -> Seen:
        from .controls import ROLES

        with contextlib.suppress(Exception):
            element = self._uia.ElementFromPoint(wintypes.tagPOINT(x, y) if hasattr(wintypes, "tagPOINT") else self._mod.tagPOINT(x, y))
            walker = self._uia.ControlViewWalker
            for _ in range(4):  # the text inside a button is not the button
                if not element:
                    break
                role, name = ROLES.get(int(element.CurrentControlType), ""), " ".join(str(element.CurrentName or "").split())[:120]
                if role and not name:
                    auto = str(element.CurrentAutomationId or "").strip()
                    name = auto if auto and not auto.isdigit() else ""
                if role and name and role != "Document":
                    return Seen(role, name)
                element = walker.GetParentElement(element)
        return Seen()

    @staticmethod
    def _letter(vk: int, scan: int, mods: set[str], caps: int) -> tuple[str, bool]:
        """(what the key types, whether it is an accent waiting for its letter)."""
        user32 = ctypes.WinDLL("user32")
        state = (ctypes.c_ubyte * 256)()
        for name, key in (("shift", 0x10), ("ctrl", 0x11), ("alt", 0x12)):
            state[key] = 0x80 if name in mods else 0
        state[0x14] = caps
        thread = user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), None)
        user32.GetKeyboardLayout.restype = ctypes.c_void_p
        out = ctypes.create_unicode_buffer(8)
        n = user32.ToUnicodeEx(vk, scan, state, out, 8, 4, ctypes.c_void_p(user32.GetKeyboardLayout(thread)))
        text = out.value[: abs(n)] if n else ""
        return (text, n < 0) if text.isprintable() else ("", False)

    @staticmethod
    def _describe(hwnd: int) -> tuple[str, str, int, int, bool]:
        from .uia import _process_name_for_pid

        user32 = ctypes.WinDLL("user32")
        title, kind, pid = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(64), wintypes.DWORD()
        user32.GetWindowTextW(wintypes.HWND(hwnd), title, 256)
        user32.GetClassNameW(wintypes.HWND(hwnd), kind, 64)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        app = _process_name_for_pid(pid.value) if pid.value else ""
        low = app.lower().removesuffix(".exe")
        shell = kind.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "TopLevelWindowForOverflowXamlIsland") or low in (
            "searchhost", "startmenuexperiencehost", "shellexperiencehost", "searchapp",
        )  # fmt: skip
        return app, title.value, int(pid.value), hwnd, shell

    def _window_at(self, x: int, y: int) -> tuple[str, str, int, int, bool]:
        user32 = ctypes.WinDLL("user32")
        user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        return self._describe(int(user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(x, y)), 2) or 0))

    def _window_in_front(self) -> tuple[str, str, int, int, bool]:
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        return self._describe(int(user32.GetForegroundWindow() or 0))

    @staticmethod
    def _open_programs() -> set[str]:
        from .uia import _process_name_for_pid

        user32, found = ctypes.WinDLL("user32"), set()

        def _see(hwnd, _param) -> bool:
            if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.add(_process_name_for_pid(pid.value))
            return True

        user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_see), 0)
        return found


def program_name(app: str, pid: int) -> str:
    """What the program calls itself ("Google Chrome"), as people and the Start menu do."""
    with contextlib.suppress(Exception):
        import win32api
        import win32con
        import win32process

        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            path = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            handle.Close()
        lang, page = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
        name = str(win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{lang:04x}{page:04x}\FileDescription") or "").strip()
        if 1 < len(name) <= 40:
            return name
    return re.sub(r"\.exe$", "", app, flags=re.I)
