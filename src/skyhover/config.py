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

from . import languages
from .screen_cache import DEFAULT_BLOCKED_APPS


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
    ("Antigravity · Gemini Helium (Fast)", "antigravity:gemini-helium-low"),
    ("Antigravity · Gemini Hydrogen (Low)", "antigravity:gemini-4-hydrogen-low"),
    ("Antigravity · Gemini Helium (Medium)", "antigravity:gemini-helium-medium"),
    ("Antigravity · Gemini Carbon (Low)", "antigravity:gemini-4-carbon-low"),
    ("Antigravity · Gemini Neon (Low)", "antigravity:gemini-4-neon-low"),
    ("Antigravity · Orchestrator (Neon)", "antigravity:gemini-pro-orchestrator-neon"),
    ("Antigravity · Orchestrator (Carbon)", "antigravity:gemini-pro-orchestrator"),
    ("ChatGPT / Codex CLI · Default", "chatgpt:"),
    ("Anthropic API · Claude Sonnet 5.6", "anthropic:claude-sonnet-5-6"),
    ("Anthropic API · Claude Opus 5.6", "anthropic:claude-opus-5-6"),
    ("Anthropic API · Claude Haiku 5.5", "anthropic:claude-haiku-5-5"),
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
    setup_done: bool = False  # the first-start screen was completed
    tour_seen: bool = False  # the tour was shown, to the end or not
    provider: str = "claude-code:sonnet"
    mode: str = "dry-run"
    safety_mode: str = "safety"
    keep_way_back: bool = True  # list the user's folders and copy the open document before a job, for undo
    check_results: str = "auto"  # look at the result before saying done: "auto" (bigger jobs) | "always" | "never"
    ask_new_app: str = "phone"  # ask before a job uses another program: "phone" (jobs from the phone) | "always" | "never"
    ask_on_screen: str = "unsure"  # show what is meant and ask: "unsure" (when it is not clear) | "always" (every change) | "never"
    background_app: str = ""
    vision_mode: str = "auto"  # auto (UIA fast path + vision fallback) | always
    mic_device: str = ""  # "" = auto Windows WASAPI default
    hands_free_voice: bool = True  # True = open-ended auto-VAD continuous mic
    vad_silence_ms: int = 700  # pause length that ends an utterance in hands-free mode
    persistent_memory: bool = False  # False = turn-based memory; True = ~/.skyhover/memory.json
    subagents_enabled: bool = False  # True = Main orchestrator + Sub-Agent routing
    subagent_provider: str = "claude-code:sonnet"
    # Backwards-compatible legacy fields (migrated to subagent_provider on load if needed)
    tier_fast_provider: str = "antigravity:gemini-helium-low"
    tier_heavy_provider: str = "antigravity:gemini-4-neon-low"
    tier_bg_provider: str = "antigravity:gemini-4-hydrogen-low"
    work_ahead: bool = True  # prepare requests while the user is still speaking
    cut_in: bool = True  # people can interrupt SkyHover while it speaks
    hard_model: str = "claude-code:opus"  # takes over demanding jobs; "" = always the main model
    step_pace: dict[str, float] = field(default_factory=dict)  # seconds per plan step, by model, for estimates
    max_helpers: int = 3  # helpers the main model may run at once
    auto_limit: int = 200  # requests a day SkyHover may make by itself (watching, schedules); 0 = no limit
    watch_on: bool = False  # point out mistakes in the programs below, without being asked
    watch_apps: list[str] = field(default_factory=list)
    watch_model: str = ""  # "" = the main model
    power_model: str = ""  # "" = the model for demanding jobs
    power_minutes: int = 30  # power mode ends by itself after this long
    wake_word: bool = False  # listen for the name, on this PC only
    wake_heard: list[str] = field(default_factory=list)  # how the speech model writes the name when this user says it
    phone_control: bool = False  # the phone page, on the user's own Tailscale network
    phone_touch: bool = False  # phones may also use the mouse and keyboard
    hide_from_recordings: bool = False  # Windows then treats SkyHover as protected, which stops NVIDIA recording
    island_pos: list[int] = field(default_factory=list)  # [centre x, top y]; empty = top centre
    display_mode: str = "active"  # "active" | "1" | "2" | ...
    stay_on_monitor: bool = False  # never look at or use any other monitor than the one in display_mode
    own_hands: bool = True  # its own pointer, and it leaves the user's mouse and window alone while they work elsewhere
    adaptive_wait: bool = True  # stop wait early once screen settles
    show_toast: bool = True  # sleek non-intrusive pill toast on active monitor
    speak_answers: bool = True  # read answers and questions aloud; finished actions stay silent
    eyes_free: bool = False  # voice guidance: everything is spoken, for people who cannot see the screen
    known_names: list[str] = field(default_factory=list)  # names to listen for: people, projects, programs
    use_screen_reader: bool = True  # speak through NVDA or JAWS while one is running
    spoken_languages: list[str] = field(default_factory=list)  # what the user speaks, the main one first; empty = any, see languages.py
    voice_name: str = "anna"  # for English: anna, vera (warm), F1-F5, M1-M5 or "windows"
    voice_french: str = "estelle"  # for French: estelle (warm), F1-F5, M1-M5 or "windows"
    voice_speed: float = 1.05
    screen_cache: bool = False  # True = keep the active window's text in RAM (never on disk)
    cache_blocked_apps: list[str] = field(default_factory=lambda: list(DEFAULT_BLOCKED_APPS))
    ptt_hotkey: str = "Ctrl+Shift+Space"
    max_turns: int = 40  # looks at the screen per request; Stop and Esc×2 always work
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
        if "voice_french" not in raw and "voice_name" in raw:  # from when one voice spoke both
            cfg.voice_name, cfg.voice_french = ("anna", "estelle") if cfg.voice_name == "F1" else (cfg.voice_name, cfg.voice_name)
        if "setup_done" not in raw:
            cfg.setup_done = True  # from before that screen existed
        if "subagent_provider" not in raw and raw.get("tier_fast_provider"):
            cfg.subagent_provider = str(raw["tier_fast_provider"])
        if cfg.max_turns == 8:  # the old default, too short for real jobs and never offered in the UI
            cfg.max_turns = 40
        if cfg.vad_silence_ms == 1100:  # the old default, saved to disk but never offered in the UI
            cfg.vad_silence_ms = 700
        if cfg.mode not in VALID_MODES:
            cfg.mode = "dry-run"
        if cfg.safety_mode not in VALID_SAFETY_MODES:
            cfg.safety_mode = "safety"
        if cfg.vision_mode not in VALID_VISION_MODES:
            cfg.vision_mode = "auto"
        cfg.spoken_languages = languages.valid(cfg.spoken_languages)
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


def short_model(spec: str) -> str:
    """A model's everyday name: "claude-code:sonnet" is "Sonnet"."""
    vendor, _, model = spec.partition(":")
    name = (model or vendor).split("/")[-1].lower()
    for known in ("orchestrator", "opus", "sonnet", "haiku", "fable", "hydrogen", "helium", "carbon", "neon"):
        if known in name:
            return known.capitalize()
    return "Codex" if vendor in ("chatgpt", "codex") and not model else (model or vendor)[:24]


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
