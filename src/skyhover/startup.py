"""Starting with Windows, and starting again by itself."""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

NAME = "SkyHover"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
ALLOWED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
QUIET, AFTER = "--quiet", "--after"


def command(*extra: str) -> list[str]:
    """How this copy of SkyHover is started: the .exe, or Python with the module."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    windowless = Path(sys.executable).with_name("pythonw.exe")
    return [str(windowless if windowless.is_file() else sys.executable), "-m", "skyhover.app", *extra]


def _registry():
    import winreg

    return winreg


def is_on() -> bool:
    if sys.platform != "win32":
        return False
    reg = _registry()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN) as key:
            return bool(reg.QueryValueEx(key, NAME)[0])
    except OSError:
        return False


def blocked() -> bool:
    """Whether the user switched it off in Task Manager, which wins over our entry."""
    if sys.platform != "win32":
        return False
    reg = _registry()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, ALLOWED) as key:
            data = reg.QueryValueEx(key, NAME)[0]
            return bool(data) and data[0] % 2 == 1
    except (OSError, TypeError, IndexError):
        return False


def switch(on: bool) -> None:
    """Raises OSError if Windows does not allow it."""
    reg = _registry()
    with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            reg.SetValueEx(key, NAME, 0, reg.REG_SZ, subprocess.list2cmdline(command(QUIET)))
        else:
            with contextlib.suppress(FileNotFoundError):
                reg.DeleteValue(key, NAME)


def keep_up_to_date() -> None:
    """The .exe may have been moved since it was switched on."""
    if is_on():
        with contextlib.suppress(OSError):
            switch(True)


def start_again() -> None:
    """Start a new copy that waits until this one has closed."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # a one-file app must unpack itself afresh, not share our folder
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # on its own, not ended together with this one
    subprocess.Popen(command(AFTER, str(os.getpid()), QUIET), env=env, creationflags=flags, close_fds=True, cwd=str(Path.home()))


def wait_for(pid: int, seconds: float = 25.0) -> None:
    """Until that copy of SkyHover has closed."""
    if sys.platform != "win32" or pid <= 0:
        return
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        kernel.WaitForSingleObject(wintypes.HANDLE(handle), int(seconds * 1000))
        kernel.CloseHandle(wintypes.HANDLE(handle))


def after(args: list[str]) -> int:
    """The process to wait for, from the command line. 0 if none."""
    with contextlib.suppress(ValueError, IndexError):
        return int(args[args.index(AFTER) + 1])
    return 0
