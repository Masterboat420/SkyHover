<p align="center">
  <img src="assets/skyhover_logo.png" width="112" alt="SkyHover Logo" />
</p>

<h1 align="center">SkyHover</h1>

<p align="center">
  <strong>Model-agnostic Windows desktop voice &amp; screen agent.</strong><br/>
  Works with an API key, a local model, or the <strong>Claude Code</strong>, <strong>Google Antigravity</strong> or <strong>ChatGPT/Codex</strong> command-line app already set up on your PC.
</p>

<p align="center">
  <img src="docs/images/formation.png" width="840" alt="SkyHover working on the request 'Export this invoice and email it to Dana'. A blue line shows the steps done so far, and purple lines show three helpers looking things up. It says step 2 of 5, about 4 minutes left, next to a red stop button." />
</p>

<h3 align="center"><a href="https://github.com/Masterboat420/SkyHover/releases/latest/download/SkyHover.exe">⬇ Download SkyHover.exe for Windows</a></h3>

<p align="center">One file, nothing to install. For 64-bit Windows, tested on Windows 11.</p>

## Get Started

1. **[Download SkyHover.exe](https://github.com/Masterboat420/SkyHover/releases/latest/download/SkyHover.exe)** and open it. Prefer a zip with a quick-start guide? [Get SkyHover.zip](https://github.com/Masterboat420/SkyHover/releases/latest/download/SkyHover.zip).
2. Windows may say **"Windows protected your PC"**, because the app isn't code-signed. If you downloaded it from this page, choose **More info**, then **Run anyway**.
3. Choose what powers it: a Google account, Claude Code if you already use it, an API key, or a model on your own PC.
4. Choose **Practice first** to watch it plan without clicking anything, or let it use your PC.
5. Press **Ctrl + Alt + Space** to type a request, or **Ctrl + Shift + Space** to speak. Press **Esc twice** to stop it.

The speech files (about 1 GB) download by themselves the first time. You can type until they're ready. Can't see the screen? Press **F2** on the welcome screen for voice guidance.

---

> [!WARNING]
> **SkyHover controls your real mouse and keyboard, and AI models make mistakes.** Text on a web page, in an email or in a document can also try to trick the model into doing something you didn't ask for. Keep **Ask before risky steps** on, watch what it does, and don't use it for banking, passwords or anything you can't undo. Press **Esc twice** to stop it. It is provided as is, with no warranty.

## What It Looks Like

| Ask by typing or talking | It asks before risky steps |
|---|---|
| <img src="docs/images/ask.png" alt="A rounded glass bar with the request 'Export this invoice and email it to Dana', a microphone button and a blue 'Do this now' row." /> | <img src="docs/images/permission.png" alt="A card titled 'Allow this step?' for pressing Ctrl+Enter, which sends the email, with the buttons 'Don't allow' and 'Allow once'." /> |

**While it works,** the island shows the step it is on, the time left and what each helper is doing:

<img src="docs/images/working.png" width="840" alt="The island during a job: step 2 of 5, 'Write the email', 2 minutes 10 seconds so far, about 4 minutes left, three helper cards and a red stop button." />

**Settings** are in plain words:

<img src="docs/images/settings.png" width="720" alt="The Behaviour page in Settings: what SkyHover does, 'Ask before risky steps' switched on, how it reads the screen, which monitor it uses, and the keyboard shortcuts." />

*The names and tasks in these pictures are made up.*

## Features

- **Model-Agnostic Routing:** Switch effortlessly between command-line apps you have already signed in to, direct cloud APIs, and local/offline models — plus add any custom `provider:model` model in **Settings > Models**.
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

## For Developers

### Run from Source (Windows, Python 3.12 / 3.13)
```powershell
git clone https://github.com/Masterboat420/SkyHover.git
cd SkyHover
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

## Your Accounts

SkyHover is an independent project. It is not made, endorsed or supported by Anthropic, Google, OpenAI, Autodesk or anyone else named here, and their names belong to them.

It never sees your password or sign-in token: signing in happens in each company's own app or website, and SkyHover then runs that app on your PC. Your use still falls under that company's terms and usage limits, and you are responsible for following them. **Check that your plan allows use through another program.** If you are not sure, use an API key or a local model. SkyHover does not offer a Claude account sign-in.

## Local Storage & Privacy

SkyHover has no analytics or usage tracking. It connects to the AI service you picked, to Hugging Face to download the speech models, and to Google's installer if you choose to set up Antigravity. Your requests, and the screen text or screenshots needed to carry them out, go to the AI service you picked. Your voice is transcribed on your PC and the audio is not sent.

All configuration, saved workflows, optional persistent memory, logs, and optional API keys are stored only on your PC inside `%USERPROFILE%\.skyhover\` (`settings.json`, `workflows.json`, `memory.json`, `job.json`, `keys.json`, `skyhover.log`). `keys.json` is plain text, so anyone who can open your Windows account can read it. Never share these files or attach them to an issue. With **Memory on**, your saved notes are sent to the AI service you picked with each request, and an API key is sent to the service it belongs to.

Password fields detected via Windows UI Automation are listed to the model as `[PASSWORD FIELD]`. Screenshots are not redacted, so anything visible on screen can reach the model you picked.

The screen cache is never written to disk. Its text is sent to the model you picked only when you make a request. It skips password managers, private browser windows and windows with a detected password field; add more apps to skip in **Settings > Memory and privacy**. Other private text on screen can be read, so turn it off when that matters.

`skyhover.log` leaves out your requests, the agent's replies and the text it types, and keeps only their length. It does record the steps taken, including the names of apps, buttons and web addresses, so look through it before showing it to anyone. Text typed into a detected password field is saved in workflows as `{{password}}`; pass it on replay: `run workflow login password=...`. Other typed text is kept in saved workflows, because replay needs it.

## Security

Please report security problems privately. See [SECURITY.md](SECURITY.md).

## License and Credits

SkyHover is released under the [MIT License](LICENSE). The software and speech models it uses have their own licences, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Built on top of [Freefall](https://github.com/walidboulanouar/freefall) (MIT License) for command parsing, safety gating, and Windows input injection, inspired by [Hover](https://github.com/markkashef/hover).
