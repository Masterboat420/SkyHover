<p align="center">
  <img src="assets/skyhover_logo.png" width="112" alt="SkyHover Logo" />
</p>

<h1 align="center">SkyHover</h1>

<p align="center">
  <strong>Model-agnostic Windows desktop voice &amp; screen agent.</strong><br/>
  Use your existing <strong>Claude Code</strong>, <strong>Google Antigravity</strong>, or <strong>ChatGPT/Codex</strong> CLI subscription — or bring any API key or local model.
</p>

---

## Features

- **Model-Agnostic Routing:** Switch effortlessly between subscription CLIs (no API key needed), direct cloud APIs, and local/offline models — plus add any custom `provider:model` preset in the **⚙** dialog.
- **Main + Sub-Agents Toggle:** Toggle **Sub-Agents: ON** to pair a heavy **Main** orchestrator model (e.g. Claude Sonnet/Opus, Gemini Neon) with a fast **Sub** model (e.g. Claude Haiku, Gemini Helium) for quick UI steps and parallel background research (`/bg ...`).
- **UIA Fast Path + Vision Fallback:** Reads native Windows UI Automation controls (~120–175 ms) to act without sending screenshot tokens whenever possible, falling back to vision automatically for canvas apps.
- **On-Device Voice Input (Parakeet V3):** Hands-free auto-VAD continuous mic (`Auto-Send`) or manual push-to-stop, transcribed 100% locally via ONNX Runtime. Automatically downloads on first launch (~660 MB, SHA-256 verified).
- **Safe by Default:** Supports `Dry-Run`, `Guide`, `Drive`, and `Background` modes, **Safety** (interactive confirmation card) vs **YOLO**, user-input takeover protection, and instant **`Esc × 2`** emergency stop.
- **Reusable Workflows & Optional Persistent Memory:** Save any run as a 0-token parameterized workflow (`/save <name>`) and toggle persistent memory (`Mem: ON/OFF`) on demand.

## Supported Models

| Category | Provider Spec | Setup |
|---|---|---|
| **Claude Code CLI** | `claude-code:sonnet`, `claude-code:haiku`, `claude-code:opus` | Install &amp; sign in to `claude` CLI (no API key) |
| **Google Antigravity CLI** | `antigravity:gemini-4-hydrogen-low`, `gemini-helium-low`, `gemini-4-neon-low`, etc. | Install &amp; sign in to `agy` CLI (no API key) |
| **ChatGPT / Codex CLI** | `chatgpt:` | Install &amp; sign in to `codex` CLI (no API key) |
| **Anthropic API** | `anthropic:claude-sonnet-4-6`, `anthropic:claude-haiku-4-5` | Set `ANTHROPIC_API_KEY` in **⚙** dialog or env |
| **OpenAI API** | `openai:gpt-4.1` | Set `OPENAI_API_KEY` in **⚙** dialog or env |
| **Gemini API** | `gemini:gemini-2.5-flash` | Set `GEMINI_API_KEY` in **⚙** dialog or env |
| **OpenRouter** | `openrouter:<vendor>/<model>` | Set `OPENROUTER_API_KEY` in **⚙** dialog or env |
| **DeepSeek** | `deepseek:<model>` | Set `DEEPSEEK_API_KEY` in **⚙** dialog or env |
| **Ollama (Local)** | `ollama:qwen2.5vl:7b` (or any vision/text model) | Run Ollama locally (`http://localhost:11434/v1`) |
| **OpenAI-Compatible Local** | `openai-compatible:<model>` | llama.cpp / LM Studio / vLLM (`http://127.0.0.1:8080/v1`) |

## Quick Start

### Option A: Prebuilt `SkyHover.exe`
1. Download `SkyHover.exe` from Releases and run it.
   *(If Windows SmartScreen warns that the build is unsigned, click **More info → Run anyway**.)*
2. Click **⚙** to verify your detected subscription CLI (`claude`, `agy`, or `codex`) or enter optional API keys / local server URLs.
3. On first launch, the local Parakeet V3 speech model downloads automatically into `%USERPROFILE%\.freefall\models`.

### Option B: Run from Source (Windows, Python 3.12 / 3.13)
```powershell
git clone https://github.com/<your-username>/skyhover.git
cd skyhover
uv venv --python 3.13
uv pip install -e ".[dev]"
.\launch-skyhover.ps1
```

### Build Standalone `SkyHover.exe`
```powershell
.venv\Scripts\python.exe build_exe.py
```
Outputs `dist\SkyHover.exe` with the embedded icon and local speech runtime.

## Hotkeys & Slash Commands

| Shortcut / Command | Action |
|---|---|
| `Ctrl + Shift + Space` | Toggle Live Mic / Voice Input |
| `Esc × 2` | Emergency Stop |
| `Ctrl + Alt + 1..5` | Replay top 5 saved workflows |
| `/save <name>` | Save last run as a 0-token workflow |
| `/workflows` | Toggle Workflows drawer |
| `/bg <prompt>` | Run a read-only background research sub-agent |
| `/remember <fact>` | Save a pinned note to persistent memory |
| `/memory` / `/clear-memory` | View or clear persistent memory |
| `/stop` | Stop current task |

## Local Storage & Privacy

All configuration, saved workflows, optional persistent memory, logs, and optional API keys stay strictly on your PC inside `%USERPROFILE%\.skyhover\` (`settings.json`, `workflows.json`, `memory.json`, `keys.json`, `skyhover.log`). API keys are never written inside the repository.

Password fields detected via Windows UI Automation are automatically redacted as `[PASSWORD FIELD]`.

## Credits

Built on top of [Freefall](https://github.com/walidboulanouar/freefall) (MIT License) for command parsing, safety gating, and Windows input injection, inspired by [Hover](https://github.com/markkashef/hover).
