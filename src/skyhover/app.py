"""SkyHover desktop entrypoint with Windows single-instance guard."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from .config import SkyHoverSettings, apply_api_keys_to_env
from .engine import SkyHoverEngine
from . import startup
from .overlay import ScreenOverlay
from .ui import SkyHoverUI, make_tray_icon
from .voice import VoiceRecorder
from .workflows import WorkflowStore

ERROR_ALREADY_EXISTS = 183
_MUTEX_HANDLE = None
_INSTANCE = os.environ.get("SKYHOVER_INSTANCE", "")  # lets a test copy run beside the real one


def _acquire_single_instance() -> bool:
    """Prevent duplicate SkyHover processes from fighting over mic/hotkeys."""
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, f"Local\\SkyHoverDesktopAgent{_INSTANCE}")
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def _open_event() -> int:
    """A named signal: opening SkyHover again tells the running copy to show itself."""
    if sys.platform != "win32":
        return 0
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.restype = ctypes.c_void_p
    return int(kernel32.CreateEventW(None, False, False, f"Local\\SkyHoverShow{_INSTANCE}") or 0)


def _watch_for_reopening(on_open: Callable[[], None]) -> None:
    """Call `on_open` (from another thread) each time SkyHover is started again."""
    handle = _open_event()
    if not handle:
        return
    wait = ctypes.WinDLL("kernel32").WaitForSingleObject
    wait.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

    def _loop() -> None:
        while wait(handle, 0xFFFFFFFF) == 0:
            try:
                on_open()
            except RuntimeError:  # the app is closing
                return

    threading.Thread(target=_loop, name="skyhover-reopen", daemon=True).start()


def _show_running_copy() -> None:
    if handle := _open_event():
        if sys.platform == "win32":  # let the other copy come to the front
            ctypes.WinDLL("user32").AllowSetForegroundWindow(-1)
        ctypes.WinDLL("kernel32").SetEvent(ctypes.c_void_p(handle))


def main() -> int:
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # The one-file launcher points Windows' DLL search at its own folder, and the programs we
        # start (claude, agy) would inherit that.
        ctypes.WinDLL("kernel32").SetDllDirectoryW(None)

    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        from .selftest import run

        return run(Path(sys.argv[2]))

    if pid := startup.after(sys.argv):
        startup.wait_for(pid)
    if not _acquire_single_instance():
        _show_running_copy()
        return 0

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SkyHover.DesktopAgent.1")
        except Exception:
            pass
        try:
            from freefall._win32 import ensure_dpi_aware

            ensure_dpi_aware()
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("SkyHover")
    app.setWindowIcon(make_tray_icon())

    apply_api_keys_to_env()
    settings = SkyHoverSettings.load()
    workflows = WorkflowStore()
    overlay = ScreenOverlay()
    voice = VoiceRecorder()
    engine = SkyHoverEngine(settings=settings, workflows=workflows)
    engine.start()

    ui = SkyHoverUI(settings=settings, workflows=workflows, overlay=overlay, engine=engine, voice=voice)
    ui.show()
    if not settings.setup_done and startup.QUIET not in sys.argv:
        ui.open_setup()
    elif settings.setup_done and not settings.tour_seen and startup.QUIET not in sys.argv:
        ui.open_tour()
    _watch_for_reopening(ui.reopened.emit)
    ui.speech_ready = False
    ui.may_download = True
    voice.preload_async(
        on_ready=lambda ok, msg: ui._sig_stt_status.emit(ok, msg),
        on_progress=lambda msg: ui._sig_stt_progress.emit(msg),
    )
    if settings.setup_done:
        engine.warm_up_provider()
    ui.phone.start()
    ui.routine.start()
    app.aboutToQuit.connect(ui.phone.close)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
