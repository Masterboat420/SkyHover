"""SkyHover execution engine: streaming execution, multi-monitor, adaptive wait, focus/open, memory."""

from __future__ import annotations

import asyncio
import ctypes
import datetime
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import mss
from PIL import Image

from freefall import instant as ff_instant
from freefall.act.executor import Executor
from freefall.act.interrupt import UserInputMonitor
from freefall.act.mapping import Mapping
from freefall.act.windows import WindowsBackend
from freefall.brain.prompt import build_context, system_prompt
from freefall.capture.displays_win import list_displays
from freefall.capture.gate import diff_score, downscale, encode_jpeg, thumbnail
from freefall.clock import SessionClock
from freefall.commands import Command, LineParser, Rejected, describe_command, parse_line
from freefall.providers.base import Message
from freefall.safety.gate import SafetyGate, Verdict
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

from .config import DATA_DIR, FREEFALL_EXE, FREEFALL_WINDOWS_EXE, SkyHoverSettings
from .memory import MemoryStore
from .providers import get_warm_session_status, is_warm_cli_provider, reset_all_warm_sessions, resolve_provider
from .router import classify_task, run_background_subagent
from .uia import _find_target_hwnd, _process_name_for_pid, extract_foreground_uia
from .voice import LocalSpeaker
from .workflows import WorkflowStore, render_commands

MAX_IMAGE_EDGE = 1024
JPEG_QUALITY = 68
FAST_PASTE_THRESHOLD = 120
MAX_TYPE_CHUNK = 900
VK_PACKET = 0xE7  # Windows synthetic Unicode key event (never from a physical keyboard)
LOG_PATH = DATA_DIR / "skyhover.log"
MAX_LOG_BYTES = 2 * 1024 * 1024

_APP_ALIASES: dict[str, str] = {
    "paint": "mspaint.exe",
    "ms paint": "mspaint.exe",
    "microsoft paint": "mspaint.exe",
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "task manager": "taskmgr.exe",
}

_SCROLL_WORD_RE = re.compile(
    r"^\s*scroll\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(down|up|left|right)(?:\s+(\d+(?:\.\d+)?))?\s*$",
    re.I,
)
_FUNC_CALL_RE = re.compile(
    r"^\s*(click|move|double)\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)\s*$",
    re.I,
)
_FOCUS_CMD_RE = re.compile(r'^\s*focus\s+"([^"]+)"\s*$|^\s*focus\s+(.+?)\s*$', re.I)


def _normalize_command_line(line: str) -> str:
    """Fix common harmless model syntax slips before handing to Freefall's LineParser."""
    m = _SCROLL_WORD_RE.match(line)
    if m:
        x, y, direction, mag = m.group(1), m.group(2), m.group(3).lower(), m.group(4)
        n = float(mag) if mag is not None else 3.0
        px = max(60, int(round(n * 120))) if n <= 20 else int(round(n))
        dx, dy = 0, 0
        if direction == "down":
            dy = px
        elif direction == "up":
            dy = -px
        elif direction == "right":
            dx = px
        elif direction == "left":
            dx = -px
        return f"scroll {x} {y} {dx} {dy}"
    m2 = _FUNC_CALL_RE.match(line)
    if m2:
        return f"{m2.group(1).lower()} {m2.group(2)} {m2.group(3)}"
    return line


def _normalize_chunk(buf: list[str], chunk: str, *, flush: bool = False) -> list[str]:
    """Buffer text into complete lines so _normalize_command_line sees whole commands."""
    buf[0] += chunk
    out: list[str] = []
    while "\n" in buf[0]:
        line, buf[0] = buf[0].split("\n", 1)
        out.append(_normalize_command_line(line) + "\n")
    if flush and buf[0].strip():
        out.append(_normalize_command_line(buf[0]) + "\n")
        buf[0] = ""
    return out


def _try_parse_custom_focus(line: str) -> Command | None:
    m = _FOCUS_CMD_RE.match(line.strip())
    if not m:
        return None
    target = (m.group(1) or m.group(2) or "").strip()
    if not target or target.startswith("#"):
        return None
    return Command("focus", {"target": target}, f'focus "{target}"')


def _handle_user_input_event(
    mode: str,
    started_at: float,
    kind: str,
    keycode: int | None,
    at: float,
    *,
    is_acting: bool = True,
) -> str | None:
    """Return a kill-switch reason if this event counts as user takeover, else None."""
    if mode != "drive" or not is_acting or at - started_at <= 0.5:
        return None
    if kind == "key_down" and keycode == VK_PACKET:
        return None
    if kind in ("mouse_down", "key_down", "scroll"):
        detail = f"{kind} vk=0x{keycode:02x}" if keycode is not None else kind
        return f"User took over input ({detail})"
    return None


@dataclass
class OverlayShape:
    kind: str  # dot | box | arrow | clear
    x: int = 0
    y: int = 0
    x2: int = 0
    y2: int = 0
    w: int = 0
    h: int = 0
    label: str = ""
    color: str = "cyan"  # cyan | amber | emerald | red


@dataclass
class EngineCallbacks:
    on_state: Callable[[str, str], None] = lambda state, detail: None
    on_log: Callable[[str, str], None] = lambda level, message: None
    on_overlay: Callable[[OverlayShape], None] = lambda shape: None
    on_toast: Callable[[str, str], None] = lambda text, color: None
    on_display_changed: Callable[[DisplayGeometry], None] = lambda display: None
    on_context_update: Callable[[int, int], None] = lambda used, limit: None
    on_approval: Callable[[str, str], Awaitable[bool]] | None = None
    on_run_finished: Callable[[bool, list[str]], None] = lambda ok, cmds: None


def _write_log_file(level: str, message: str, path: Path | None = None) -> None:
    target = path or LOG_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size > MAX_LOG_BYTES:
            data = target.read_bytes()[-MAX_LOG_BYTES // 2 :]
            target.write_bytes(data)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with target.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] [{level}] {message}\n")
    except Exception:
        pass


def _select_display(
    displays: Sequence[DisplayGeometry],
    display_mode: str,
    exclude_hwnds: Sequence[int] = (),
) -> DisplayGeometry:
    if not displays:
        return DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0, True)
    mode = (display_mode or "active").strip().lower()
    if mode != "active":
        for d in displays:
            if str(d.display_id) == mode:
                return d
    if sys.platform == "win32":
        try:
            hwnd = _find_target_hwnd(exclude_hwnds)
            if hwnd:
                rect = wintypes.RECT()
                ctypes.WinDLL("user32").GetWindowRect(hwnd, ctypes.byref(rect))
                cx = (rect.left + rect.right) / 2.0
                cy = (rect.top + rect.bottom) / 2.0
                for d in displays:
                    if d.x <= cx < d.x + d.width_pt and d.y <= cy < d.y + d.height_pt:
                        return d
        except Exception:
            pass
    return displays[0]


def _grab_display_image(display: DisplayGeometry) -> Image.Image:
    with mss.mss() as sct:
        mon = {
            "left": int(display.x),
            "top": int(display.y),
            "width": int(display.width_pt),
            "height": int(display.height_pt),
        }
        shot = sct.grab(mon)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def capture_display_frame(
    seq: int = 1,
    display_mode: str = "active",
    exclude_hwnds: Sequence[int] = (),
    max_edge: int = MAX_IMAGE_EDGE,
) -> Frame:
    """Capture the chosen Windows display into a Freefall Frame."""
    displays = list_displays()
    target = _select_display(displays, display_mode, exclude_hwnds)
    img = _grab_display_image(target)
    scaled = downscale(img, max_edge)
    jpeg = encode_jpeg(scaled, quality=JPEG_QUALITY)
    return Frame(
        seq=seq,
        t=time.monotonic(),
        width=scaled.width,
        height=scaled.height,
        jpeg=jpeg,
        display=target,
    )


def capture_primary_frame(seq: int = 1, max_edge: int = MAX_IMAGE_EDGE) -> Frame:
    """Backward-compatible helper capturing the primary display."""
    return capture_display_frame(seq=seq, display_mode="1", max_edge=max_edge)


async def _adaptive_wait(
    ms: int,
    display: DisplayGeometry | None,
    killswitch: KillSwitch,
    *,
    capture_thumb: Callable[[], Image.Image] | None = None,
    poll_interval_s: float = 0.25,
    settle_threshold: float = 1.5,
) -> int:
    """Wait up to `ms`, exiting early once 2 consecutive screen thumbnails settle.

    Returns actual elapsed milliseconds.
    """
    cap_ms = max(0, min(10_000, int(ms)))
    if cap_ms <= 0:
        return 0
    t0 = time.monotonic()
    if cap_ms < 800 or (display is None and capture_thumb is None):
        deadline = t0 + cap_ms / 1000.0
        while not killswitch.stopped and time.monotonic() < deadline:
            await asyncio.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        return int((time.monotonic() - t0) * 1000)

    def _grab_thumb() -> Image.Image:
        if capture_thumb is not None:
            return capture_thumb()
        assert display is not None
        return thumbnail(_grab_display_image(display))

    initial_s = min(0.4, cap_ms / 2000.0)
    await asyncio.sleep(initial_s)
    prev: Image.Image | None = None
    try:
        prev = _grab_thumb()
    except Exception:
        prev = None
    calm_streak = 0
    deadline = t0 + cap_ms / 1000.0
    while not killswitch.stopped and time.monotonic() < deadline:
        await asyncio.sleep(min(poll_interval_s, max(0.0, deadline - time.monotonic())))
        if killswitch.stopped:
            break
        try:
            cur = _grab_thumb()
        except Exception:
            continue
        score = diff_score(prev, cur)
        prev = cur
        if score < settle_threshold:
            calm_streak += 1
            if calm_streak >= 2:
                break
        else:
            calm_streak = 0
    return int((time.monotonic() - t0) * 1000)


def _clipboard_get_text() -> str | None:
    import win32clipboard
    import win32con

    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                return None
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.03)
    return None


def _clipboard_set_text(text: str) -> bool:
    import win32clipboard
    import win32con

    last_err = None
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception as exc:
            last_err = exc
            time.sleep(0.03)
    if last_err is not None:
        raise last_err
    return False


async def _paste_text_windows(text: str, executor: Executor, frame: Frame) -> tuple[str, str | None]:
    """Fast clipboard paste for long type strings (restores prior clipboard)."""
    trailing_enter = text.endswith("\n")
    body = text[:-1] if trailing_enter else text
    saved: str | None = None
    pasted = False
    try:
        saved = _clipboard_get_text()
        if body:
            _clipboard_set_text(body)
            pasted = True
            paste_cmd = parse_line("press ctrl+v")
            assert isinstance(paste_cmd, Command)
            res = await executor.execute(paste_cmd, frame)
            if res.error:
                return "paste", res.error
            await asyncio.sleep(0.12)
        if trailing_enter:
            enter_cmd = parse_line("press return")
            assert isinstance(enter_cmd, Command)
            res = await executor.execute(enter_cmd, frame)
            if res.error:
                return "paste", res.error
        return f"pasted {len(body)} chars" + (" + Enter" if trailing_enter else ""), None
    except Exception:
        for i in range(0, len(text), MAX_TYPE_CHUNK):
            piece = text[i : i + MAX_TYPE_CHUNK]
            chunk_cmd = Command("type", {"text": piece}, f"type ({len(piece)} chars)")
            res = await executor.execute(chunk_cmd, frame)
            if res.error:
                return "chunked", res.error
        return f"typed {len(text)} chars in chunks", None
    finally:
        if pasted and saved is not None:
            try:
                _clipboard_set_text(saved)
            except Exception:
                pass


def _focus_hwnd_windows(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    SW_RESTORE = 9
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        return bool(user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def _focus_window_windows(app_query: str, exclude_hwnds: Sequence[int] = ()) -> str | None:
    """Find a visible window matching process name or title and bring it to front."""
    if sys.platform != "win32":
        return None
    q = app_query.strip().lower()
    if not q:
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    excluded = {int(h) for h in exclude_hwnds if h}
    own_pid = os.getpid()
    matches: list[tuple[int, str, str]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if int(hwnd) in excluded or not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own_pid:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        pname = _process_name_for_pid(int(pid.value))
        if q in pname.lower() or q in title.lower():
            matches.append((int(hwnd), pname, title))
        return True

    cb = EnumWindowsProc(_cb)
    user32.EnumWindows(cb, 0)
    if not matches:
        return None
    hwnd, pname, title = matches[0]
    _focus_hwnd_windows(hwnd)
    return f"{pname or 'window'} — {title[:60]}"


def _resolve_open_target(target: str) -> str:
    t = target.strip()
    lower = t.lower()
    if lower.startswith(("http://", "https://")):
        return t
    return _APP_ALIASES.get(lower, t)


def _safe_open_windows(target: str, exclude_hwnds: Sequence[int] = ()) -> str:
    """Focus an already-open matching app first, or open via friendly alias / os.startfile."""
    t = target.strip()
    if not t:
        return "empty target"
    lower = t.lower()
    if not lower.startswith(("http://", "https://")):
        if lower in ("fusion", "fusion 360", "fusion360"):
            focused = _focus_window_windows("fusion", exclude_hwnds)
            if focused:
                return f"focused {focused}"
        # Prefer focusing an existing Paint/Chrome/etc. window? Only if exact exe matches fusion; else launch.
    resolved = _resolve_open_target(t)
    os.startfile(resolved)
    return f"opened {resolved}"


def _command_to_overlay(cmd: Command, mapping: Mapping, mode: str) -> OverlayShape | None:
    color = "amber" if mode == "dry-run" else "emerald" if mode == "guide" else "cyan"
    a = cmd.args
    if cmd.verb in ("click", "double", "move", "point"):
        x, y = mapping.to_global(a.get("x", 0), a.get("y", 0))
        label = a.get("label") or describe_command(cmd)
        return OverlayShape(kind="dot", x=int(x), y=int(y), label=label, color=color)
    if cmd.verb == "drag":
        x1, y1 = mapping.to_global(a.get("x1", 0), a.get("y1", 0))
        x2, y2 = mapping.to_global(a.get("x2", 0), a.get("y2", 0))
        return OverlayShape(kind="arrow", x=int(x1), y=int(y1), x2=int(x2), y2=int(y2), label="drag", color=color)
    if cmd.verb in ("box", "highlight"):
        x, y = mapping.to_global(a.get("x", 0), a.get("y", 0))
        w, h = mapping.scale_delta(a.get("w", 80), a.get("h", 40))
        return OverlayShape(
            kind="box",
            x=int(x),
            y=int(y),
            w=max(10, int(w)),
            h=max(10, int(h)),
            label=a.get("label") or "",
            color=color,
        )
    if cmd.verb == "circle":
        x, y = mapping.to_global(a.get("x", 0), a.get("y", 0))
        r, _ = mapping.scale_delta(a.get("r", 30), a.get("r", 30))
        rad = max(12, int(r))
        return OverlayShape(
            kind="box",
            x=int(x - rad),
            y=int(y - rad),
            w=rad * 2,
            h=rad * 2,
            label=a.get("label") or "",
            color=color,
        )
    if cmd.verb == "arrow":
        x1, y1 = mapping.to_global(a.get("x1", 0), a.get("y1", 0))
        x2, y2 = mapping.to_global(a.get("x2", 0), a.get("y2", 0))
        return OverlayShape(
            kind="arrow",
            x=int(x1),
            y=int(y1),
            x2=int(x2),
            y2=int(y2),
            label=a.get("label") or "",
            color=color,
        )
    if cmd.verb == "clear":
        return OverlayShape(kind="clear")
    return None


class _NullBackend:
    def post(self, e) -> None:
        return None


class SkyHoverEngine:
    """Runs agent tasks on a dedicated asyncio thread with SafetyGate, streaming exec, and memory."""

    def __init__(
        self,
        settings: SkyHoverSettings,
        workflows: WorkflowStore | None = None,
        memory: MemoryStore | None = None,
        callbacks: EngineCallbacks | None = None,
        speaker: LocalSpeaker | None = None,
        frame_provider: Callable[[int], Frame] | None = None,
        backend_factory: Callable[[], Any] | None = None,
        install_hooks: bool = True,
        log_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self.workflows = workflows or WorkflowStore()
        self.memory = memory or MemoryStore()
        self.cb = callbacks or EngineCallbacks()
        self.speaker = speaker or LocalSpeaker()
        self._frame_provider = frame_provider
        self._backend_factory = backend_factory or WindowsBackend
        self._install_hooks = install_hooks
        self._log_path = log_path or (settings._path.parent / "skyhover.log" if settings._path else LOG_PATH)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._current_task: asyncio.Task | None = None
        self._killswitch = KillSwitch()
        self._running = False
        self._is_acting = False
        self._bg_jobs = 0
        self._last_scroll: tuple[float, int, int] | None = None
        self._last_target_hwnd: int = 0
        self.last_run_commands: list[str] = []
        self.exclude_hwnds: list[int] = []

    @property
    def is_running(self) -> bool:
        return self._running

    def _log(self, level: str, message: str) -> None:
        _write_log_file(level, message, self._log_path)
        self.cb.on_log(level, message)

    def _toast(self, text: str, color: str = "cyan") -> None:
        if self.settings.show_toast and text.strip():
            self.cb.on_toast(text.strip()[:120], color)

    def _update_context_badge(self) -> None:
        try:
            used, limit = get_warm_session_status(self.settings.provider)
            self.cb.on_context_update(used, limit)
        except Exception:
            pass

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="skyhover-engine", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            loop.close()

    def shutdown(self) -> None:
        self.stop("Shutting down")
        self.speaker.shutdown()
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def stop(self, reason: str = "Stopped by user") -> None:
        self._killswitch.trigger(reason)
        self.speaker.stop()
        self.cb.on_overlay(OverlayShape(kind="clear"))
        if self._loop and self._current_task and not self._current_task.done():
            self._loop.call_soon_threadsafe(self._current_task.cancel)

    def warm_up_provider(self, provider_spec: str | None = None) -> None:
        """Pre-warm persistent model sessions (e.g. Antigravity CLI) in the background."""
        if self._loop is None or not self._loop.is_running():
            self.start()
        assert self._loop is not None
        target_spec = (provider_spec or self.settings.provider).strip()

        async def _warm() -> None:
            try:
                vendor = target_spec.split(":", 1)[0].strip().lower()
                if vendor in ("antigravity", "agy"):
                    from .providers.antigravity import find_agy

                    if not find_agy():
                        self._log(
                            "warn",
                            "Antigravity CLI (agy) not found. Install & sign in to Google Antigravity, "
                            "or open ⚙ Models to pick Claude Code, an API key, or a local model.",
                        )
                        return
                elif vendor in ("claude-code", "claude-cli"):
                    from .providers.claude_code import find_claude

                    if not find_claude():
                        self._log(
                            "warn",
                            "Claude Code CLI (claude) not found. Install Claude Code, "
                            "or open ⚙ Models to pick Antigravity, an API key, or a local model.",
                        )
                        return
                provider = resolve_provider(target_spec, self.settings)
                warm_fn = getattr(provider, "warm_up", None)
                if callable(warm_fn):
                    self._log("info", f"Pre-warming {provider.name}…")
                    t0 = time.perf_counter()
                    await warm_fn()
                    self._log("info", f"Warm session ready ({time.perf_counter() - t0:.1f}s)")
                if target_spec == self.settings.provider:
                    self._update_context_badge()
            except Exception as exc:
                self._log("warn", f"Pre-warm skipped: {exc}")

        asyncio.run_coroutine_threadsafe(_warm(), self._loop)

    def reset_session_context(self, *, rewarm: bool = False) -> None:
        """Close persistent warm sessions cleanly to start a fresh chat context."""
        if self._loop is None or not self._loop.is_running():
            return

        async def _reset() -> None:
            try:
                await reset_all_warm_sessions()
                self._log("info", "Session context reset to fresh turn-based memory.")
                self._update_context_badge()
                if rewarm:
                    provider = resolve_provider(self.settings.provider, self.settings)
                    warm_fn = getattr(provider, "warm_up", None)
                    if callable(warm_fn):
                        self._log("info", f"Re-warming {provider.name}…")
                        await warm_fn()
                        self._update_context_badge()
            except Exception as exc:
                self._log("warn", f"Context reset warning: {exc}")

        asyncio.run_coroutine_threadsafe(_reset(), self._loop)

    def run_hermes_prompt(self, prompt: str) -> None:
        """Run a Hermes Agent tool/CAD command directly via the `hermes -z` CLI bridge."""
        clean = prompt.strip()
        if not clean:
            return
        if self._loop is None or not self._loop.is_running():
            self.start()
        assert self._loop is not None

        async def _run() -> None:
            self.cb.on_state("thinking", f"Hermes: {clean[:48]}")
            self._log("user", f"/hermes {clean}")
            self._toast(f"Hermes: {clean[:48]}", "violet")
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                proc = await asyncio.create_subprocess_exec(
                    "hermes",
                    "-z",
                    clean,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    creationflags=creationflags,
                )
                assert proc.stdout is not None
                lines: list[str] = []
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    txt = raw.decode("utf-8", "replace").rstrip()
                    if txt:
                        lines.append(txt)
                        self._log("say", txt)
                await proc.wait()
                summary = lines[-1] if lines else "Hermes finished."
                self._toast(summary, "emerald")
                self.cb.on_state("idle", "Hermes done")
            except Exception as exc:
                self._log("error", f"Hermes bridge error: {exc}")
                self.cb.on_state("error", str(exc)[:60])

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    def spawn_background_subagent(self, prompt: str) -> None:
        """Run a read-only non-GUI sub-agent in parallel (never touches mouse or keyboard)."""
        clean = prompt.strip()
        if not clean:
            return
        if self._loop is None or not self._loop.is_running():
            self.start()
        assert self._loop is not None

        async def _bg() -> None:
            self._bg_jobs += 1
            job_id = self._bg_jobs
            sub_spec = self.settings.subagent_provider
            self._log("info", f"🤖 [sub-agent #{job_id}] started ({sub_spec}): {clean}")
            self._toast(f"🤖 Sub-agent #{job_id} researching…", "violet")
            t0 = time.perf_counter()
            try:
                result = await run_background_subagent(clean, sub_spec, self.settings)
                dt = time.perf_counter() - t0
                self._log("say", f"🤖 [sub-agent #{job_id} done in {dt:.1f}s] {result}")
                self._toast(f"🤖 Sub-agent #{job_id} done ({dt:.1f}s)", "emerald")
                if self.settings.speak_replies:
                    self.speaker.speak(result[:220])
                if self.settings.persistent_memory and result.strip():
                    try:
                        self.memory.add_note(f"Research ({clean[:60]}): {result[:220]}", app="subagent")
                    except Exception:
                        pass
            except Exception as exc:
                self._log("error", f"🤖 [sub-agent #{job_id} failed] {exc}")
                self._toast(f"🤖 Sub-agent #{job_id} failed", "red")

        asyncio.run_coroutine_threadsafe(_bg(), self._loop)

    def submit_task(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            return
        # Allow Tier 4 background sub-agents to run concurrently even while a GUI task is busy
        if self.settings.subagents_enabled:
            decision = classify_task(clean, self.settings)
            if decision.background_only:
                self.spawn_background_subagent(decision.cleaned_task)
                return
        if self._running:
            self._log("warn", "A task is already running — press Stop or Esc×2 first.")
            return
        if self._loop is None or not self._loop.is_running():
            self.start()
        assert self._loop is not None
        self._killswitch = KillSwitch()
        self._running = True
        self._current_task = asyncio.run_coroutine_threadsafe(self._execute_task(clean), self._loop)  # type: ignore[assignment]

    def _say(self, text: str) -> None:
        self._log("say", text)
        self._toast(text, "cyan")
        if self.settings.speak_replies:
            self.speaker.speak(text)

    async def _confirm_callback(self, cmd: Command, verdict: Verdict) -> bool:
        if self.settings.mode in ("dry-run", "guide"):
            self._log("warn", f"would ask: {describe_command(cmd)} ({verdict.reason})")
            return True
        if self.settings.safety_mode == "yolo":
            self._log("warn", f"YOLO auto-allowed: {describe_command(cmd)} ({verdict.reason})")
            return True
        if self.cb.on_approval is None:
            return False
        self.cb.on_state("confirm", f"Approve: {describe_command(cmd)}")
        try:
            approved = await self.cb.on_approval(describe_command(cmd), verdict.reason or "Sensitive action")
        except Exception:
            approved = False
        self.cb.on_state("acting" if approved else "paused", "Approved" if approved else "Denied")
        return bool(approved)

    def _safe_capture(self, seq: int) -> Frame:
        if self._frame_provider is not None:
            frame = self._frame_provider(seq)
        else:
            frame = capture_display_frame(
                seq=seq,
                display_mode=self.settings.display_mode,
                exclude_hwnds=self.exclude_hwnds,
            )
        if frame.display is not None:
            self.cb.on_display_changed(frame.display)
        return frame

    def _ensure_target_focused(self) -> None:
        if sys.platform != "win32" or not self._last_target_hwnd:
            return
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            fg = int(user32.GetForegroundWindow() or 0)
            if fg in self.exclude_hwnds:
                _focus_hwnd_windows(self._last_target_hwnd)
        except Exception:
            pass

    async def _execute_task(self, task_text: str) -> None:
        recorded: list[str] = []
        ok = False
        monitor: UserInputMonitor | None = None
        last_app = ""
        last_summary = ""
        try:
            self.cb.on_state("thinking", task_text[:60])
            self._log("user", f"> {task_text}")

            # 0a. Saved workflow fast path (0 tokens, supports {{params}})
            wf_match = self.workflows.match_voice_trigger_with_params(task_text)
            if wf_match is not None:
                wf, params = wf_match
                cmds_to_run = render_commands(wf, params)
                p_note = f" params={params}" if params else ""
                self._log("info", f"Replaying workflow '{wf.name}' ({len(cmds_to_run)} steps, 0 tokens{p_note})")
                self._toast(f"⚡ Workflow: {wf.name}", "emerald")
                ok, recorded = await self._run_command_lines(
                    cmds_to_run,
                    frame=self._safe_capture(1),
                    mode=self.settings.mode,
                    context=f"workflow:{wf.name}",
                )
                return

            # 0b. Background mode via freefall-windows.exe
            if self.settings.mode == "background":
                ok = await self._run_background_mode(task_text)
                return

            # Install Windows Esc×2 + takeover monitor for Drive/Dry-run
            if self._install_hooks and sys.platform == "win32":
                started_at = time.monotonic()

                def _on_user(kind: str, keycode: int | None, at: float) -> None:
                    if self._killswitch.stopped:
                        return
                    reason = _handle_user_input_event(
                        self.settings.mode,
                        started_at,
                        kind,
                        keycode,
                        at,
                        is_acting=self._is_acting,
                    )
                    if reason:
                        self._log("warn", reason)
                        self._killswitch.trigger(reason)

                def _on_kill() -> None:
                    self._killswitch.trigger("Esc pressed twice")

                monitor = UserInputMonitor(self._killswitch, on_user_input=_on_user, on_kill=_on_kill)
                monitor.start()

            frame = self._safe_capture(1)

            # 0c. Instant command fast path (0 tokens!)
            intent = ff_instant.match(
                task_text,
                last_scroll=self._last_scroll,
                now=time.monotonic(),
                platform="windows",
            )
            if intent is not None:
                pointer: tuple[int, int] | None = None
                try:
                    from freefall.capture.displays_win import cursor_position

                    gx, gy = cursor_position()
                    pointer = Mapping.for_frame(frame).to_shot(gx, gy)
                except Exception:
                    pointer = None
                lines = ff_instant.plan(intent, frame.width, frame.height, pointer=pointer)
                self._log("info", f"Instant command (0 tokens): {' ; '.join(lines)}")
                ok, recorded = await self._run_command_lines(lines, frame=frame, mode=self.settings.mode, context=task_text)
                return

            # 1. Full vision-planning loop with TRUE streaming command execution
            active_provider_spec = self.settings.provider
            research_block = ""
            if self.settings.subagents_enabled:
                decision = classify_task(task_text, self.settings)
                active_provider_spec = decision.provider
                self._log("info", f"Route: {decision.label} → {active_provider_spec}")
                self._toast(f"🤖 {decision.label}", "cyan" if decision.tier == 2 else "violet")
                if decision.needs_research:
                    sub_spec = self.settings.subagent_provider
                    self._log("info", f"🤖 Sub-agent researching specs ({sub_spec})…")
                    try:
                        research = await run_background_subagent(task_text, sub_spec, self.settings)
                        if research.strip():
                            research_block = f"[SUB-AGENT RESEARCH]\n{research.strip()}"
                            self._log("info", f"🤖 Research ready ({len(research)} chars)")
                    except Exception as exc:
                        self._log("warn", f"Sub-agent research skipped: {exc}")

            provider = resolve_provider(active_provider_spec, self.settings)
            self._log("info", f"Provider: {provider.name} | Mode: {self.settings.mode} | Safety: {self.settings.safety_mode}")

            history_lines: list[str] = []
            feedback_lines: list[str] = []
            max_turns = 1 if self.settings.mode in ("dry-run", "guide") else max(1, int(self.settings.max_turns))
            done_seen = False
            memory_block = self.memory.format_prompt_block() if self.settings.persistent_memory else ""
            if memory_block:
                self._log("info", f"Loaded persistent memory ({len(self.memory.list_entries())} entries)")

            live = self.settings.mode == "drive"
            gate = SafetyGate(
                confirm=self._confirm_callback,
                live=live,
                confirmations=(self.settings.safety_mode == "safety"),
                platform="windows",
            )
            backend = self._backend_factory() if live else _NullBackend()
            executor = Executor(backend, SessionClock(), killswitch=self._killswitch, live=live)

            for turn in range(1, max_turns + 1):
                if self._killswitch.stopped:
                    self._log("warn", f"Stopped: {self._killswitch.reason}")
                    break

                frame = self._safe_capture(turn)
                mapping = Mapping.for_frame(frame)
                force_vision = self.settings.vision_mode == "always"
                uia_block = ""
                if not force_vision and sys.platform == "win32":
                    try:
                        snap = extract_foreground_uia(
                            mapping=mapping,
                            exclude_hwnds=self.exclude_hwnds,
                            budget_ms=180.0,
                        )
                        if snap.hwnd:
                            self._last_target_hwnd = snap.hwnd
                        uia_block = snap.format_prompt_block()
                        if snap.process_name:
                            last_app = snap.process_name
                        if snap.elements:
                            self._log(
                                "info",
                                f"UIA: {len(snap.elements)} controls from {snap.process_name} ({snap.elapsed_ms:.0f} ms)",
                            )
                    except Exception:
                        uia_block = ""

                sys_text = system_prompt(
                    getattr(provider, "coordinate_space", "pixels"),
                    draw=(self.settings.mode == "guide"),
                    guide=(self.settings.mode == "guide"),
                    platform="windows",
                )
                ctx_text = build_context(
                    task=task_text,
                    frame=frame,
                    turn=turn,
                    max_turns=max_turns,
                    held="",
                    confirmed=history_lines[-12:],
                    feedback=feedback_lines[-6:],
                    dry_run=(self.settings.mode == "dry-run"),
                    space=getattr(provider, "coordinate_space", "pixels"),
                    guide=(self.settings.mode == "guide"),
                )
                if uia_block:
                    ctx_text = uia_block + "\n\n" + ctx_text
                if turn == 1 and research_block:
                    ctx_text = research_block + "\n\n" + ctx_text
                if turn == 1 and memory_block:
                    ctx_text = memory_block + "\n\n" + ctx_text
                messages = [
                    Message("system", sys_text),
                    Message("user", ctx_text),
                ]

                vendor = getattr(provider, "vendor", getattr(provider, "name", "").split(":", 1)[0])
                self.cb.on_state("thinking", f"Turn {turn}/{max_turns} ({vendor})")
                parser = LineParser(
                    width=frame.width,
                    height=frame.height,
                    space=getattr(provider, "coordinate_space", "pixels"),
                )
                turn_cmds: list[Command] = []
                rejected_reasons: list[str] = []
                line_buf = [""]
                step_ok = True
                hit_done = False
                t0 = time.perf_counter()

                async def _handle_streamed_line(raw_norm: str) -> None:
                    nonlocal step_ok, hit_done, last_summary
                    if not step_ok or self._killswitch.stopped:
                        return
                    custom = _try_parse_custom_focus(raw_norm)
                    items: list[Command | Rejected] = [custom] if custom is not None else list(parser.feed(raw_norm))
                    for parsed in items:
                        if isinstance(parsed, Rejected):
                            msg = f"Skipped invalid line: {parsed.raw} ({parsed.reason})"
                            rejected_reasons.append(msg)
                            self._log("warn", msg)
                            continue
                        turn_cmds.append(parsed)
                        if parsed.verb in ("done", "say") and parsed.args.get("text"):
                            last_summary = str(parsed.args.get("text"))
                        ok_one, done_one = await self._execute_single_command(
                            parsed,
                            gate=gate,
                            executor=executor,
                            mapping=mapping,
                            frame=frame,
                            mode=self.settings.mode,
                            context=task_text,
                            live=live,
                        )
                        if ok_one:
                            recorded.append(parsed.raw)
                            history_lines.append(parsed.raw)
                        else:
                            step_ok = False
                            return
                        if done_one:
                            hit_done = True
                            return

                stream_kwargs: dict[str, Any] = {"images": [frame], "max_tokens": 600}
                if is_warm_cli_provider(active_provider_spec):
                    stream_kwargs["force_vision"] = force_vision
                stream_gen = provider.stream(messages, **stream_kwargs)
                try:
                    async for chunk in stream_gen:
                        if self._killswitch.stopped or not step_ok or hit_done:
                            break
                        for norm_line in _normalize_chunk(line_buf, chunk):
                            await _handle_streamed_line(norm_line)
                            if self._killswitch.stopped or not step_ok or hit_done:
                                break
                finally:
                    await stream_gen.aclose()

                if not self._killswitch.stopped and step_ok and not hit_done:
                    for norm_line in _normalize_chunk(line_buf, "", flush=True):
                        await _handle_streamed_line(norm_line)
                    for parsed in parser.flush():
                        if isinstance(parsed, Rejected):
                            msg = f"Skipped invalid line: {parsed.raw} ({parsed.reason})"
                            rejected_reasons.append(msg)
                            self._log("warn", msg)
                            continue
                        turn_cmds.append(parsed)
                        if parsed.verb in ("done", "say") and parsed.args.get("text"):
                            last_summary = str(parsed.args.get("text"))
                        ok_one, done_one = await self._execute_single_command(
                            parsed,
                            gate=gate,
                            executor=executor,
                            mapping=mapping,
                            frame=frame,
                            mode=self.settings.mode,
                            context=task_text,
                            live=live,
                        )
                        if ok_one:
                            recorded.append(parsed.raw)
                            history_lines.append(parsed.raw)
                        else:
                            step_ok = False
                            break
                        if done_one:
                            hit_done = True
                            break

                dt = time.perf_counter() - t0
                used_vision = bool(getattr(provider, "used_vision", not is_warm_cli_provider(active_provider_spec)))
                path_badge = "👁 Vision" if used_vision else "⚡ UIA fast path"
                self._update_context_badge()

                if not turn_cmds:
                    self._log("warn", f"Turn {turn}: model emitted no valid commands ({path_badge}, {dt:.1f}s).")
                    if rejected_reasons and turn < max_turns and not self._killswitch.stopped:
                        feedback_lines.extend(rejected_reasons)
                        feedback_lines.append(
                            "Use exact Freefall grammar: scroll X Y DX DY (numeric pixels, DY > 0 scrolls down), "
                            'click X Y, move X Y, type "text", press KEY, open "app", focus "app".'
                        )
                        continue
                    break

                feedback_lines.clear()
                self._log("info", f"Turn {turn} streamed {len(turn_cmds)} step(s) in {dt:.1f}s ({path_badge})")
                if hit_done:
                    done_seen = True
                    ok = True
                    break
                if not step_ok or self._killswitch.stopped:
                    break
                if self.settings.mode in ("dry-run", "guide"):
                    ok = True
                    break

            if not ok and not self._killswitch.stopped and recorded and done_seen:
                ok = True
            elif not ok and not self._killswitch.stopped and recorded and self.settings.mode in ("dry-run", "guide"):
                ok = True
        except asyncio.CancelledError:
            self._log("warn", "Task cancelled.")
            ok = False
        except Exception as exc:
            self._log("error", f"Error: {exc}")
            self.cb.on_state("error", str(exc)[:60])
            ok = False
        finally:
            if monitor is not None:
                try:
                    monitor.stop()
                except Exception:
                    pass
            if recorded:
                self.last_run_commands = recorded
                if self.settings.persistent_memory and not self._killswitch.stopped:
                    summary = last_summary or "; ".join(recorded[-3:])
                    try:
                        self.memory.record_task(task_text, summary, app=last_app)
                    except Exception:
                        pass
            self._running = False
            if self._killswitch.stopped:
                self.cb.on_state("paused", self._killswitch.reason or "Stopped")
                self._toast(f"Stopped: {self._killswitch.reason}", "amber")
            elif ok:
                self.cb.on_state("idle", "Done")
            self.cb.on_run_finished(ok, recorded)

    async def _run_command_lines(
        self,
        lines: list[str],
        *,
        frame: Frame,
        mode: str,
        context: str,
    ) -> tuple[bool, list[str]]:
        parser = LineParser(width=frame.width, height=frame.height, space="pixels")
        cmds: list[Command] = []
        for line in lines:
            custom = _try_parse_custom_focus(line)
            if custom is not None:
                cmds.append(custom)
                continue
            for item in parser.feed(_normalize_command_line(line.strip()) + "\n"):
                if isinstance(item, Rejected):
                    self._log("warn", f"Invalid command: {item.raw} ({item.reason})")
                else:
                    cmds.append(item)
        for item in parser.flush():
            if isinstance(item, Command):
                cmds.append(item)
        if not cmds:
            return False, []
        live = mode == "drive"
        gate = SafetyGate(
            confirm=self._confirm_callback,
            live=live,
            confirmations=(self.settings.safety_mode == "safety"),
            platform="windows",
        )
        backend = self._backend_factory() if live else _NullBackend()
        executor = Executor(backend, SessionClock(), killswitch=self._killswitch, live=live)
        mapping = Mapping.for_frame(frame)
        recorded: list[str] = []
        for cmd in cmds:
            ok_one, _done = await self._execute_single_command(
                cmd, gate=gate, executor=executor, mapping=mapping, frame=frame, mode=mode, context=context, live=live
            )
            if not ok_one:
                return False, recorded
            recorded.append(cmd.raw)
        return True, recorded

    async def _execute_single_command(
        self,
        cmd: Command,
        *,
        gate: SafetyGate,
        executor: Executor,
        mapping: Mapping,
        frame: Frame,
        mode: str,
        context: str,
        live: bool,
    ) -> tuple[bool, bool]:
        """Validate and execute one command. Returns (ok, hit_done)."""
        if self._killswitch.stopped:
            self._log("warn", f"Stopped before '{cmd.raw}': {self._killswitch.reason}")
            return False, False

        if cmd.verb == "focus":
            target = str(cmd.args.get("target") or "")
            if live:
                res = _focus_window_windows(target, self.exclude_hwnds)
                if res:
                    self._log("act", f"[drive] focused {res}")
                else:
                    self._log("warn", f"focus: no open window matching '{target}'")
            else:
                self._log("act", f"[{mode}] would focus {target!r}")
            return True, False

        verdict = await gate.check(cmd, frame, context)
        if verdict.action == "deny":
            self._log("error", f"DENIED: {describe_command(cmd)} ({verdict.reason})")
            return False, False
        if verdict.action == "confirm" and live:
            self._log("warn", f"Confirmation denied for: {describe_command(cmd)}")
            return False, False

        shape = _command_to_overlay(cmd, mapping, mode)
        if shape is not None:
            self.cb.on_overlay(shape)

        if cmd.verb == "say":
            self._say(str(cmd.args.get("text") or ""))
            return True, False
        if cmd.verb == "done":
            summary = str(cmd.args.get("text") or cmd.args.get("summary") or "Done")
            self._say(summary)
            return True, True
        if cmd.verb == "note":
            note_txt = str(cmd.args.get("text", "")).strip()
            self._log("info", f"note: {note_txt}")
            if self.settings.persistent_memory and note_txt:
                try:
                    self.memory.add_note(note_txt)
                except Exception:
                    pass
            return True, False
        if cmd.verb in ("box", "highlight", "circle", "arrow", "clear"):
            self._log("act", f"[{mode}] {cmd.raw}")
            return True, False
        if cmd.verb == "open":
            target = str(cmd.args.get("target") or cmd.args.get("name") or "")
            if live:
                try:
                    msg = _safe_open_windows(target, self.exclude_hwnds)
                    self._log("act", f"[drive] {msg}")
                except Exception as exc:
                    self._log("error", f"open failed: {exc}")
                    return False, False
            else:
                self._log("act", f"[{mode}] would open {target!r}")
            return True, False
        if cmd.verb == "wait":
            ms = int(cmd.args.get("ms", 0))
            if live and self.settings.adaptive_wait and ms >= 800:
                actual = await _adaptive_wait(ms, frame.display, self._killswitch)
                self._log("act", f"[drive] wait settled in {actual}ms (cap {ms}ms)")
            elif live:
                await _adaptive_wait(ms, None, self._killswitch)
                self._log("act", f"[drive] {describe_command(cmd)}")
            else:
                self._log("act", f"[{mode}] would run: {describe_command(cmd)}")
            return True, False

        if cmd.verb == "scroll":
            self._last_scroll = (time.monotonic(), int(cmd.args.get("dx", 0)), int(cmd.args.get("dy", 0)))

        if live:
            self.cb.on_state("acting", describe_command(cmd))
            if cmd.verb in ("type", "press"):
                self._ensure_target_focused()
            self._is_acting = True
            try:
                if cmd.verb == "type" and len(str(cmd.args.get("text") or "")) > FAST_PASTE_THRESHOLD:
                    label, err = await _paste_text_windows(str(cmd.args.get("text") or ""), executor, frame)
                    if err:
                        extra = f" ({self._killswitch.reason})" if err == "stopped by kill switch" and self._killswitch.reason else ""
                        self._log("error", f"Failed '{cmd.raw[:80]}…': {err}{extra}")
                        return False, False
                    self._log("act", f"[drive] {label}")
                else:
                    res = await executor.execute(cmd, frame)
                    if res.error:
                        extra = f" ({self._killswitch.reason})" if res.error == "stopped by kill switch" and self._killswitch.reason else ""
                        self._log("error", f"Failed '{cmd.raw}': {res.error}{extra}")
                        return False, False
                    self._log("act", f"[drive] {describe_command(cmd)}")
            finally:
                self._is_acting = False
        else:
            self._log("act", f"[{mode}] would run: {describe_command(cmd)}")
        return True, False

    async def _run_background_mode(self, task_text: str) -> bool:
        app_name = self.settings.background_app.strip()
        if not app_name:
            self._log("error", "Background mode needs a target app executable name (e.g. notepad).")
            self.cb.on_state("error", "Set target app")
            return False
        if not FREEFALL_WINDOWS_EXE.is_file():
            self._log("error", f"Missing {FREEFALL_WINDOWS_EXE}")
            return False

        ff_env = os.environ.copy()
        ff_env["FREEFALL_PROVIDER"] = self.settings.provider
        ff_env["FREEFALL_DECIDER"] = "local"
        ff_env["FREEFALL_REASONING_EFFORT"] = "none"
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        brain_proc = await asyncio.create_subprocess_exec(
            str(FREEFALL_EXE),
            "serve",
            "--port",
            "8765",
            env=ff_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            creationflags=creationflags,
        )
        try:
            await asyncio.sleep(1.8)
            self._log("info", f"Running background mode on '{app_name}' via freefall-windows.exe...")
            client_proc = await asyncio.create_subprocess_exec(
                str(FREEFALL_WINDOWS_EXE),
                "--mode",
                "background",
                "--private",
                app_name,
                "--yes",
                "--text",
                task_text,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                creationflags=creationflags,
            )
            assert client_proc.stdout is not None
            while True:
                line = await client_proc.stdout.readline()
                if not line:
                    break
                txt = line.decode("utf-8", "replace").strip()
                if txt:
                    self._log("act", txt)
            rc = await client_proc.wait()
            return rc == 0
        finally:
            if brain_proc.returncode is None:
                brain_proc.kill()
                await brain_proc.wait()
