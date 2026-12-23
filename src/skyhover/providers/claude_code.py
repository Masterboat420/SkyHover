"""Claude Code CLI provider: plans through the user's signed-in `claude` CLI.

`claude-code:<model>` (or `claude-cli:<model>`, default `sonnet`) runs the
official Anthropic Claude Code CLI using the user's existing Claude Pro/Max
subscription. No API key is needed and no credential files are ever read or
copied.

Architecture:
- Persistent warm `_WarmClaudeSession` over bidirectional NDJSON
  (`-p --input-format stream-json --output-format stream-json --verbose
  --include-partial-messages --tools "" --no-session-persistence`).
- All tools disabled (`--tools ""`) and isolated temp cwd so Claude never
  touches files or shell commands.
- UIA fast path: when `Clickable UI elements (screenshot px):` is present and
  `force_vision=False`, sends text-only blocks (zero image tokens). Otherwise
  attaches an inline base64 image block before the text block.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import AsyncIterator, Sequence

from freefall.commands import PIXELS
from freefall.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec

from .. import usage
from ._drain import DrainMixin
from .antigravity import _FenceStripper, _has_uia_elements, strip_code_fences

DEFAULT_MODEL = "sonnet"
VENDOR = "claude-code"
MAX_SESSION_TURNS = 20
# Otherwise Claude Code adds the instructions of every connector in the user's Claude account to each
# request, many times the size of the request itself. SkyHover has its own connectors, and with no tools
# allowed those could not be used anyway.
LEAN = ("--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands")


def find_claude(env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Locate the installed Claude Code CLI executable."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    for var in ("SKYHOVER_CLAUDE_BIN", "FREEFALL_CLAUDE_BIN"):
        override = env.get(var, "").strip()
        if override and Path(override).is_file():
            return override
    found = shutil.which("claude", path=env.get("PATH"))
    if found:
        return found
    candidates = [
        home / ".local" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude",
        home / ".claude" / "local" / "claude.exe",
    ]
    appdata = env.get("APPDATA", "").strip()
    if appdata:
        candidates.append(Path(appdata) / "npm" / "claude.cmd")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _build_content_blocks(
    messages: Sequence[Message],
    frame: Frame | None,
    *,
    include_system: bool,
    force_vision: bool = False,
) -> tuple[list[dict], bool]:
    """Build Claude Messages content blocks and report whether an image was sent."""
    has_uia = _has_uia_elements(messages)
    attach_image = frame is not None and (force_vision or not has_uia)

    sections: list[str] = []
    if include_system:
        sections.append(
            "You are a fast Windows desktop automation controller. "
            "Emit ONLY raw Freefall command lines (one per line, no prose, no numbering, no markdown fences). "
            "Never call tools."
        )
    if frame is not None:
        if attach_image:
            sections.append(
                f"Screenshot attached ({frame.width}x{frame.height} px, origin top-left). "
                f"Reply ONLY with raw Freefall commands within 0..{frame.width - 1} x 0..{frame.height - 1}."
            )
        else:
            sections.append(
                "FAST PATH: Use the coordinates listed below and emit Freefall commands immediately. "
                "If the target is not listed, or the task needs icons, images or layout, reply with only: look "
                "(you will then get a screenshot), or inspect X Y W H for an enlarged part of it."
            )

    for m in messages:
        role = m.role.upper()
        content = (m.content or "").strip()
        if not content:
            continue
        if not include_system and role == "SYSTEM":
            continue
        sections.append(f"[{role}]\n{content}")

    blocks: list[dict] = []
    if attach_image and frame is not None:
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": frame.mime,
                    "data": frame.b64(),
                },
            }
        )
    blocks.append({"type": "text", "text": "\n\n".join(sections)})
    return blocks, attach_image


class _WarmClaudeSession(DrainMixin):
    """Persistent `claude -p --input-format stream-json --output-format stream-json` process."""

    def __init__(self, claude_bin: str, model: str, timeout_s: float = 120.0) -> None:
        self.claude_bin = claude_bin
        self.model = model
        self.timeout_s = timeout_s
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="skyhover_claude_warm_"))
        self.proc: asyncio.subprocess.Process | None = None
        self.turns = 0
        self.grammar_sent = False
        self.price_so_far = 0.0  # Claude Code reports a running total for the session
        self._loop: asyncio.AbstractEventLoop | None = None
        self.lock = asyncio.Lock()

    def count(self, result: dict) -> bool:
        """Note what a finished reply used. True, as `result` is the end of a reply."""
        used = result.get("usage") or {}
        total = float(result.get("total_cost_usd") or 0.0)
        price, self.price_so_far = total - self.price_so_far, total
        usage.record(
            f"{VENDOR}:{self.model}",
            sent=sum(int(used.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
            written=used.get("output_tokens"), price=price,
        )  # fmt: skip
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
        cmd = [
            self.claude_bin,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--model",
            self.model,
            "--tools",
            "",
            "--no-session-persistence",
            *LEAN,
            # The user's own hooks can add seconds to every start, and with no tools there is nothing to guard.
            "--settings",
            '{"disableAllHooks": true}',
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
        self.price_so_far = 0.0
        self.grammar_sent = False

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


_WARM_SESSIONS: dict[tuple[str, str], _WarmClaudeSession] = {}


def _cleanup_all_sessions() -> None:
    for sess in list(_WARM_SESSIONS.values()):
        sess.cleanup_sync()
    _WARM_SESSIONS.clear()


async def reset_warm_sessions() -> None:
    """Close all persistent warm Claude Code sessions."""
    sessions = list(_WARM_SESSIONS.values())
    _WARM_SESSIONS.clear()
    for sess in sessions:
        await sess.close()
        sess.cleanup_sync()


atexit.register(_cleanup_all_sessions)


def get_warm_session(claude_bin: str, model: str, timeout_s: float = 120.0) -> _WarmClaudeSession:
    key = (claude_bin, model)
    sess = _WARM_SESSIONS.get(key)
    if sess is None:
        sess = _WarmClaudeSession(claude_bin, model, timeout_s=timeout_s)
        _WARM_SESSIONS[key] = sess
    return sess


def get_session_status(model: str = "", claude_bin: str | None = None) -> tuple[int, int]:
    """Return (turns_used, MAX_SESSION_TURNS) for the active warm Claude Code session."""
    resolved_model = (model or DEFAULT_MODEL).strip()
    resolved_bin = claude_bin or find_claude() or ""
    sess = _WARM_SESSIONS.get((resolved_bin, resolved_model))
    if sess is None or sess.proc is None or sess.proc.returncode is not None:
        return 0, MAX_SESSION_TURNS
    return sess.turns, MAX_SESSION_TURNS


class ClaudeCodeProvider:
    supports_images = True
    supports_audio_in = False
    vendor = VENDOR

    def __init__(
        self,
        model: str = "",
        *,
        claude_bin: str | None = None,
        timeout_s: float = 120.0,
        use_persistent: bool = True,
    ) -> None:
        self.model = (model or DEFAULT_MODEL).strip()
        self.name = f"{self.vendor}:{self.model}"
        self._claude_bin = claude_bin or find_claude()
        self._timeout_s = timeout_s
        self.use_persistent = use_persistent
        self.timing = StreamTiming()
        self.coordinate_space = PIXELS
        self.used_vision = False
        self.last_sign = 0.0  # when the model last sent anything, thinking included
        self.asked = False  # the prompt has reached the model
        self.unwanted = False  # set before cancelling: the user moved on, so drop this reply
        self.forgot = False  # the session was restarted, and with it the conversation
        self.keep_warm = False  # set before closing a stream early to keep its session

    async def warm_up(self) -> None:
        """Pre-start the persistent Claude Code process and prime its prompt cache."""
        claude_bin = self._claude_bin or find_claude()
        if not claude_bin or not self.use_persistent:
            return
        sess = get_warm_session(claude_bin, self.model, self._timeout_s)
        async with sess.lock:
            if sess.is_alive(asyncio.get_running_loop()) and sess.turns > 0:
                return
            await sess.ensure_started()
            assert sess.proc is not None and sess.proc.stdin is not None and sess.proc.stdout is not None
            seed = (
                "You are a fast Windows desktop automation controller. "
                "Emit ONLY raw Freefall command lines (one per line, no prose, no fences):\n"
                "move X Y | click X Y [left|right|middle] | double X Y | drag X1 Y1 X2 Y2\n"
                "scroll X Y DX DY (DY > 0 scrolls down in pixels; DY < 0 scrolls up)\n"
                'type "text" | press KEY[+KEY] | wait MS | open "app/url" | focus "app" | say "..." | done "..."\n'
                "Reply ONLY: OK"
            )
            payload = (
                json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": seed}]}})
                + "\n"
            )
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
                if ev.get("type") == "result":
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
        claude_bin = self._claude_bin or find_claude()
        if not claude_bin:
            raise ProviderError(
                "Claude Code CLI (claude) not found. Install Claude Code or set SKYHOVER_CLAUDE_BIN."
            )
        self.timing = StreamTiming()
        self.used_vision = False

        inner = self._stream_persistent(claude_bin, messages, images, force_vision=force_vision)
        try:
            async for chunk in inner:
                yield chunk
        finally:
            await inner.aclose()

    async def _stream_persistent(
        self,
        claude_bin: str,
        messages: list[Message],
        images: Sequence[Frame],
        *,
        force_vision: bool,
    ) -> AsyncIterator[str]:
        sess = get_warm_session(claude_bin, self.model, self._timeout_s)
        async with sess.lock:
            turn_completed = False
            include_system = has_system_msg = sent = False
            reply_complete = False
            try:
                await sess.ensure_started()
                assert sess.proc is not None and sess.proc.stdin is not None and sess.proc.stdout is not None

                frame = images[-1] if images else None
                include_system = not sess.grammar_sent
                has_system_msg = any(m.role.upper() == "SYSTEM" and (m.content or "").strip() for m in messages)
                blocks, used_img = _build_content_blocks(
                    messages,
                    frame,
                    include_system=include_system,
                    force_vision=force_vision,
                )
                self.used_vision = used_img

                payload = (
                    json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"
                )
                sess.proc.stdin.write(payload.encode("utf-8"))
                sent = self.asked = True
                await sess.proc.stdin.drain()

                stripper = _FenceStripper()
                emitted_any = False
                saw_partial = False
                stop_reason: str | None = None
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
                    ev_type = ev.get("type")
                    if ev_type == "stream_event":
                        inner_ev = ev.get("event") or {}
                        if inner_ev.get("type") == "message_delta":
                            stop_reason = (inner_ev.get("delta") or {}).get("stop_reason")
                            used = inner_ev.get("usage") or {}
                            self.timing.input_tokens = used.get("input_tokens", self.timing.input_tokens)
                            self.timing.output_tokens = used.get("output_tokens", self.timing.output_tokens)
                        elif inner_ev.get("type") == "message_stop" and saw_partial and stop_reason == "end_turn":
                            # The whole reply is here. The CLI now spends 1-2 s on a summary before its
                            # result event; the session reads that in the background.
                            reply_complete = True
                            break
                        if inner_ev.get("type") == "content_block_delta":
                            delta = inner_ev.get("delta") or {}
                            if delta.get("type") == "text_delta":
                                txt = delta.get("text") or ""
                                if txt:
                                    saw_partial = True
                                    clean = stripper.push(txt)
                                    if clean:
                                        emitted_any = True
                                        self.timing.mark_token()
                                        yield clean
                    elif ev_type == "assistant" and not saw_partial:
                        msg_obj = ev.get("message") or {}
                        for blk in msg_obj.get("content") or []:
                            if isinstance(blk, dict) and blk.get("type") == "text":
                                txt = str(blk.get("text") or "")
                                if txt:
                                    clean = stripper.push(txt)
                                    if clean:
                                        emitted_any = True
                                        self.timing.mark_token()
                                        yield clean
                    elif ev_type == "result":
                        turn_completed = True
                        sess.count(ev)
                        used = ev.get("usage") or {}
                        if used:
                            self.timing.input_tokens = used.get("input_tokens")
                            self.timing.output_tokens = used.get("output_tokens")
                        if ev.get("is_error"):
                            result_error = str(ev.get("result") or ev.get("error") or "Claude Code returned an error")
                        elif isinstance(ev.get("result"), str):
                            result_response = ev["result"]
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
                    raise ProviderError(f"claude-code error: {result_error[:240]}")

                if not emitted_any and result_response.strip():
                    cleaned = strip_code_fences(result_response)
                    if cleaned.strip():
                        self.timing.mark_token()
                        yield cleaned

                self.timing.mark_done()
            except asyncio.TimeoutError as exc:
                await sess.close()
                raise ProviderError(f"claude-code CLI timed out after {self._timeout_s:.0f}s") from exc
            finally:
                if not turn_completed:
                    if (self.keep_warm or self.unwanted) and not sent and sess.proc is not None:
                        pass  # stopped before asking: the session is untouched
                    elif self.unwanted:
                        # Finishing the reply and its summary takes 2 s or more; a new process is
                        # ready in about half a second, while the user is still talking.
                        usage.record_timing(self)
                        if sess.proc is not None and sess.proc.returncode is None:
                            sess.proc.kill()
                        await sess.close()
                        self.forgot = True
                        await sess.ensure_started()
                    elif (reply_complete or self.keep_warm) and sess.proc is not None and sess.proc.returncode is None:
                        if include_system and has_system_msg:
                            sess.grammar_sent = True
                        sess.start_drain(lambda ev: ev.get("type") == "result" and sess.count(ev))
                    else:
                        if sent:  # cut off, so the numbers never came
                            usage.record_timing(self)
                        await sess.close()
