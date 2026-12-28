"""Keeps the list of microphones and speakers up to date.

The sound library lists them once, when it loads, so earbuds connected later stay unknown to it. Making it look
again also cuts off every sound it is playing or recording, so that only happens while there is none.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator

_lock = threading.RLock()
_open: set[object] = set()  # one for each microphone or speaker in use
_seen: tuple[str, ...] | None = None  # what was connected when the library last looked


class _Caps(ctypes.Structure):
    """The start of WAVEINCAPSW and WAVEOUTCAPSW, with room for the rest of either."""

    _fields_ = [("ids", ctypes.c_ushort * 2), ("version", ctypes.c_uint), ("name", ctypes.c_wchar * 32), ("rest", ctypes.c_ubyte * 32)]


def connected() -> tuple[str, ...]:
    """The microphones and speakers Windows has right now. Takes a fraction of a millisecond."""
    if sys.platform != "win32":
        return ()
    names = []
    try:
        winmm = ctypes.WinDLL("winmm")
        for way, size in (("In", 80), ("Out", 84)):
            for i in range(getattr(winmm, f"wave{way}GetNumDevs")()):
                caps = _Caps()
                getattr(winmm, f"wave{way}GetDevCapsW")(ctypes.c_size_t(i), ctypes.byref(caps), size)
                names.append(f"{way} {caps.name}")
    except (OSError, AttributeError):
        pass
    return tuple(names)


def library(again: bool = False) -> Any:
    """The sound library, knowing what is connected now. `again`: look even if nothing seems to have changed."""
    global _seen
    with _lock:
        now, loaded = connected(), "sounddevice" in sys.modules
        import sounddevice as sd

        if not loaded:
            _seen = now
        elif not _open and (again or now != _seen):
            _seen = None  # so that a failure here is tried again next time
            try:
                sd._terminate()
            except Exception:
                pass
            sd._initialize()
            _seen = now
        return sd


def _use(again: bool = False) -> tuple[Any, object]:
    with _lock:
        sd, use = library(again), object()
        _open.add(use)
        return sd, use


def done(use: object) -> None:
    """Its stream is closed. Saying so twice does no harm."""
    with _lock:
        _open.discard(use)


@contextmanager
def playing() -> Iterator[Any]:
    """The sound library, for as long as something is played with it."""
    sd, use = _use()
    try:
        yield sd
    finally:
        done(use)


def opened(open_it: Callable[[Any, object], str]) -> str:
    """Runs `open_it(library, use)`, which opens a microphone and calls `done(use)` once that is closed again.

    If it fails, the list may be out of date in a way that does not show: look again and try once more.
    """
    for last in (False, True):
        sd, use = _use(again=last)
        try:
            return open_it(sd, use)
        except Exception:
            done(use)
            if last or _open:
                raise
    raise AssertionError
