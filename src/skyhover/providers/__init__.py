"""Model-agnostic provider resolver for SkyHover.

Supports:
- Subscription CLIs (zero API keys): `claude-code:*`, `antigravity:*`, `chatgpt:*`
- Direct APIs: `anthropic:*`, `openai:*`, `gemini:*`, `openrouter:*`, `deepseek:*`
- Local / offline servers: `ollama:*`, `lmstudio:*`, `vllm:*`, `openai-compatible:*`
"""

from __future__ import annotations

import shutil
from typing import Any

from freefall.providers import get_provider

from ..config import SkyHoverSettings, build_freefall_config
from . import antigravity as agy_mod
from . import claude_code as claude_mod
from .antigravity import AntigravityProvider, find_agy
from .claude_code import ClaudeCodeProvider, find_claude


def _split_spec(spec: str) -> tuple[str, str]:
    raw = (spec or "").strip()
    if ":" in raw:
        vendor, model = raw.split(":", 1)
        return vendor.strip().lower(), model.strip()
    return raw.lower(), ""


def resolve_provider(spec: str, settings: SkyHoverSettings) -> Any:
    """Resolve any supported provider spec to a streaming Provider instance."""
    vendor, model = _split_spec(spec)
    if vendor in ("antigravity", "agy"):
        return AntigravityProvider(model)
    if vendor in ("claude-code", "claude-cli"):
        return ClaudeCodeProvider(model)
    ff_cfg = build_freefall_config(settings)
    ff_cfg.provider = spec
    return get_provider(spec, ff_cfg)


def detect_installed_clis() -> dict[str, str | None]:
    """Return resolved executable paths (or None) for supported subscription CLIs."""
    return {
        "claude-code": find_claude(),
        "antigravity": find_agy(),
        "codex": shutil.which("codex"),
    }


def is_warm_cli_provider(spec: str) -> bool:
    vendor, _ = _split_spec(spec)
    return vendor in ("antigravity", "agy", "claude-code", "claude-cli")


def get_warm_session_status(spec: str) -> tuple[int, int]:
    """Return (turns_used, max_turns) for persistent CLI sessions, or (0, 0)."""
    vendor, model = _split_spec(spec)
    if vendor in ("antigravity", "agy"):
        return agy_mod.get_session_status(model)
    if vendor in ("claude-code", "claude-cli"):
        return claude_mod.get_session_status(model)
    return 0, 0


async def reset_all_warm_sessions() -> None:
    """Close all persistent warm CLI sessions across supported vendors."""
    await agy_mod.reset_warm_sessions()
    await claude_mod.reset_warm_sessions()
