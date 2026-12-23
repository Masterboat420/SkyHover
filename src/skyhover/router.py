"""Deterministic Main / Sub-Agent task router and parallel non-GUI background sub-agent runner."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from freefall.providers.base import Message

from . import usage
from .config import SkyHoverSettings
from .providers import is_warm_cli_provider, resolve_provider
from .providers.antigravity import find_agy
from .providers.claude_code import LEAN, find_claude

_BG_PREFIX_RE = re.compile(
    r"^\s*(?:/bg|in\s+the\s+background[,]?|background\s+(?:agent|sub[- ]?agent)[,:]?|sub[- ]?agent[:,]?)\s+(.+?)\s*$",
    re.I,
)

_RESEARCH_RE = re.compile(
    r"\b(look\s+up|search\s+online|search\s+the\s+web|find\s+specs?|datasheet|tolerance|dimensions?\s+for|what\s+is\s+the|research)\b",
    re.I,
)

_GUI_ACTION_RE = re.compile(
    r"\b(and\s+|in\s+fusion|in\s+paint|in\s+chrome|add\s+|create\s+|put\s+|type\s+|draw\s+|build\s+|make\s+)\b",
    re.I,
)

_HEAVY_RE = re.compile(
    r"\b(fusion|blender|cad|script|python|code|mechanism|3d\s*print|animate|design|draw|guide|diagram|"
    r"assemble|build|inspect|analyze|analyse|compare|debug|refactor|export|calculate|plan|rubik|"
    r"and\s+then|after\s+that|multi[- ]step)\b",
    re.I,
)

_BG_SETTINGS = {
    "permissions": {
        "allow": ["search_web", "read_url_content", "read_file", "view_file"],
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
            "call_mcp_tool",
        ],
    }
}


@dataclass(frozen=True)
class RouteDecision:
    tier: int  # 2 = fast GUI, 3 = heavy planner, 4 = background non-GUI sub-agent
    label: str
    provider: str
    needs_research: bool = False
    background_only: bool = False
    cleaned_task: str = ""


def classify_task(task: str, settings: SkyHoverSettings) -> RouteDecision:
    """Classify a task in <0.5 ms with zero LLM calls."""
    clean = " ".join(task.strip().split())
    m_bg = _BG_PREFIX_RE.match(clean)
    if m_bg:
        inner = m_bg.group(1).strip()
        return RouteDecision(
            tier=4,
            label="Background Sub-Agent",
            provider=settings.subagent_provider,
            background_only=True,
            cleaned_task=inner,
        )

    wants_research = bool(_RESEARCH_RE.search(clean))
    has_gui_action = bool(_GUI_ACTION_RE.search(clean))
    needs_research = wants_research and has_gui_action

    words = clean.split()
    is_heavy = bool(_HEAVY_RE.search(clean)) or len(words) >= 16 or needs_research
    if is_heavy:
        return RouteDecision(
            tier=3,
            label="Main",
            provider=settings.provider,
            needs_research=needs_research,
            cleaned_task=clean,
        )

    return RouteDecision(
        tier=2,
        label="Sub-Agent",
        provider=settings.subagent_provider,
        cleaned_task=clean,
    )


async def run_background_subagent(
    prompt: str,
    provider_spec: str,
    settings: SkyHoverSettings | None = None,
    *,
    timeout_s: float = 90.0,
) -> str:
    """Run a read-only non-GUI research/Q&A sub-agent without touching mouse or keyboard."""
    vendor, model = (provider_spec.split(":", 1) + [""])[:2]
    vendor = vendor.strip().lower()
    model = model.strip()

    if vendor in ("antigravity", "agy"):
        agy_bin = find_agy()
        if not agy_bin:
            raise RuntimeError("Antigravity CLI (agy) not found for background sub-agent.")
        tmp_dir = Path(tempfile.mkdtemp(prefix="skyhover_bg_"))
        proc: asyncio.subprocess.Process | None = None
        try:
            settings_path = tmp_dir / "settings.json"
            settings_path.write_text(json.dumps(_BG_SETTINGS), encoding="utf-8")
            full_prompt = (
                "You are a fast read-only background research sub-agent. "
                "Do NOT modify files or run shell commands. Use search_web if needed. "
                "Reply concisely with key facts, numbers, or short code snippets only (max 150 words).\n\n"
                f"Request: {prompt}"
            )
            cmd = [
                agy_bin,
                "-p",
                full_prompt,
                "--model",
                model or "gemini-4-hydrogen-low",
                "--output-format",
                "json",
                "--disable-slash-commands",
                "--settings",
                str(settings_path),
                "--print-timeout",
                f"{int(timeout_s)}s",
            ]
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(tmp_dir),
                creationflags=creationflags,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s + 10)
            raw = stdout.decode("utf-8", "replace").strip()
            if proc.returncode not in (0, None):
                err = stderr.decode("utf-8", "replace").strip()
                raise RuntimeError(f"Sub-agent exited {proc.returncode}: {err[:200] or raw[:200]}")
            for line in reversed(raw.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    data = json.loads(line)
                    used = data.get("usage") or {}
                    usage.record(provider_spec, sent=used.get("input_tokens"), written=used.get("output_tokens"))
                    resp = str(data.get("response") or "").strip()
                    if resp:
                        return resp[:1800]
            return raw[:1800]
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            shutil.rmtree(tmp_dir, ignore_errors=True)

    if vendor in ("claude-code", "claude-cli"):
        claude_bin = find_claude()
        if not claude_bin:
            raise RuntimeError("Claude Code CLI (claude) not found for background sub-agent.")
        full_prompt = (
            "You are a fast read-only background research sub-agent. "
            "Do NOT modify files or run shell commands. Use WebSearch/WebFetch if needed. "
            "Reply concisely with key facts, numbers, or short code snippets only (max 150 words).\n\n"
            f"Request: {prompt}"
        )
        cmd = [
            claude_bin,
            "-p",
            full_prompt,
            "--model",
            model or "sonnet",
            "--output-format",
            "json",
            # Only web tools exist for a helper, so the user's own hooks have nothing to guard and
            # would add seconds to every start.
            "--tools",
            "WebSearch,WebFetch",
            "--allowedTools",
            "WebSearch,WebFetch",
            "--settings",
            '{"disableAllHooks": true}',
            "--no-session-persistence",
            *LEAN,
        ]
        tmp_dir = Path(tempfile.mkdtemp(prefix="skyhover_claude_bg_"))
        proc = None
        try:
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(tmp_dir),
                creationflags=creationflags,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s + 10)
            raw = stdout.decode("utf-8", "replace").strip()
            if proc.returncode not in (0, None):
                err = stderr.decode("utf-8", "replace").strip()
                raise RuntimeError(f"Claude sub-agent exited {proc.returncode}: {err[:200] or raw[:200]}")
            for line in reversed(raw.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    data = json.loads(line)
                    used = data.get("usage") or {}
                    usage.record(
                        provider_spec, written=used.get("output_tokens"), price=data.get("total_cost_usd"),
                        sent=sum(int(used.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                    )  # fmt: skip
                    resp = str(data.get("result") or "").strip()
                    if resp:
                        return resp[:1800]
            return raw[:1800]
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Fallback for Direct APIs, Local Qwen / Ollama, or other Freefall providers
    active_settings = settings if settings is not None else SkyHoverSettings()
    provider = resolve_provider(provider_spec, active_settings)
    chunks: list[str] = []
    async for ch in provider.stream(
        [
            Message("system", "Reply concisely with key facts, numbers, or short snippets only (max 150 words)."),
            Message("user", prompt),
        ],
        max_tokens=400,
    ):
        chunks.append(ch)
    if not is_warm_cli_provider(provider_spec):
        usage.record_timing(provider)
    return "".join(chunks).strip()[:1800]
