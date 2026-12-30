<p align="center">
  <img src="assets/skyhover_logo.png" width="112" alt="SkyHover Logo" />
</p>

<h1 align="center">SkyHover</h1>

<p align="center">
  <strong>Tell your Windows PC what to do, by voice, by typing or from your phone. With the AI you choose.</strong><br/>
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
3. Choose what powers it: a Google account, Claude Code if you already use it, an API key, or a model on your own PC. [See how fast they are](#model-benchmarks).
4. Choose **Practice first** to watch it plan without clicking anything, or let it use your PC.
5. Take the short tour, or skip it. Then press **Ctrl + Alt + Space** to type a request, or **Ctrl + Shift + Space** to speak. Press **Esc twice** to stop it.
6. Want it on your phone too? See [Use It From Your Phone](#use-it-from-your-phone).

Phone control, undo, learning by watching, connectors and screen reader support need **version 0.2.0** or later. Asking on the screen, the job list, set times, Watch, power mode, the usage page and the wake word need **version 0.3.0** or later. The microphone that stays open needs **version 0.4.0** or later. Its own mouse and keyboard, staying on one monitor, correcting a running job, cutting in and "tell me when" need **version 0.5.0** or later. The tour, choosing the languages you speak, answers to choose from and moving windows to another monitor need **version 0.6.0** or later. [See which version is out](https://github.com/Masterboat420/SkyHover/releases).

The speech files (about 1 GB) download by themselves the first time. You can type until they're ready. Can't see the screen? Press **F2** on the welcome screen for voice guidance.

---

> [!WARNING]
> **SkyHover controls your real mouse and keyboard, and AI models make mistakes.** Text on a web page, in an email or in a document can also try to trick the model into doing something you didn't ask for. Keep **Ask before risky steps** on, watch what it does, and don't use it for banking, passwords or anything you can't undo. Press **Esc twice** to stop it. It is provided as is, with no warranty.

## What It Looks Like

| Ask by typing or talking | It asks before risky steps |
|---|---|
| <img src="docs/images/typing.png" alt="A rounded glass bar with the request 'Export this invoice and email it to Dana', a microphone button and a blue 'Do this now' row." /> | <img src="docs/images/permission.png" alt="A card titled 'Allow this step?' for pressing Ctrl+Enter, which sends the email, with the buttons 'Don't allow' and 'Allow once'." /> |

**While it works,** the island shows the step it is on, the time left and what each helper is doing:

<img src="docs/images/working.png" width="840" alt="The island during a job: step 2 of 5, 'Write the email', 2 minutes 10 seconds so far, about 4 minutes left, three helper cards and a red stop button." />

**It asks when it isn't sure.** Rings show what it means, right on your screen. Say a number or click one:

<img src="docs/images/ask.png" width="840" alt="A map with three places ringed and numbered in blue, and a card that asks 'Which Mill should I rename?' with the choices Mill Pond, Mill Street, Miller Farm and None of these." />

**Misheard a word that matters?** It says what it heard and offers what you may have meant. Say one, click one, or answer in your own words:

<img src="docs/images/question.png" width="560" alt="A card that asks: I heard 'rename it to male bond'. What should the file be called? The answers are Mill Pond and Mail Bond, with a field to type something else." />

**A short tour** shows what you can say the first time you open it:

<img src="docs/images/tour.png" width="560" alt="The first page of the tour, 'Ask in your own words', with the keys to type or say a request and three examples with a 'Try it' button." />

**It can point out a mistake before you ask** (off until you switch it on):

<img src="docs/images/watch.png" width="840" alt="A quiet line on the island: 'Maple Woods is marked as Water, but the map shows Forest.' with the buttons Show me, Fix it and Not a mistake." />

**Jobs wait their turn, or start at a set time:**

<img src="docs/images/jobs.png" width="720" alt="The Jobs page in Settings: two jobs waiting, and two at set times, 'Make the weekly report' every Friday at 4:00 PM and 'Look up the weather in Paris' Monday to Friday at 8:00 AM." />

**You can see what it uses:**

<img src="docs/images/usage.png" width="720" alt="The Usage page in Settings: requests and tokens for today and the last 7 days, a daily limit for what it does by itself, and the use by model." />

**Take over at any time.** Use the mouse or keyboard and the job waits. **Carry on** hands it back:

<img src="docs/images/takeover.png" width="840" alt="The island while the job waits. It says 'You have control' and has a blue 'Carry on' button and a red stop button." />

**Show it a task once,** and it can do it again:

<img src="docs/images/watching.png" width="840" alt="The island while SkyHover is being shown a task. It says 'Watching: send the monthly report', 4 steps, with the buttons Cancel and Done." />

**It checks its work, and you can undo it:**

<img src="docs/images/undo.png" width="840" alt="The island after a job. It says 'Done, checked', with an Undo button." />

**Connectors** do things directly in a program while you go on working. They are set up once and work with every model:

<img src="docs/images/connectors.png" width="720" alt="The Connectors page in Settings, with Blender, Home Assistant and Notion ready to use, GitHub switched off, and a choice for each of when to ask first." />

**Settings** are in plain words:

<img src="docs/images/settings.png" width="720" alt="The Behaviour page in Settings: what SkyHover does, 'Ask before risky steps' switched on, 'Show me on the screen' set to 'When it isn't sure', Start with Windows, how it reads the screen and when it checks the result." />

*The names and tasks in these pictures are made up.*

## Use It From Your Phone

See your PC's screen on your phone, talk to SkyHover, answer its questions, and take over with a touch.

<img src="docs/images/phone.png" width="840" alt="The phone page on a foldable phone, open and closed. Open: the PC's screen fills the page, with the question 'Allow this step?' and a small row of buttons below it. Closed: the PC's screen across the phone, the hint 'Tap to click. Slide to scroll. Hold for a right click.' and the same small row of buttons." />

1. Install [Tailscale](https://tailscale.com/download) on the PC and the phone, with the same sign-in. It is free for personal use and makes a private network of your own devices.
2. In SkyHover, open **Settings > Phone** and switch on **Phone control**.
3. Choose **Add a phone**, scan the code, and say yes on the PC if both show the same number.
4. To tap and type from the phone as well, switch on **Let phones use the mouse and keyboard**.

It is off until you switch it on, never open to the internet, and the PC always shows when a phone is watching. The PC has to stay on and unlocked. A phone that can control your PC is like a key to it, so lock your phone, and remove it in Settings if you lose it.

## Connectors: What They Could Do

A connector lets SkyHover work inside a program directly instead of clicking through it. That is faster, it leaves your mouse and keyboard free, and it works with whichever model you use. They follow the open [MCP](https://modelcontextprotocol.io) standard, so any MCP server can be added. Some to start with:

| Connector | What you could ask | How it starts |
|---|---|---|
| [Files](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem) | "Find the invoices from March and put them in one folder" | `npx -y @modelcontextprotocol/server-filesystem C:\path\to\folder` |
| [Web browser (Playwright)](https://github.com/microsoft/playwright-mcp) | "Look up the opening hours of these five shops" | `npx @playwright/mcp@latest` |
| [Chrome DevTools](https://github.com/ChromeDevTools/chrome-devtools-mcp) | "Why is this web page slow?" | `npx -y chrome-devtools-mcp@latest` |
| [Notion](https://github.com/makenotion/notion-mcp-server) | "Add this to my meeting notes" | See its page; needs a Notion key |
| [GitHub](https://github.com/github/github-mcp-server) | "Which issues are waiting for me?" | See its page; needs a GitHub key |
| [Home Assistant](https://www.home-assistant.io/integrations/mcp_server) | "Turn off the lights downstairs" | The address of your Home Assistant, with a key |
| [Blender](https://github.com/ahujasid/mcp-for-blender) | "Make the table two metres long and add four chairs" | `uvx blender-mcp`, and its add-on in Blender |
| [Autodesk Fusion](https://help.autodesk.com/cloudhelp/ENU/Fusion-MCP/files/FMCP-OVERVIEW.htm) | "What are the dimensions of this part?" | See its page. SkyHover also has its own Fusion add-in |

There are many more in the [MCP registry](https://registry.modelcontextprotocol.io).

**To add one,** open **Settings > Connectors**, give it a name, and paste its address, its command, or the piece of settings (JSON) its maker shows. Already using some in Claude, Codex, Gemini, Antigravity or Cursor? Choose **Import**. Commands that start with `npx` need [Node.js](https://nodejs.org), and `uvx` needs [uv](https://docs.astral.sh/uv/).

**Good to know:** these are made by others, and they have not each been tested with SkyHover. They run with your rights, so add only ones you trust, and give them only the folders and accounts they need. SkyHover asks before a connector changes something, unless you turn that off.

## Features

- **Model-Agnostic Routing:** Switch effortlessly between command-line apps you have already signed in to, direct cloud APIs, and local/offline models — plus add any custom `provider:model` model in **Settings > Models**.
- **Lead + Helpers:** Pair a **main model** (e.g. Claude Opus) with a **helper model** (e.g. Claude Sonnet). The main model can send up to 4 helpers at once to look things up online while it keeps working, and quick tasks go straight to the helper model. The Formation view shows who is doing what.
- **The Island:** A small glass capsule that opens to take a request, shows progress, and asks before risky steps. It is blanked out in the model's screenshots, the agent's own clicks pass through it, and you can record your screen with it open.
- **UIA Fast Path + Vision Fallback:** Reads native Windows UI Automation controls (~120–175 ms) to act without sending screenshot tokens whenever possible, falling back to vision automatically for canvas apps.
- **Screen Cache (optional, off by default):** Keeps the text of the active window in RAM using the OCR built into Windows (CPU only, no VRAM), so the model can often skip the screenshot. It asks for one when text is not enough. Turn it on in **Settings > Memory and privacy**.
- **Phone Control:** Your PC's screen, sound and SkyHover on your phone, over your own Tailscale network. Tap, scroll, zoom and type, by hand or by asking.
- **Its Own Mouse and Keyboard:** Keep working in another window while it does a job. A blue pointer shows where it is working. In the same window as you, it also leaves your mouse alone where the program allows it. Some programs only accept the real mouse, so it borrows yours for a moment and puts it back. You can switch this off in **Settings > Behaviour**.
- **Stays on One Monitor (off by default):** Choose a monitor, and it looks at and works on that one only.
- **Moves Windows Between Monitors:** "Put this on the other monitor." It knows which windows are open and where, so "pause the video" also works while another program is in front.
- **Taking Over Is Safe:** Click or type in the window it is working in, or take control from your phone, and the job pauses. Choose **Carry on** and it looks at the screen again before it goes on.
- **Correct It Halfway:** Say "no wait, make that four" while a job runs, and it changes that job instead of starting a new one. If it isn't sure which you mean, it asks.
- **Cut In:** While the microphone is open, talk over SkyHover and it stops to listen. Works best with headphones or on your phone.
- **Tell Me When:** "Tell me when the export is done." Your PC checks that window, or your downloads, every few seconds without using AI, and SkyHover tells you.
- **Asks on the Screen:** If a request could mean several things, it rings and numbers them on your screen and asks. Say a number, click one, or tap it on your phone. Before a risky step it rings the exact spot. Your clicks and typing still go to your program, and a clear request is done straight away. When it misheard a word and a wrong guess would close, rename, send or delete something, it offers what you may have meant. Say one, click one, or answer in your own words.
- **Job List:** Ask for something while it is busy, and it waits its turn. "Do this first", "cancel the second one" and "what's next?" work. After a problem it asks before going on.
- **Jobs at a Set Time:** "Every Friday at 4, make the weekly report." It repeats back what it understood before saving. Look-ups run in the background; anything that needs the mouse waits until you have stepped away, or asks.
- **Watch (off by default):** Points out a likely mistake in programs you choose, such as a wrong label or a sum that is off. Your PC does the watching, and the model gets one picture when something changed and you pause. It only makes a remark, with **Show me**, **Fix it** and **Not a mistake**.
- **Power Mode:** Answers sooner and watches closely, with a second look before it speaks up. It always shows what it has used, and ends by itself.
- **Usage Page:** What each model and feature used, counted on your PC, with a daily limit for everything SkyHover does by itself.
- **Wake Word (trial, off by default):** Say "SkyHover" and what you want. It is heard on your PC only. If it doesn't catch the name the way you say it, teach it your voice in **Settings > Voice**.
- **Starts With Windows (optional),** and can be restarted from your phone.
- **Checks Its Work:** After bigger jobs it compares the result with what you asked for before it says done. It also notices when its steps changed nothing.
- **Undo:** Say "undo" to put moved and renamed files back, or to bring back the earlier version of the document you had open.
- **Learns by Watching:** Say "watch me send the report", do it once, and it can repeat it without a model. If the screen has changed, a model finishes the job the same way. It notes names of buttons and what you type, never passwords, private windows or pictures.
- **Connectors (MCP):** Add connectors once and use them with any model. They work without the mouse, so you can go on working meanwhile, and SkyHover asks before anything is changed. It can import the ones you have in Claude, Codex, Gemini, Antigravity or Cursor.
- **A Short Tour:** Six pages with things to try, the first time you open it. Say "show me the tour" to see it again.
- **Works With Screen Readers:** Speaks through NVDA or JAWS while one is running, on braille displays too. Ask "Where am I?", "What can I do here?" or "What changed?" for an instant answer.
- **Finds a New Microphone:** Connect your earbuds after SkyHover has started, and it uses them the next time it listens.
- **On-Device Voice Input (Parakeet Ultra):** Hands-free auto-VAD continuous mic (`Auto-Send`) or manual push-to-stop, transcribed 100% locally via ONNX Runtime. Automatically downloads on first launch (~670 MB, SHA-256 verified). In our tests it made about 30% fewer mistakes than Parakeet V3 with noise or other people talking.
- **Hears the Languages You Speak:** Choose up to three of 25, so that English or French doesn't come out as Russian or Greek. Until you choose, it listens for all of them. Languages with the same letters, such as English and Dutch, can still be mixed up. Find it in **Settings > Voice**.
- **Knows When You've Finished:** It weighs your words and how you say them ([Smart Turn](https://github.com/pipecat-ai/smart-turn), on your PC), so it waits while you think and answers sooner when you're done.
- **One Request After Another:** Tap the microphone on your phone once, or say "SkyHover" at the PC, and keep talking. Each request is sent when you finish it, and waits its turn if a job is running. Say "that's all" to close the microphone. It also closes by itself, after a quiet minute on the phone and 20 seconds at the PC. Risky steps always ask first here.
- **Starts While You Talk:** Reads your words as you speak and prepares the request at each short pause, but holds every action until you finish. Only opening an app or scrolling may happen sooner.
- **Opens Apps by the Name You Say:** Matches installed apps ("fusion three sixty" opens Autodesk Fusion). If nothing matches, the model looks for it on screen.
- **Sticks With a Job:** Keeps the goal, a plan and the conversation, works through every step, and understands "yep, keep going". With **Memory on** (in the island), it can carry on after you close and reopen it.
- **A Stronger Model for Hard Jobs:** Everyday requests stay with the main model. Demanding jobs go to a second one you choose (Claude Opus by default), and so does a job the main model gets stuck on.
- **Builds in Autodesk Fusion With Scripts:** Connect Fusion in **Settings > Models** and models can build with exact Python scripts instead of clicks. The add-in talks to SkyHover through files in your user folder, not the network. Scripts may use only the Fusion API and calculation modules. Saving, exporting or closing always asks first, and with **Ask before risky steps** on, so does every script. The check is a safeguard, not a perfect sandbox, so save your design first.
- **Uses Buttons and Fields by Name:** Reads the controls of any program that exposes them to Windows, including menus and dialogs, and presses or fills them by name instead of position. Risky names such as "Delete" or "Send" ask first, and saved workflows keep working after a window moves. For small text and icons, the model can zoom in.
- **Shows Progress on Long Jobs:** Time so far, the step it is on, and an estimate of the time left based on how long finished steps took. If the model goes silent, it says so, so you can tell thinking from stalling.
- **Asks Out Loud, Hears Your Answer:** Questions are read by a warm voice that runs on your PC (English and French), and the microphone opens for a spoken yes, no or longer answer.
- **Understands Names:** What you say is never rewritten. The model gets hints from your open windows, installed apps and names you add, and asks when a word makes no sense or was hard to hear and matters.
- **Voice Guidance:** For using the PC without seeing the screen. Everything is spoken, results are described in words, and risky steps are always confirmed. Turn it on in **Settings > Voice**, with F2 on the first screen, or by saying "turn on voice guidance". No blind person has tested it yet, so feedback is very welcome.
- **Some Steps Always Ask:** Paying, signing in, signing, and restarting, shutting down, signing out of or putting Windows to sleep need your yes, even with **Ask before risky steps** off. It recognises them by their names, so it can miss one. Keep watching what it does.
- **Safe by Default:** Supports `Dry-Run`, `Guide`, `Drive`, and `Background` modes, **Safety** (interactive confirmation card) vs **YOLO**, user-input takeover protection, and instant **`Esc × 2`** emergency stop.
- **Reusable Workflows & Optional Persistent Memory:** Save any run as a 0-token parameterized workflow (`/save <name>`) and toggle persistent memory (`Mem: ON/OFF`) on demand.

## Supported Models

| Category | Provider Spec | Setup |
|---|---|---|
| **Claude Code CLI** | `claude-code:sonnet`, `claude-code:haiku`, `claude-code:opus` | Install &amp; sign in to `claude` CLI (no API key) |
| **Google Antigravity CLI** | `antigravity:gemini-helium-low`, `gemini-4-hydrogen-low`, `gemini-4-neon-low`, etc. | Install &amp; sign in to `agy` CLI (no API key) |
| **ChatGPT / Codex CLI** | `chatgpt:` | Install &amp; sign in to `codex` CLI (no API key) |
| **Anthropic API** | `anthropic:claude-sonnet-5-6`, `anthropic:claude-opus-5-6` | Set `ANTHROPIC_API_KEY` in **Settings > Keys** or env |
| **OpenAI API** | `openai:gpt-4.1` | Set `OPENAI_API_KEY` in **Settings > Keys** or env |
| **Gemini API** | `gemini:gemini-2.5-flash` | Set `GEMINI_API_KEY` in **Settings > Keys** or env |
| **OpenRouter** | `openrouter:<vendor>/<model>` | Set `OPENROUTER_API_KEY` in **Settings > Keys** or env |
| **DeepSeek** | `deepseek:<model>` | Set `DEEPSEEK_API_KEY` in **Settings > Keys** or env |
| **Ollama (Local)** | `ollama:qwen2.5vl:7b` (or any vision/text model) | Run Ollama locally (`http://localhost:11434/v1`) |
| **OpenAI-Compatible Local** | `openai-compatible:<model>` | llama.cpp / LM Studio / vLLM (`http://127.0.0.1:8080/v1`) |

## Model Benchmarks

Small tests with the same made-up screens for every model, run on 23 December 2026 with SkyHover 0.3.0 on one PC and one internet connection. Claude ran through Claude Code, Gemini through Antigravity. Real screens are messier and your times will differ, so read this as a rough guide.

### Speed

Six jobs on a map with 40 labelled areas, from the request to "done". Every model got all six right.

| Model | A simple click | A click it had to ask about first |
|---|---|---|
| **Claude Haiku** | **2.7 s** | 6.4 s |
| Claude Sonnet | 3.4 s | **6.1 s** |
| Claude Opus | 3.8 s | 9.2 s |
| Gemini Helium (Low) | 4.1 s | 13.8 s |
| Gemini Hydrogen (Low) | 4.2 s | 11.0 s |
| Gemini Helium (Medium) | 5.2 s | 12.3 s |
| Gemini Carbon (Low) | 6.5 s | 16.6 s |
| Gemini Neon (Low) | 10.6 s | 20.8 s |
| Gemini Orchestrator (Carbon) | 13.3 s | 43.5 s |

A simple click is the middle time of four, after one job to warm up. The other column is a single try. Hydrogen is the average of two runs.

### Spotting Mistakes (Watch)

Twelve crowded screens of a map with its table. Six had one planted mistake, such as two swapped labels or a date in 2062. Six were correct.

| Model | Mistakes found | False alarms | Price of one look |
|---|---|---|---|
| Claude Haiku | 6 of 6 | 0 of 6 | about $0.001 |
| Claude Sonnet | 6 of 6 | 0 of 6 | about $0.02 |
| Claude Opus | 6 of 6 | 0 of 6 | about $0.03 |
| Gemini Helium (Low) | 6 of 6 | 0 of 6 | not reported |
| Gemini Hydrogen (Low) | 6 of 6 | 0 of 6 | not reported |
| Gemini Neon (Low) | 6 of 6 | 0 of 6 | not reported |

Prices are list prices as Claude Code reports them. With a plan, a look counts towards your limits instead. In an earlier trial with different instructions, Haiku found 4 of 6, so results can vary.

**Which one to pick?** Any of these can do everyday requests. Haiku is the fastest and cheapest, and Sonnet is nearly as fast. These tests don't measure long or difficult jobs, which SkyHover can hand to a second, stronger model.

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
| `/watch <task>` | Show SkyHover how you do something |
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

SkyHover has no analytics or usage tracking. It connects to the AI service you picked, to Hugging Face and GitHub to download the speech and voice models, to Google's installer if you choose to set up Antigravity, and to the connectors you add. Your requests, and the screen text or screenshots needed to carry them out, go to the AI service you picked. Your voice is transcribed on your PC and the audio is not sent.

**The names of your open windows** go along with a request, together with the program and the monitor each one is on, so that the model can find the right one. A window's name can say what is in it, such as the title of a web page, a document or an email. Password programs, private browser windows and the apps you chose to skip in **Settings > Memory and privacy** are left out.

All configuration, saved workflows, optional persistent memory, logs, and optional API keys are stored only on your PC inside `%USERPROFILE%\.skyhover\` (`settings.json`, `workflows.json`, `memory.json`, `job.json`, `keys.json`, `connectors.json`, `phones.json`, `joblist.json`, `schedules.json`, `watch.json`, `usage.json`, `skyhover.log`). `keys.json` is plain text, so anyone who can open your Windows account can read it. Never share these files or attach them to an issue. With **Memory on**, your saved notes are sent to the AI service you picked with each request, and an API key is sent to the service it belongs to.

Password fields detected via Windows UI Automation are listed to the model as `[PASSWORD FIELD]`. Screenshots are not redacted, so anything visible on screen can reach the model you picked.

The screen cache is never written to disk. Its text is sent to the model you picked only when you make a request. It skips password managers, private browser windows and windows with a detected password field; add more apps to skip in **Settings > Memory and privacy**. Other private text on screen can be read, so turn it off when that matters.

**Phone control** sends the picture and sound of your PC to your paired phones, through your Tailscale network. Nothing is recorded, and password programs are covered in the picture. Other private things on screen can be seen. Turning it on puts the PC's Tailscale name in a public register of secure addresses. If you choose the phone's own speech service for its microphone, your voice may go to Google or Apple.

**Watch and power mode** send a picture of the window you are working in to the AI service you picked, without a request each time. That happens only in programs you put on the list, after something changed, and up to your daily limit. Password programs, private browser windows and windows with a detected password field are never looked at. Pictures are not kept on your PC. `usage.json` holds only numbers.

**The wake word** keeps the microphone open while it is on, and the pill shows it. What is said nearby is turned into text on your PC, and dropped right away unless it begins with SkyHover's name. After the name, the microphone listens on until nobody has spoken for 20 seconds, and what is said in that time counts as a request, so the words go to the AI service you picked.

**The phone's open microphone** works the same way until you tap it off, lock the phone, leave the page, or nobody has spoken for a minute. The sound goes to your PC only.

**Tell me when** reads the window you had in front every few seconds, on your PC only, until it is done, SkyHover is closed or 12 hours have passed. This checking uses no AI.

**Undo** keeps copies of documents you had open during a job in `.skyhover\undo`, for up to 7 days. **Connectors** run on your PC with your rights, and their keys are stored as plain text in `connectors.json`. Both can be switched off in Settings.

`skyhover.log` leaves out your requests, the agent's replies and the text it types, and keeps only their length. It does record the steps taken, including the names of apps, buttons and web addresses, so look through it before showing it to anyone. Text typed into a detected password field is saved in workflows as `{{password}}`; pass it on replay: `run workflow login password=...`. Other typed text is kept in saved workflows, because replay needs it.

## Security

Please report security problems privately. See [SECURITY.md](SECURITY.md).

## License and Credits

SkyHover is released under the [MIT License](LICENSE). The software and speech models it uses have their own licences, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Built on top of [Freefall](https://github.com/walidboulanouar/freefall) (MIT License) for command parsing, safety gating, and Windows input injection, inspired by Hover, by Mark Kashef.
