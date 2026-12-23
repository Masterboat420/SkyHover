"""One short look at a picture by a model, apart from the conversation of the job in hand."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from freefall.commands import NORM1000, PIXELS
from freefall.providers.base import Message
from freefall.types import Frame

from . import usage
from .config import SkyHoverSettings
from .providers import resolve_provider
from .providers.antigravity import _RESTRICTED_SETTINGS, find_agy, strip_code_fences
from .providers.claude_code import LEAN, find_claude

TIMEOUT_S = 60.0


def on_grid(spec: str, settings: SkyHoverSettings) -> bool:
    """Whether this model gives places from 0 to 1000 instead of in pixels."""
    try:
        return getattr(resolve_provider(spec, settings), "coordinate_space", PIXELS) == NORM1000
    except Exception:  # no key yet, for example: the look itself says what is wrong
        return False


async def glance(spec: str, settings: SkyHoverSettings, system: str, text: str, frame: Frame) -> str:
    """The model's answer. Works with every kind of model SkyHover knows."""
    vendor, _, model = spec.partition(":")
    vendor = vendor.strip().lower()
    if vendor in ("claude-code", "claude-cli"):
        return await _claude(spec, model.strip() or "sonnet", system, text, frame)
    if vendor in ("antigravity", "agy"):
        return await _agy(spec, model.strip(), system, text, frame)
    provider = resolve_provider(spec, settings)
    parts: list[str] = []
    stream = provider.stream([Message("system", system), Message("user", text)], images=[frame], max_tokens=300)
    async with asyncio.timeout(TIMEOUT_S):
        async for part in stream:
            parts.append(part)
    usage.record_timing(provider)
    return "".join(parts)


async def _run(cmd: list[str], folder: Path, given: bytes = b"") -> str:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, cwd=str(folder), creationflags=flags
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(given), TIMEOUT_S)
        return out.decode("utf-8", "replace")
    finally:
        if proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.kill()
                await proc.wait()


def _objects(out: str) -> list[dict]:
    found = []
    for line in out.splitlines():
        with contextlib.suppress(ValueError):
            if isinstance(value := json.loads(line), dict):
                found.append(value)
    return found


async def _claude(spec: str, model: str, system: str, text: str, frame: Frame) -> str:
    claude = find_claude()
    if not claude:
        raise RuntimeError("Claude Code CLI (claude) not found.")
    picture = {"type": "image", "source": {"type": "base64", "media_type": frame.mime, "data": frame.b64()}}
    asked = {"type": "user", "message": {"role": "user", "content": [picture, {"type": "text", "text": text}]}}
    folder = Path(tempfile.mkdtemp(prefix="skyhover_look_"))
    try:
        out = await _run(
            [claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", model, "--tools", "",
             "--no-session-persistence", *LEAN, "--settings", '{"disableAllHooks": true}', "--system-prompt", system],
            folder, (json.dumps(asked) + "\n").encode(),
        )  # fmt: skip
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for event in reversed(_objects(out)):
        if event.get("type") == "result":
            used = event.get("usage") or {}
            usage.record(
                spec, written=used.get("output_tokens"), price=event.get("total_cost_usd"),
                sent=sum(int(used.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
            )  # fmt: skip
            if event.get("is_error"):
                raise RuntimeError(str(event.get("result") or "Claude Code returned an error")[:200])
            return str(event.get("result") or "")
    raise RuntimeError("Claude Code gave no answer")


async def _agy(spec: str, model: str, system: str, text: str, frame: Frame) -> str:
    agy = find_agy()
    if not agy:
        raise RuntimeError("Antigravity CLI (agy) not found.")
    folder = Path(tempfile.mkdtemp(prefix="skyhover_look_"))
    try:
        (folder / "settings.json").write_text(json.dumps(_RESTRICTED_SETTINGS), encoding="utf-8")
        (folder / "screen.jpg").write_bytes(frame.jpeg)
        prompt = f"{system}\n\nCall view_file ONCE on `{folder / 'screen.jpg'}` ({frame.width}x{frame.height} px, origin top left). Use no other tool.\n\n{text}"
        out = await _run(
            [agy, "-p", prompt, *(["--model", model] if model else []), "--add-dir", str(folder), "--output-format", "json", "--disable-slash-commands",
             "--settings", str(folder / "settings.json"), "--print-timeout", f"{int(TIMEOUT_S)}s"],
            folder,
        )  # fmt: skip
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for event in reversed(_objects(out)):
        used = event.get("usage") or {}
        usage.record(spec, sent=used.get("input_tokens"), written=used.get("output_tokens"))
        return strip_code_fences(str(event.get("response") or ""))
    raise RuntimeError("Antigravity gave no answer")
