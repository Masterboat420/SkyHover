"""Checks that every part works from inside the packaged app: `SkyHover.exe --self-test report.json`.

Uses a throwaway profile, shows no window, records nothing and sends no input.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Callable


def _files() -> str:
    from .config import LOGO_ICO_PATH, LOGO_PNG_PATH

    assert LOGO_ICO_PATH.is_file() and LOGO_PNG_PATH.is_file()
    return "icons found"


def _interface() -> str:
    from PySide6.QtWidgets import QApplication

    from .config import SkyHoverSettings
    from .engine import SkyHoverEngine
    from .memory import MemoryStore
    from .overlay import ScreenOverlay
    from .ui import SkyHoverUI
    from .workflows import WorkflowStore

    app = QApplication.instance() or QApplication([])
    home = Path(tempfile.mkdtemp(prefix="skyhover_test_"))
    settings = SkyHoverSettings(provider="fake:demo", mode="dry-run", setup_done=True, _path=home / "s.json")
    store = WorkflowStore(home / "w.json")
    engine = SkyHoverEngine(
        settings=settings, workflows=store, memory=MemoryStore(home / "m.json"), install_hooks=False, log_path=home / "log"
    )
    ui = SkyHoverUI(
        settings=settings, workflows=store, overlay=ScreenOverlay(), engine=engine,
        enable_hotkey=False, enable_tray=False, keys_path=home / "k.json",
    )  # fmt: skip
    ui.show()
    ui.submit("scroll down")
    deadline = time.monotonic() + 8
    while ui.island.result is None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    result = ui.island.result
    engine.shutdown()
    ui.close()
    assert result == (True, ""), f"practice task ended with {result}"
    return "island, settings and a practice task"


def _screen() -> str:
    from .engine import capture_display_frame

    frame = capture_display_frame()
    assert frame.jpeg.startswith(b"\xff\xd8")
    return f"{frame.width}x{frame.height} image"


def _controls() -> str:
    from concurrent.futures import ThreadPoolExecutor

    from .screen_cache import WindowsReader

    reader = WindowsReader()
    reader.prepare()
    with ThreadPoolExecutor(1, initializer=reader.init_thread) as pool:
        pool.submit(reader.has_password_field, 0).result(20)
    assert reader._uia is not None, "Windows UI Automation did not start"
    return "UI Automation started"


def _text() -> str:
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image, ImageDraw, ImageFont

    from .screen_cache import WindowsReader

    image = Image.new("RGB", (500, 120), "white")
    ImageDraw.Draw(image).text((20, 40), "Export document", font=ImageFont.truetype("segoeui.ttf", 28), fill="black")
    reader = WindowsReader()
    reader.prepare()
    with ThreadPoolExecutor(1, initializer=reader.init_thread) as pool:
        lines = pool.submit(reader.read_lines, image).result(20)
    assert lines and lines[0][0] == "Export document", lines
    return "read a test image"


def _speech() -> str:
    from .compat import local_speech, speech_model
    from .turn_end import TurnEnd

    if TurnEnd().sure(b"\0\1" * 16000) is None:
        raise RuntimeError("the end of a request is not heard")
    speech = local_speech()
    assert speech.python_supported() and speech.runtime_available(), "speech packages are missing"
    import onnx_asr  # noqa: F401
    import onnxruntime  # noqa: F401

    if not speech.installed(speech_model()):
        return "ready; the speech model downloads on first start"
    speech._run(speech_model(), b"\0\0" * 16000, 16000)
    return "speech model loaded"


def _warm_voice() -> str:
    from . import warm_voice

    for model in ("english", "french"):
        if "@FOLDER@" not in (Path(warm_voice.__file__).resolve().parent / "warm" / f"{model}.yaml").read_text(encoding="utf-8"):
            raise RuntimeError(f"settings for {model} are missing")
    if not warm_voice.installed("en"):
        return "not downloaded yet"
    voice = warm_voice.WarmVoice("en")
    try:
        if len(voice.speak("Ready.", "anna")) < 2000:
            raise RuntimeError("it made no sound")
    finally:
        voice.close()
    return "warm voice works"


def _phone_page() -> str:
    import urllib.request

    from .remote import PhoneServer
    from .remote.devices import Devices
    from .remote.server import FILES

    server = PhoneServer(Devices(None), on_command=lambda *a: None, on_pair=lambda *a: None)
    port = server.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for path in FILES:
            if len(opener.open(f"http://127.0.0.1:{port}{path}", timeout=10).read()) < 50:
                raise RuntimeError(f"{path} is empty")
    finally:
        server.stop()
    from .phone import qr_pixmap  # noqa: F401
    from .remote.sound import Loopback  # noqa: F401

    return "page, code and sound are there"


def _routine() -> str:
    import datetime as dt

    from . import marks, schedules, startup, wake, watch

    plan = schedules.parse("every Friday at 4, make the weekly report", dt.datetime(2026, 12, 23, 10, 0))
    if plan is None or plan.words() != "every Friday at 4:00 PM" or wake.called("Hey SkyHover, scroll down") != "scroll down":
        raise RuntimeError("words about times or the name are not understood")
    if marks.picked("the second one", ["a", "b"]) != 1 or watch.switch("power mode") != ("power", True):
        raise RuntimeError("answers are not understood")
    return f"times, choices and its name are understood; starts with Windows: {'yes' if startup.is_on() else 'no'}"


def _connectors() -> str:
    from mcp import ClientSession  # noqa: F401
    from mcp.client.stdio import stdio_client  # noqa: F401
    from mcp.client.streamable_http import streamablehttp_client  # noqa: F401

    return "can be used"


def _screen_readers() -> str:
    from .screenreader import _kinds

    names = [kind.name for kind in _kinds()]
    if "NVDA" not in names:
        raise RuntimeError("the part for NVDA is missing")
    return ", ".join(names) + " supported"


def _natural_voice() -> str:
    from . import natural_voice

    if not natural_voice.installed():
        return "ready; downloads on first start"
    samples = natural_voice.NaturalVoice().speak("Ready.")
    assert len(samples) > 4000 and abs(samples).max() > 1000
    return "natural voice works"


def _microphone() -> str:
    from .voice import list_input_devices

    return f"{len(list_input_devices())} microphones listed"


def _voice_out() -> str:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    win32com.client.Dispatch("SAPI.SpVoice")
    return "Windows voice found"


def _input() -> str:
    import win32clipboard  # noqa: F401
    from freefall.act.windows import WindowsBackend

    from .compat import patch_input_hooks

    WindowsBackend()
    patch_input_hooks()
    return "mouse, keyboard and clipboard access"


def _apps() -> str:
    from .apps import installed

    found = installed.load()
    assert found, "the Start menu's app list is empty"
    return f"{len(found)} installed apps can be opened by name"


def _fusion() -> str:
    from . import fusion

    files = fusion._source_files()
    for name in ("SkyHover.py", "checker.py"):
        compile(files[name], name, "exec")
    assert fusion.problem("import os") and not fusion.problem("print(1)")
    return "connected" if fusion.connected() else "add-in ready" if fusion.available() else "Fusion not found"


def _models() -> str:
    from .config import SkyHoverSettings
    from .providers import resolve_provider

    settings = SkyHoverSettings()
    for var in ("ANTHROPIC", "OPENAI", "GEMINI", "OPENROUTER", "DEEPSEEK"):
        os.environ.setdefault(f"{var}_API_KEY", "self-test")
    specs = [spec for _label, spec in settings.model_presets] + ["deepseek:test"]
    for spec in specs:
        resolve_provider(spec, settings)
    return f"{len(specs)} models can be selected"


def _programs() -> str:
    from .providers import detect_installed_clis

    found = {name: path for name, path in detect_installed_clis().items() if path}

    async def _version(path: str) -> int:
        proc = await asyncio.create_subprocess_exec(
            path, "--version", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )  # fmt: skip
        await asyncio.wait_for(proc.communicate(), 30)
        return proc.returncode or 0

    async def _all() -> list[int]:
        return await asyncio.gather(*(_version(p) for p in found.values()))

    codes = asyncio.run(_all())
    assert not any(codes), dict(zip(found, codes))
    return "started " + ", ".join(found) if found else "none installed"


CHECKS: tuple[tuple[str, Callable[[], str]], ...] = (
    ("files", _files),
    ("interface", _interface),
    ("screenshots", _screen),
    ("reading controls", _controls),
    ("reading text", _text),
    ("speech recognition", _speech),
    ("microphones", _microphone),
    ("spoken answers", _voice_out),
    ("natural voice", _natural_voice),
    ("warm voice", _warm_voice),
    ("phone page", _phone_page),
    ("connectors", _connectors),
    ("lists and times", _routine),
    ("screen readers", _screen_readers),
    ("controlling the PC", _input),
    ("installed apps", _apps),
    ("Fusion scripts", _fusion),
    ("models", _models),
    ("Claude and other apps", _programs),
)


def run(report: Path) -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    results: dict[str, dict] = {}
    for name, check in CHECKS:
        t0 = time.perf_counter()
        try:
            results[name] = {"ok": True, "detail": check()}
        except Exception as exc:
            results[name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()}
        results[name]["seconds"] = round(time.perf_counter() - t0, 2)
    ok = all(r["ok"] for r in results.values())
    report.write_text(
        json.dumps({"ok": ok, "packaged": bool(getattr(sys, "frozen", False)), "checks": results}, indent=2), encoding="utf-8"
    )
    return 0 if ok else 1
