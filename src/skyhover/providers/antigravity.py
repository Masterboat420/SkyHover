"""Antigravity CLI provider: plans through the user's signed-in `agy` CLI.

`antigravity:<model>` (or `agy:<model>`, default `gemini-helium-low`)
runs the official Google Antigravity CLI (`agy.exe` / `agy`) using the user's
existing Google OAuth session. No API key is needed and no credential files are
ever read or copied.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import AsyncIterator, Sequence

from freefall.commands import NORM1000, PIXELS
from freefall.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec

from .. import usage
from ..screen_cache import TEXT_MARKER
from ._drain import DrainMixin

DEFAULT_MODEL = "gemini-helium-low"
VENDOR = "antigravity"
MAX_SESSION_TURNS = 20

_RESTRICTED_SETTINGS = {
    "permissions": {
        "allow": ["read_file", "view_file"],
        "deny": [
            "run_command",
            "write_to_file",
            "write_file",
            "replace_file_content",
            "multi_replace_file_content",
            "edit_file",
            "browser_subagent",
            "open_browser_url",
            "invoke_subagent",
            "define_subagent",
            "run_workflow",
            "schedule",
            "send_command_input",
            "call_mcp_tool",
        ],
    }
}

_FENCE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*$")


def find_agy(env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Locate the installed Antigravity CLI executable."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    for var in ("SKYHOVER_AGY_BIN", "FREEFALL_AGY_BIN"):
        override = env.get(var, "").strip()
        if override and Path(override).is_file():
            return override
    found = shutil.which("agy", path=env.get("PATH"))
    if found:
        return found
    local = env.get("LOCALAPPDATA", "").strip()
    for candidate in (
        # Google's installer changes PATH, which a program that is already running does not see
        (Path(local) if local else home / "AppData" / "Local") / "agy" / "bin" / "agy.exe",
        home / ".gemini" / "bin" / "agy.exe",
        home / ".gemini" / "bin" / "agy",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def strip_code_fences(text: str) -> str:
    """Remove standalone markdown code-fence lines without altering content."""
    lines = text.splitlines(keepends=True)
    kept = [line for line in lines if not _FENCE_RE.match(line.rstrip("\r\n"))]
    return "".join(kept)


def _has_uia_elements(messages: Sequence[Message]) -> bool:
    for m in messages:
        content = m.content or ""
        if "Clickable UI elements (" in content or TEXT_MARKER.split("(")[0] + "(" in content:  # in pixels or on a grid
            return True
    return False


def points_on_grid(model: str) -> bool:
    """Whether a model gives positions from 0 to 1000 whatever the size of the picture. Measured:
    Hydrogen does, even when asked for pixels; Helium, Carbon, Neon and the Orchestrators use pixels."""
    return "hydrogen" in model.lower()


def _format_prompt(
    messages: Sequence[Message],
    image_path: Path | None,
    frame: Frame | None,
    *,
    include_system: bool,
    force_vision: bool = False,
    grid: bool = False,
) -> str:
    sections: list[str] = []
    where = "Positions go from 0 to 1000 across the picture: 0 0 is its top left corner, 1000 1000 its bottom right."
    has_uia = _has_uia_elements(messages)

    if include_system:
        sections.append(
            "You are a fast Windows desktop automation controller. "
            "Emit ONLY raw Freefall command lines (one per line, no prose, no numbering, no markdown fences). "
            "Never call shell, file-writing, edit, browser, MCP, or subagent tools."
        )

    if image_path is not None and frame is not None:
        if has_uia and not force_vision:
            sections.append(
                f"FAST PATH RULE: If the requested target is already in the lists of UI elements or visible text below, "
                "emit Freefall commands IMMEDIATELY WITHOUT calling view_file (one fast turn). "
                f"ONLY call view_file (MediaResolution='medium') on `{image_path}` "
                f"({frame.width}x{frame.height} px) if the target is NOT in the list or you need visual layout inspection."
                + (f" {where}" if grid else "")
            )
        else:
            sections.append(
                f"Call view_file ONCE (MediaResolution='medium') on `{image_path}` "
                + ("(origin top-left). " if grid else f"({frame.width}x{frame.height} px, origin top-left). ")
                + (f"Reply ONLY with raw Freefall commands. {where}" if grid else f"Reply ONLY with raw Freefall commands within 0..{frame.width - 1} x 0..{frame.height - 1}.")
            )
    else:
        sections.append("Do NOT call any tools. Reply directly and concisely.")

    for m in messages:
        role = m.role.upper()
        content = (m.content or "").strip()
        if not content:
            continue
        if not include_system and role == "SYSTEM":
            continue
        sections.append(f"[{role}]\n{content}")

    return "\n\n".join(sections)


class _FenceStripper:
    """Incremental line-safe markdown fence stripper for streamed text deltas."""

    def __init__(self) -> None:
        self._buf = ""

    def push(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if not _FENCE_RE.match(line.rstrip("\r")):
                out.append(line + "\n")
        return "".join(out)

    def flush(self) -> str:
        rem = self._buf
        self._buf = ""
        if rem and not _FENCE_RE.match(rem.rstrip("\r")):
            return rem
        return ""


class _WarmAgySession(DrainMixin):
    """Persistent `agy --input-format stream-json --output-format stream-json` process."""

    def __init__(self, agy_bin: str, model: str, timeout_s: float = 120.0) -> None:
        self.agy_bin = agy_bin
        self.model = model
        self.timeout_s = timeout_s
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="skyhover_agy_warm_"))
        self.settings_path = self.tmp_dir / "settings.json"
        self.settings_path.write_text(json.dumps(_RESTRICTED_SETTINGS), encoding="utf-8")
        self.proc: asyncio.subprocess.Process | None = None
        self.turns = 0
        self.grammar_sent = False
        self.seq = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self.lock = asyncio.Lock()

    def count(self, event: dict) -> bool:
        """Note what a finished reply used. True, as `event` is the end of a reply."""
        used = (event.get("result") or {}).get("usage") or {}
        usage.record(f"{VENDOR}:{self.model}", sent=used.get("input_tokens"), written=used.get("output_tokens"))
        return True

    def is_alive(self, loop: asyncio.AbstractEventLoop) -> bool:
        return (
            self.proc is not None
            and self.proc.returncode is None
            and self._loop is loop
            and self.turns < MAX_SESSION_TURNS
        )

    async def ensure_started(self) -> None:
        await self.settle()
        loop = asyncio.get_running_loop()
        if self.is_alive(loop):
            return
        await self.close()
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        if not self.settings_path.is_file():
            self.settings_path.write_text(json.dumps(_RESTRICTED_SETTINGS), encoding="utf-8")

        cmd = [
            self.agy_bin,
            "--model",
            self.model,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--add-dir",
            str(self.tmp_dir),
            "--disable-slash-commands",
            "--settings",
            str(self.settings_path),
            "--print-timeout",
            f"{int(self.timeout_s)}s",
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.tmp_dir),
            creationflags=creationflags,
        )
        self._loop = loop
        self.turns = 0
        self.grammar_sent = False

    def next_image_path(self) -> Path:
        self.seq += 1
        old = self.tmp_dir / f"screen_{self.seq - 2}.jpg"
        if old.is_file():
            try:
                old.unlink()
            except OSError:
                pass
        return self.tmp_dir / f"screen_{self.seq}.jpg"

    async def close(self) -> None:
        await self.cancel_drain()
        proc = self.proc
        self.proc = None
        self.turns = 0
        self.grammar_sent = False
        self._loop = None
        if proc is not None and proc.returncode is None:
            try:
                if proc.stdin is not None and not proc.stdin.is_closing():
                    proc.stdin.close()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass

    def cleanup_sync(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(self.tmp_dir, ignore_errors=True)


_WARM_SESSIONS: dict[tuple[str, str], _WarmAgySession] = {}


def _cleanup_all_sessions() -> None:
    for sess in list(_WARM_SESSIONS.values()):
        sess.cleanup_sync()
    _WARM_SESSIONS.clear()


async def reset_warm_sessions() -> None:
    """Close all persistent warm agy sessions to return cleanly to turn-based memory."""
    sessions = list(_WARM_SESSIONS.values())
    _WARM_SESSIONS.clear()
    for sess in sessions:
        await sess.close()
        sess.cleanup_sync()


atexit.register(_cleanup_all_sessions)


def get_warm_session(agy_bin: str, model: str, timeout_s: float = 120.0) -> _WarmAgySession:
    key = (agy_bin, model)
    sess = _WARM_SESSIONS.get(key)
    if sess is None:
        sess = _WarmAgySession(agy_bin, model, timeout_s=timeout_s)
        _WARM_SESSIONS[key] = sess
    return sess


def get_session_status(model: str = "", agy_bin: str | None = None) -> tuple[int, int]:
    """Return (turns_used, MAX_SESSION_TURNS) for the active warm agy session."""
    resolved_model = (model or DEFAULT_MODEL).strip()
    resolved_bin = agy_bin or find_agy() or ""
    sess = _WARM_SESSIONS.get((resolved_bin, resolved_model))
    if sess is None or sess.proc is None or sess.proc.returncode is not None:
        return 0, MAX_SESSION_TURNS
    return sess.turns, MAX_SESSION_TURNS


class AntigravityProvider:
    supports_images = True
    supports_audio_in = False
    vendor = VENDOR

    def __init__(
        self,
        model: str = "",
        *,
        agy_bin: str | None = None,
        timeout_s: float = 120.0,
        use_persistent: bool = True,
    ) -> None:
        self.model = (model or DEFAULT_MODEL).strip()
        self.name = f"{self.vendor}:{self.model}"
        self._agy_bin = agy_bin or find_agy()
        self._timeout_s = timeout_s
        self.use_persistent = use_persistent
        self.timing = StreamTiming()
        self.coordinate_space = NORM1000 if points_on_grid(self.model) else PIXELS
        self.used_vision = False
        self.last_sign = 0.0  # when the model last sent anything, thinking included
        self.asked = False  # the prompt has reached the model
        self.unwanted = False  # set before cancelling: the user moved on, so drop this reply
        self.forgot = False  # the session was restarted, and with it the conversation
        self.keep_warm = False  # set before closing a stream early to keep its session

    async def warm_up(self) -> None:
        """Pre-start the persistent agy process and prime its prompt cache."""
        agy_bin = self._agy_bin or find_agy()
        if not agy_bin or not self.use_persistent:
            return
        sess = get_warm_session(agy_bin, self.model, self._timeout_s)
        async with sess.lock:
            if sess.is_alive(asyncio.get_running_loop()) and sess.turns > 0:
                return
            await sess.ensure_started()
            assert sess.proc is not None and sess.proc.stdin is not None and sess.proc.stdout is not None
            seed = (
                "You are a fast Windows desktop automation controller. "
                "Emit ONLY raw Freefall command lines (one per line, no prose, no fences):\n"
                "move X Y | click X Y [left|right|middle] | double X Y | drag X1 Y1 X2 Y2\n"
                "scroll X Y DX DY (DY > 0 scrolls down in pixels, e.g. scroll 512 300 0 360; DY < 0 scrolls up; NEVER write 'down'/'up' words)\n"
                'type "text" | press KEY[+KEY] | wait MS | open "app/url" | focus "app" | say "..." | done "..."\n'
                'Prefer focus "app" or open "paint" over pressing Win key sequences. '
                "When given UI elements, emit Freefall commands immediately WITHOUT calling view_file. "
                "Only call view_file if asked or the target is missing. Reply ONLY: OK"
            )
            payload = json.dumps({"event": "user", "message": {"content": seed}}) + "\n"
            sess.proc.stdin.write(payload.encode("utf-8"))
            await sess.proc.stdin.drain()
            while True:
                raw_line = await asyncio.wait_for(sess.proc.stdout.readline(), timeout=self._timeout_s)
                if not raw_line:
                    break
                try:
                    ev = json.loads(raw_line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if ev.get("event") == "result":
                    sess.count(ev)
                    sess.turns += 1
                    break

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
        force_vision: bool = False,
    ) -> AsyncIterator[str]:
        agy_bin = self._agy_bin or find_agy()
        if not agy_bin:
            raise ProviderError(
                "Antigravity CLI (agy) not found. Install it or set SKYHOVER_AGY_BIN."
            )

        self.timing = StreamTiming()
        self.used_vision = False

        if self.use_persistent:
            inner = self._stream_persistent(agy_bin, messages, images, force_vision=force_vision)
            try:
                async for chunk in inner:
                    yield chunk
            finally:
                await inner.aclose()
            return

        inner = self._stream_oneshot(agy_bin, messages, images, force_vision=force_vision)
        try:
            async for chunk in inner:
                yield chunk
        finally:
            await inner.aclose()

    async def _stream_persistent(
        self,
        agy_bin: str,
        messages: list[Message],
        images: Sequence[Frame],
        *,
        force_vision: bool,
    ) -> AsyncIterator[str]:
        sess = get_warm_session(agy_bin, self.model, self._timeout_s)
        async with sess.lock:
            image_path: Path | None = None
            frame: Frame | None = None
            turn_completed = False
            include_system = has_system_msg = sent = False
            try:
                await sess.ensure_started()
                assert sess.proc is not None and sess.proc.stdin is not None and sess.proc.stdout is not None

                if images:
                    frame = images[-1]
                    image_path = sess.next_image_path()
                    image_path.write_bytes(frame.jpeg)

                include_system = not sess.grammar_sent
                has_system_msg = any(m.role.upper() == "SYSTEM" and (m.content or "").strip() for m in messages)
                prompt = _format_prompt(
                    messages,
                    image_path,
                    frame,
                    include_system=include_system,
                    force_vision=force_vision,
                    grid=self.coordinate_space == NORM1000,
                )
                msg = json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
                sess.proc.stdin.write(msg.encode("utf-8"))
                sent = self.asked = True
                await sess.proc.stdin.drain()

                stripper = _FenceStripper()
                emitted_any = False
                result_response = ""
                result_error: str | None = None

                while True:
                    raw_line = await asyncio.wait_for(sess.proc.stdout.readline(), timeout=self._timeout_s + 10)
                    if not raw_line:
                        await sess.close()
                        break
                    self.last_sign = time.monotonic()
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    kind = ev.get("event")
                    if kind == "step_update":
                        su = ev.get("step_update") or {}
                        step_type = su.get("step_type")
                        if step_type == "tool" and su.get("tool_name") in ("read_file", "view_file"):
                            self.used_vision = True
                        elif step_type == "agent_response":
                            delta = su.get("text_delta") or ""
                            if delta:
                                clean = stripper.push(delta)
                                if clean:
                                    emitted_any = True
                                    self.timing.mark_token()
                                    yield clean
                    elif kind == "result":
                        turn_completed = True
                        sess.count(ev)
                        res = ev.get("result") or {}
                        used = res.get("usage") or {}
                        if used:
                            self.timing.input_tokens = used.get("input_tokens")
                            self.timing.output_tokens = used.get("output_tokens")
                        status = str(res.get("status") or "").upper()
                        if status and status != "SUCCESS":
                            result_error = str(res.get("error") or f"agy returned status {status}")
                        if isinstance(res.get("response"), str):
                            result_response = res["response"]
                        sess.turns += 1
                        if include_system and has_system_msg:
                            sess.grammar_sent = True
                        break

                tail = stripper.flush()
                if tail:
                    emitted_any = True
                    self.timing.mark_token()
                    yield tail

                if result_error:
                    raise ProviderError(f"antigravity error: {result_error[:240]}")

                if not emitted_any and result_response.strip():
                    cleaned = strip_code_fences(result_response)
                    if cleaned.strip():
                        self.timing.mark_token()
                        yield cleaned

                self.timing.mark_done()
            except asyncio.TimeoutError as exc:
                await sess.close()
                raise ProviderError(f"antigravity CLI timed out after {self._timeout_s:.0f}s") from exc
            finally:
                if not turn_completed:
                    if (self.keep_warm or self.unwanted) and not sent and sess.proc is not None:
                        pass  # stopped before asking: the session is untouched
                    elif (self.keep_warm or self.unwanted) and sess.proc is not None and sess.proc.returncode is None:
                        if include_system and has_system_msg:
                            sess.grammar_sent = True
                        sess.start_drain(lambda ev: ev.get("event") == "result" and sess.count(ev))
                    else:
                        if sent:  # cut off, so the numbers never came
                            usage.record_timing(self)
                        await sess.close()
                if image_path is not None:
                    try:
                        image_path.unlink(missing_ok=True)
                    except OSError:
                        pass

    async def _stream_oneshot(
        self,
        agy_bin: str,
        messages: list[Message],
        images: Sequence[Frame],
        *,
        force_vision: bool,
    ) -> AsyncIterator[str]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="skyhover_agy_"))
        proc: asyncio.subprocess.Process | None = None
        try:
            settings_path = tmp_dir / "settings.json"
            settings_path.write_text(json.dumps(_RESTRICTED_SETTINGS), encoding="utf-8")

            image_path: Path | None = None
            frame: Frame | None = None
            if images:
                frame = images[-1]
                image_path = tmp_dir / "screen.jpg"
                image_path.write_bytes(frame.jpeg)

            prompt = _format_prompt(messages, image_path, frame, include_system=True, force_vision=force_vision, grid=self.coordinate_space == NORM1000)
            cmd = [
                agy_bin,
                "-p",
                prompt,
                "--model",
                self.model,
                "--add-dir",
                str(tmp_dir),
                "--output-format",
                "stream-json",
                "--disable-slash-commands",
                "--settings",
                str(settings_path),
                "--print-timeout",
                f"{int(self._timeout_s)}s",
            ]

            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(tmp_dir),
                creationflags=creationflags,
            )

            assert proc.stdout is not None
            stripper = _FenceStripper()
            emitted_any = False
            result_response = ""
            result_error: str | None = None

            while True:
                raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=self._timeout_s + 10)
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                kind = ev.get("event")
                if kind == "step_update":
                    su = ev.get("step_update") or {}
                    step_type = su.get("step_type")
                    if step_type == "tool" and su.get("tool_name") in ("read_file", "view_file"):
                        self.used_vision = True
                    elif step_type == "agent_response":
                        delta = su.get("text_delta") or ""
                        if delta:
                            clean = stripper.push(delta)
                            if clean:
                                emitted_any = True
                                self.timing.mark_token()
                                yield clean
                elif kind == "result":
                    res = ev.get("result") or {}
                    used = res.get("usage") or {}
                    if used:
                        self.timing.input_tokens = used.get("input_tokens")
                        self.timing.output_tokens = used.get("output_tokens")
                    usage.record_timing(self)
                    status = str(res.get("status") or "").upper()
                    if status and status != "SUCCESS":
                        result_error = str(res.get("error") or f"agy returned status {status}")
                    if isinstance(res.get("response"), str):
                        result_response = res["response"]

            tail = stripper.flush()
            if tail:
                emitted_any = True
                self.timing.mark_token()
                yield tail

            await proc.wait()

            if result_error:
                raise ProviderError(f"antigravity error: {result_error[:240]}")

            if proc.returncode not in (0, None):
                stderr_txt = ""
                if proc.stderr is not None:
                    stderr_txt = (await proc.stderr.read()).decode("utf-8", "replace").strip()
                raise ProviderError(
                    f"antigravity CLI exited {proc.returncode}: {stderr_txt[:240] or 'unknown error'}"
                )

            if not emitted_any and result_response.strip():
                cleaned = strip_code_fences(result_response)
                if cleaned.strip():
                    self.timing.mark_token()
                    yield cleaned

            self.timing.mark_done()
        except asyncio.TimeoutError as exc:
            if proc is not None and proc.returncode is None:
                proc.kill()
            raise ProviderError(f"antigravity CLI timed out after {self._timeout_s:.0f}s") from exc
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            shutil.rmtree(tmp_dir, ignore_errors=True)
