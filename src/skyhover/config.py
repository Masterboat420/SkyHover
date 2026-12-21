"""Persistent settings for SkyHover and Freefall Config builder."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from freefall.config import Config as FreefallConfig


def resource_path(*parts: str) -> Path:
    """Resolve bundled data/binary paths both from source and inside PyInstaller."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(getattr(sys, "_MEIPASS"))
    else:
        base = Path(__file__).resolve().parents[2]
    return base.joinpath(*parts)


def _resolve_freefall_windows_exe() -> Path:
    bundled = resource_path("bin", "freefall-windows.exe")
    if bundled.is_file():
        return bundled
    sibling = Path(__file__).resolve().parents[3] / "freefall" / "bin" / "freefall-windows.exe"
    if sibling.is_file():
        return sibling
    found = shutil.which("freefall-windows")
    if found:
        return Path(found)
    return sibling


def _resolve_freefall_exe() -> Path:
    found = shutil.which("freefall")
    if found:
        return Path(found)
    exe_sibling = Path(sys.executable).parent / "freefall.exe"
    if exe_sibling.is_file():
        return exe_sibling
    return Path(__file__).resolve().parents[3] / "freefall" / ".venv" / "Scripts" / "freefall.exe"


DATA_DIR = Path.home() / ".skyhover"
SETTINGS_PATH = DATA_DIR / "settings.json"
KEYS_PATH = DATA_DIR / "keys.json"
API_KEY_ENV_VARS: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
)
FREEFALL_WINDOWS_EXE = _resolve_freefall_windows_exe()
FREEFALL_EXE = _resolve_freefall_exe()
LOGO_ICO_PATH = resource_path("assets", "skyhover.ico")
LOGO_PNG_PATH = resource_path("assets", "skyhover_logo.png")

DEFAULT_MODEL_PRESETS: list[tuple[str, str]] = [
    ("Claude Code · Sonnet", "claude-code:sonnet"),
    ("Claude Code · Haiku (Fast)", "claude-code:haiku"),
    ("Claude Code · Opus", "claude-code:opus"),
    ("Antigravity · Gemini Hydrogen (Fast)", "antigravity:gemini-4-hydrogen-low"),
    ("Antigravity · Gemini Helium (Low)", "antigravity:gemini-helium-low"),
    ("Antigravity · Gemini Helium (Medium)", "antigravity:gemini-helium-medium"),
    ("Antigravity · Gemini Carbon (Low)", "antigravity:gemini-4-carbon-low"),
    ("Antigravity · Gemini Neon (Low)", "antigravity:gemini-4-neon-low"),
    ("Antigravity · Orchestrator (Neon)", "antigravity:gemini-pro-orchestrator-neon"),
    ("Antigravity · Orchestrator (Carbon)", "antigravity:gemini-pro-orchestrator"),
    ("ChatGPT / Codex CLI · Default", "chatgpt:"),
    ("Anthropic API · Claude Sonnet 4.6", "anthropic:claude-sonnet-4-6"),
    ("Anthropic API · Claude Haiku 4.5", "anthropic:claude-haiku-4-5"),
    ("OpenAI API · GPT-4.1", "openai:gpt-4.1"),
    ("Gemini API · Gemini 2.5 Flash", "gemini:gemini-2.5-flash"),
    ("OpenRouter · Claude Sonnet 4", "openrouter:anthropic/claude-sonnet-4"),
    ("Ollama · Qwen 2.5 VL (Local)", "ollama:qwen2.5vl:7b"),
    ("Local · OpenAI-Compatible (8080)", "openai-compatible:local-model"),
]

VALID_MODES = ("dry-run", "drive", "background", "guide")
VALID_SAFETY_MODES = ("safety", "yolo")
VALID_VISION_MODES = ("auto", "always")


@dataclass
class SkyHoverSettings:
    provider: str = "antigravity:gemini-4-hydrogen-low"
    mode: str = "dry-run"
    safety_mode: str = "safety"
    background_app: str = ""
    vision_mode: str = "auto"  # auto (UIA fast path + vision fallback) | always
    mic_device: str = ""  # "" = auto Windows WASAPI default
    hands_free_voice: bool = True  # True = open-ended auto-VAD continuous mic
    vad_silence_ms: int = 1100  # pause length that ends an utterance in hands-free mode
    persistent_memory: bool = False  # False = turn-based memory; True = ~/.skyhover/memory.json
    subagents_enabled: bool = False  # True = Main orchestrator + Sub-Agent routing
    subagent_provider: str = "antigravity:gemini-helium-low"
    # Backwards-compatible legacy fields (migrated to subagent_provider on load if needed)
    tier_fast_provider: str = "antigravity:gemini-helium-low"
    tier_heavy_provider: str = "antigravity:gemini-4-neon-low"
    tier_bg_provider: str = "antigravity:gemini-4-hydrogen-low"
    display_mode: str = "active"  # "active" | "1" | "2" | ...
    adaptive_wait: bool = True  # stop wait early once screen settles
    show_toast: bool = True  # sleek non-intrusive pill toast on active monitor
    speak_replies: bool = False
    ptt_hotkey: str = "Ctrl+Shift+Space"
    max_turns: int = 8
    local_qwen_url: str = "http://127.0.0.1:8080/v1"
    ollama_url: str = "http://localhost:11434/v1"
    model_presets: list[list[str]] = field(
        default_factory=lambda: [[label, spec] for label, spec in DEFAULT_MODEL_PRESETS]
    )
    _path: Path | None = field(default=None, repr=False, compare=False)

    @classmethod
    def load(cls, path: Path = SETTINGS_PATH) -> "SkyHoverSettings":
        if not path.is_file():
            cfg = cls()
            cfg._path = path
            return cfg
        try:
            raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = cls()
            cfg._path = path
            return cfg
        valid_fields = {k for k in cls.__dataclass_fields__ if not k.startswith("_")}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered)
        cfg._path = path
        if "subagent_provider" not in raw and raw.get("tier_fast_provider"):
            cfg.subagent_provider = str(raw["tier_fast_provider"])
        if cfg.mode not in VALID_MODES:
            cfg.mode = "dry-run"
        if cfg.safety_mode not in VALID_SAFETY_MODES:
            cfg.safety_mode = "safety"
        if cfg.vision_mode not in VALID_VISION_MODES:
            cfg.vision_mode = "auto"
        if not str(cfg.display_mode).strip():
            cfg.display_mode = "active"
        else:
            cfg.display_mode = str(cfg.display_mode).strip()
        if not cfg.model_presets:
            cfg.model_presets = [[label, spec] for label, spec in DEFAULT_MODEL_PRESETS]
        else:
            existing_specs = {item[1] for item in cfg.model_presets if len(item) >= 2}
            merged: list[list[str]] = [[label, spec] for label, spec in DEFAULT_MODEL_PRESETS]
            for item in cfg.model_presets:
                if len(item) >= 2 and item[1] not in {m[1] for m in merged}:
                    merged.append([str(item[0]), str(item[1])])
            if set(existing_specs) != {m[1] for m in merged}:
                cfg.model_presets = merged
        return cfg

    def save(self, path: Path | None = None) -> None:
        target = path or self._path or SETTINGS_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)


def load_api_keys(path: Path = KEYS_PATH) -> dict[str, str]:
    """Load optional locally stored API keys from ~/.skyhover/keys.json."""
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: str(v).strip() for k, v in raw.items() if k in API_KEY_ENV_VARS and str(v).strip()}


def save_api_keys(keys: dict[str, str], path: Path = KEYS_PATH) -> None:
    """Persist optional API keys locally (outside the repository)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = {k: str(v).strip() for k, v in keys.items() if k in API_KEY_ENV_VARS and str(v).strip()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
    tmp.replace(path)


def apply_api_keys_to_env(path: Path = KEYS_PATH, *, override: bool = False) -> None:
    """Load saved API keys into os.environ for direct API providers."""
    for name, value in load_api_keys(path).items():
        if value and (override or not os.environ.get(name)):
            os.environ[name] = value


def build_freefall_config(settings: SkyHoverSettings) -> FreefallConfig:
    """Create a Freefall Config wired to SkyHover settings without altering ~/.config/freefall."""
    cfg = FreefallConfig(
        provider=settings.provider,
        decider="local",
        stt="parakeet:v3",
        reasoning_effort="none",
        confirmations=(settings.safety_mode == "safety"),
        drive_allowed=True,
        max_turns=max(1, int(settings.max_turns)),
    )
    cfg.base_urls["openai-compatible"] = settings.local_qwen_url
    cfg.base_urls["ollama"] = settings.ollama_url
    return cfg
