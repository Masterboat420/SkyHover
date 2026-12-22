"""Speaking through the screen reader somebody already uses, in its voice and on its braille display.

NVDA is reached through its own controller client (LGPL 2.1, see assets/nvda), JAWS through its
COM interface. Narrator has no such way in, so SkyHover keeps its own voice beside it.
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from xml.sax.saxutils import escape

NVDA_CLIENT = Path("assets") / "nvda" / "nvdaControllerClient.dll"
LOOK_EVERY_S = 2.0


def spoken_seconds(text: str) -> float:
    """About how long a screen reader takes, for readers that do not say when they are done."""
    return min(40.0, 0.4 + len(text) / 16)


class _Nvda:
    name = "NVDA"

    def __init__(self, client: Path) -> None:
        self._dll = ctypes.WinDLL(str(client))
        self._dll.nvdaController_speakText.argtypes = [ctypes.c_wchar_p]
        self._dll.nvdaController_brailleMessage.argtypes = [ctypes.c_wchar_p]
        self._dll.nvdaController_speakSsml.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int, ctypes.c_ubyte]

    def running(self) -> bool:
        return self._dll.nvdaController_testIfRunning() == 0

    def speak(self, text: str, stopped: Callable[[], bool]) -> bool:
        self._dll.nvdaController_brailleMessage(text)
        # From NVDA 2024.1 on this returns when the text has been said, or was cut off
        said, answer = threading.Event(), [1]

        def _say() -> None:
            with contextlib.suppress(Exception):
                answer[0] = self._dll.nvdaController_speakSsml(f"<speak>{escape(text)}</speak>", -1, 0, 0)
            said.set()

        threading.Thread(target=_say, name="skyhover-nvda", daemon=True).start()
        # Never much longer than the text takes: NVDA may be busy with something else, or paused
        _wait(3.0 + 1.6 * spoken_seconds(text), lambda: stopped() or said.is_set())
        if answer[0] == 0 or not said.is_set() or stopped():
            return True
        if self._dll.nvdaController_speakText(text) != 0:
            return False
        _wait(spoken_seconds(text), stopped)
        return True

    def cancel(self) -> None:
        self._dll.nvdaController_cancelSpeech()


class _Jaws:
    name = "JAWS"

    def __init__(self) -> None:
        self._local = threading.local()

    def running(self) -> bool:
        return bool(ctypes.WinDLL("user32").FindWindowW("JFWUI2", None))

    def _api(self):
        if not hasattr(self._local, "api"):
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            self._local.api = win32com.client.Dispatch("FreedomSci.JawsApi")
        return self._local.api

    def speak(self, text: str, stopped: Callable[[], bool]) -> bool:
        if not self._api().SayString(text, False):
            return False
        _wait(spoken_seconds(text), stopped)
        return True

    def cancel(self) -> None:
        self._api().StopSpeech()


def _wait(seconds: float, stopped: Callable[[], bool]) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until and not stopped():
        time.sleep(0.05)


class ScreenReader:
    """The one that is running, if any. Safe to use from any thread."""

    def __init__(self, kinds: Callable[[], list] | None = None, locked: Callable[[], bool] | None = None) -> None:
        self._make, self._locked = kinds or _kinds, locked or _locked
        self._kinds: list | None = None
        self._found = None
        self._looked = float("-inf")
        self._lock = threading.Lock()

    def _active(self):
        with self._lock:
            now = time.monotonic()
            if now - self._looked < LOOK_EVERY_S:
                return self._found
            self._looked = now
            if self._kinds is None:
                self._kinds = self._make()
            self._found = None
            for kind in self._kinds:
                try:
                    if kind.running():
                        self._found = kind
                        break
                except Exception:
                    continue
            return self._found

    @property
    def name(self) -> str:
        """"NVDA", "JAWS" or ""."""
        found = self._active()
        return found.name if found else ""

    def speak(self, text: str, stopped: Callable[[], bool] = lambda: False) -> bool:
        """Say it and wait until it is said. False if no screen reader took it."""
        found = self._active()
        if found is None or self._locked():  # nothing private is read out at the lock screen
            return False
        try:
            return found.speak(text, stopped)
        except Exception:
            self._looked = float("-inf")
            return False

    def cancel(self) -> None:
        found = self._found
        if found is not None:
            try:
                found.cancel()
            except Exception:
                pass


def _kinds() -> list:
    if sys.platform != "win32":
        return []
    from .config import resource_path

    kinds: list = []
    try:
        kinds.append(_Nvda(resource_path(*NVDA_CLIENT.parts)))
    except OSError:
        pass
    kinds.append(_Jaws())
    return kinds


def _locked() -> bool:
    from .remote.touch import blocked_by_windows

    return blocked_by_windows() == "locked"


# Finding one's way ---------------------------------------------------------------------------------


def focused_control() -> tuple[str, str, str]:
    """(kind, name, value) of the control the keyboard is on. A password's value is never read."""
    if sys.platform != "win32":
        return "", "", ""
    try:
        import comtypes
        import comtypes.client

        comtypes.CoInitializeEx(0)
        try:
            if getattr(sys, "frozen", False):
                comtypes.client.gen_dir = None
            mod = comtypes.client.GetModule("UIAutomationCore.dll")
            uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=mod.IUIAutomation)
            element = uia.GetFocusedElement()
            kind, name, value = str(element.CurrentLocalizedControlType or ""), str(element.CurrentName or ""), ""
            if element.CurrentIsPassword:
                kind = "password field"
            elif pattern := element.GetCurrentPattern(10002):
                value = str(pattern.QueryInterface(mod.IUIAutomationValuePattern).CurrentValue or "")
            element = uia = pattern = None
            return kind, name[:120], value[:200]
        finally:
            comtypes.CoUninitialize()
    except Exception:
        return "", "", ""
