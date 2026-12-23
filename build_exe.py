"""Repeatable PyInstaller build script for standalone SkyHover.exe."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
ICO = ASSETS / "skyhover.ico"
PNG = ASSETS / "skyhover_logo.png"
FREEFALL_BIN = ROOT.parent / "freefall" / "bin" / "freefall-windows.exe"
ENTRYPOINT = ROOT / "run_skyhover.py"


def build() -> int:
    if not ICO.is_file() or not PNG.is_file():
        print(f"Missing icon assets in {ASSETS}", file=sys.stderr)
        return 1

    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        "SkyHover",
        "--icon",
        str(ICO),
        "--add-data",
        f"{ICO};assets",
        "--add-data",
        f"{PNG};assets",
        "--add-data",
        f"{ASSETS / 'nvda'};assets/nvda",
        "--add-data",
        f"{ASSETS / 'smart-turn'};assets/smart-turn",
        "--add-data",
        f"{ROOT / 'src' / 'skyhover' / 'fusion'};skyhover/fusion",
        "--add-data",
        f"{ROOT / 'src' / 'skyhover' / 'warm'};skyhover/warm",
        "--add-data",
        f"{ROOT / 'src' / 'skyhover' / 'remote' / 'page'};skyhover/remote/page",
        "--collect-all",
        "sounddevice",
        "--collect-all",
        "_sounddevice_data",
        "--collect-binaries",
        "onnxruntime",
        "--collect-data",
        "onnx_asr",
        "--collect-all",
        "winrt",
        "--copy-metadata",
        "onnx-asr",
        "--copy-metadata",
        "onnxruntime",
        "--copy-metadata",
        "numpy",
        "--copy-metadata",
        "freefall",
    ]

    if FREEFALL_BIN.is_file():
        args.extend(["--add-binary", f"{FREEFALL_BIN};bin"])

    hidden_imports = [
        "skyhover.providers",
        "skyhover.selftest",
        "skyhover.providers.antigravity",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.websockets_sansio_impl",
        "uvicorn.lifespan.off",
        "skyhover.providers.claude_code",
        "freefall.providers.openai_compatible",
        "freefall.providers.gemini",
        "freefall.providers.openai_responses",
        "freefall.providers.anthropic",
        "freefall.providers.openrouter",
        "freefall.providers.deepseek",
        "freefall.providers.chatgpt",
        "freefall.providers.fake",
        "freefall.audio.local_speech",
        "freefall.act.interrupt_win",
        "freefall.capture.displays_win",
        "comtypes.stream",
        "win32clipboard",
        "win32job",
        "mcp.client.stdio",
        "mcp.client.streamable_http",
        "win32con",
        "win32com.client",
        "pythoncom",
        "pywintypes",
    ]
    for mod in hidden_imports:
        args.extend(["--hidden-import", mod])

    excludes = [
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtXml",
        "pytest",
        "tkinter",
    ]
    for mod in excludes:
        args.extend(["--exclude-module", mod])

    # Windows' description of its controls is turned into Python code on first use. A packaged app
    # cannot do that, so it is done here and packed along.
    made = subprocess.run([sys.executable, "-c", "import comtypes.client as c; c.GetModule('UIAutomationCore.dll')"], cwd=str(ROOT))
    if made.returncode != 0:
        print("Windows UI Automation could not be prepared", file=sys.stderr)
        return made.returncode
    args.extend(["--collect-submodules", "comtypes.gen"])

    args.append(str(ENTRYPOINT))
    print("Running:", " ".join(args))
    proc = subprocess.run(args, cwd=str(ROOT))
    if proc.returncode != 0:
        return proc.returncode

    exe = ROOT / "dist" / "SkyHover.exe"
    print(f"Built {exe} ({exe.stat().st_size / (1024 * 1024):.1f} MB)")
    return self_test(exe)


def self_test(exe: Path) -> int:
    """Run every check inside the packaged app. A build that fails must not be shared."""
    report = ROOT / "build" / "self-test.json"
    report.unlink(missing_ok=True)
    code = subprocess.run([str(exe), "--self-test", str(report)], timeout=300).returncode
    if not report.is_file():
        print(f"Self-test did not finish (exit code {code})", file=sys.stderr)
        return code or 1
    for name, check in json.loads(report.read_text(encoding="utf-8"))["checks"].items():
        print(f"  {'ok  ' if check['ok'] else 'FAIL'} {name}: {check['detail']} ({check['seconds']} s)")
    return code


if __name__ == "__main__":
    raise SystemExit(build())
