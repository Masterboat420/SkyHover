"""SkyHover desktop entrypoint with Windows single-instance guard."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from .config import SkyHoverSettings, apply_api_keys_to_env
from .engine import SkyHoverEngine
from .overlay import ScreenOverlay
from .ui import SkyHoverBar, make_tray_icon
from .voice import VoiceRecorder
from .workflows import WorkflowStore

ERROR_ALREADY_EXISTS = 183
_MUTEX_HANDLE = None


def _acquire_single_instance() -> bool:
    """Prevent duplicate SkyHover processes from fighting over mic/hotkeys."""
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, "Local\\SkyHoverDesktopAgent")
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def main() -> int:
    if not _acquire_single_instance():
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
    voice = VoiceRecorder("parakeet:v3")
    engine = SkyHoverEngine(settings=settings, workflows=workflows)
    engine.start()

    bar = SkyHoverBar(settings=settings, workflows=workflows, overlay=overlay, engine=engine, voice=voice)
    bar.show()
    voice.preload_async(
        on_ready=lambda ok, msg: bar._sig_stt_status.emit(ok, msg),
        on_progress=lambda msg: bar._sig_stt_progress.emit(msg),
    )
    engine.warm_up_provider()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
