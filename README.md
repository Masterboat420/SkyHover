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

- **Model-Agnostic Routing:** Switch effortlessly between subscription CLIs (no API key needed), direct cloud APIs, and local/offline models — plus add any custom `provider:model` model in **Settings > Models**.
- **Lead + Helpers:** Pair a **main model** (e.g. Claude Opus) with a **helper model** (e.g. Claude Sonnet). The main model can send up to 4 helpers at once to look things up online while it keeps working, and quick tasks go straight to the helper model. The Formation view shows who is doing what.
- **The Island:** A small glass capsule that opens to take a request, shows progress, and asks before risky steps. It is blanked out in the model's screenshots, the agent's own clicks pass through it, and you can record your screen with it open.
- **UIA Fast Path + Vision Fallback:** Reads native Windows UI Automation controls (~120–175 ms) to act without sending screenshot tokens whenever possible, falling back to vision automatically for canvas apps.
- **Screen Cache (optional, off by default):** Keeps the text of the active window in RAM using the OCR built into Windows (CPU only, no VRAM), so the model can often skip the screenshot. It asks for one when text is not enough. Turn it on in **Settings > Memory and privacy**.
- **On-Device Voice Input (Parakeet V3):** Hands-free auto-VAD continuous mic (`Auto-Send`) or manual push-to-stop, transcribed 100% locally via ONNX Runtime. Automatically downloads on first launch (~660 MB, SHA-256 verified).
- **Starts While You Talk:** Reads your words as you speak and prepares the request at each short pause, but holds every action until you finish. Only opening an app or scrolling may happen sooner.
- **Opens Apps by the Name You Say:** Matches installed apps ("fusion three sixty" opens Autodesk Fusion). If nothing matches, the model looks for it on screen.
- **Sticks With a Job:** Keeps the goal, a plan and the conversation, works through every step, and understands "yep, keep going". With **Memory on** (in the island), it can carry on after you close and reopen it.
- **A Stronger Model for Hard Jobs:** Everyday requests stay with the main model. Demanding jobs go to a second one you choose (Claude Opus by default), and so does a job the main model gets stuck on.
- **Builds in Autodesk Fusion With Scripts:** Connect Fusion in **Settings > Models** and models can build with exact Python scripts instead of clicks. The add-in talks to SkyHover through files in your user folder, not the network. Scripts may use only the Fusion API and calculation modules. Saving, exporting or closing always asks first, and with **Ask before risky steps** on, so does every script. The check is a safeguard, not a perfect sandbox, so save your design first.
- **Uses Buttons and Fields by Name:** Reads the controls of any program that exposes them to Windows, including menus and dialogs, and presses or fills them by name instead of position. Risky names such as "Delete" or "Send" ask first, and saved workflows keep working after a window moves. For small text and icons, the model can zoom in.
- **Shows Progress on Long Jobs:** Time so far, the step it is on, and an estimate of the time left based on how long finished steps took. If the model goes silent, it says so, so you can tell thinking from stalling.
- **Asks Out Loud, Hears Your Answer:** Questions are read by a natural voice that runs on your PC (English and French), and the microphone opens for a spoken yes, no or longer answer.
- **Voice Guidance:** For using the PC without seeing the screen. Everything is spoken, results are described in words, and risky steps are always confirmed. Turn it on in **Settings > Voice**, with F2 on the first screen, or by saying "turn on voice guidance". Speech uses [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) (BigScience Open RAIL-M licence).
- **Safe by Default:** Supports `Dry-Run`, `Guide`, `Drive`, and `Background` modes, **Safety** (interactive confirmation card) vs **YOLO**, user-input takeover protection, and instant **`Esc × 2`** emergency stop.
- **Reusable Workflows & Optional Persistent Memory:** Save any run as a 0-token parameterized workflow (`/save <name>`) and toggle persistent memory (`Mem: ON/OFF`) on demand.

## Supported Models

| Category | Provider Spec | Setup |
|---|---|---|
| **Claude Code CLI** | `claude-code:sonnet`, `claude-code:haiku`, `claude-code:opus` | Install &amp; sign in to `claude` CLI (no API key) |
| **Google Antigravity CLI** | `antigravity:gemini-4-hydrogen-low`, `gemini-helium-low`, `gemini-4-neon-low`, etc. | Install &amp; sign in to `agy` CLI (no API key) |
| **ChatGPT / Codex CLI** | `chatgpt:` | Install &amp; sign in to `codex` CLI (no API key) |
| **Anthropic API** | `anthropic:claude-sonnet-5-6`, `anthropic:claude-opus-5-6` | Set `ANTHROPIC_API_KEY` in **Settings > Keys** or env |
| **OpenAI API** | `openai:gpt-4.1` | Set `OPENAI_API_KEY` in **Settings > Keys** or env |
| **Gemini API** | `gemini:gemini-2.5-flash` | Set `GEMINI_API_KEY` in **Settings > Keys** or env |
| **OpenRouter** | `openrouter:<vendor>/<model>` | Set `OPENROUTER_API_KEY` in **Settings > Keys** or env |
| **DeepSeek** | `deepseek:<model>` | Set `DEEPSEEK_API_KEY` in **Settings > Keys** or env |
| **Ollama (Local)** | `ollama:qwen2.5vl:7b` (or any vision/text model) | Run Ollama locally (`http://localhost:11434/v1`) |
| **OpenAI-Compatible Local** | `openai-compatible:<model>` | llama.cpp / LM Studio / vLLM (`http://127.0.0.1:8080/v1`) |

## Quick Start

### Option A: Prebuilt `SkyHover.exe`
1. Download `SkyHover.exe` from Releases and run it.
   *(If Windows SmartScreen warns that the build is unsigned, click **More info → Run anyway**.)*
2. Open **Settings** to verify your detected subscription CLI (`claude`, `agy`, or `codex`) or enter optional API keys / local server URLs.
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
| `Ctrl + Alt + Space` | Ask (opens the island). If another app uses it: `Alt + Shift + Space`; Settings > Behaviour shows the current one |
| `Ctrl + Shift + Space` | Toggle Live Mic / Voice Input |
| `Esc × 2` | Emergency Stop |
| `Ctrl + Alt + 1..5` | Replay top 5 saved workflows |
| `/save <name>` | Save last run as a 0-token workflow |
| `/workflows` | Show saved workflows |
| `/bg <prompt>` | Run a read-only background research sub-agent |
| `/remember <fact>` | Save a pinned note to persistent memory |
| `/memory` / `/clear-memory` | View or clear persistent memory |
| `/stop` | Stop current task |

## Local Storage & Privacy

All configuration, saved workflows, optional persistent memory, logs, and optional API keys stay strictly on your PC inside `%USERPROFILE%\.skyhover\` (`settings.json`, `workflows.json`, `memory.json`, `job.json`, `keys.json`, `skyhover.log`). API keys are never written inside the repository.

Password fields detected via Windows UI Automation are listed to the model as `[PASSWORD FIELD]`. Screenshots are not redacted, so anything visible on screen can reach the model you picked.

The screen cache is never written to disk. Its text is sent to the model you picked only when you make a request. It skips password managers, private browser windows and windows with a detected password field; add more apps to skip in **Settings > Memory and privacy**. Other private text on screen can be read, so turn it off when that matters.

`skyhover.log` never contains your requests, the agent's replies or the text it types, only their length. Text typed into a detected password field is saved in workflows as `{{password}}`; pass it on replay: `run workflow login password=...`. Other typed text is kept in saved workflows, because replay needs it.

## Credits

Built on top of [Freefall](https://github.com/walidboulanouar/freefall) (MIT License) for command parsing, safety gating, and Windows input injection, inspired by [Hover](https://github.com/markkashef/hover).
