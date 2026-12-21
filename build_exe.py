"""Repeatable PyInstaller build script for standalone SkyHover.exe."""

from __future__ import annotations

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
        "--collect-all",
        "sounddevice",
        "--collect-all",
        "_sounddevice_data",
        "--collect-binaries",
        "onnxruntime",
        "--collect-data",
        "onnx_asr",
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
        "skyhover.providers.antigravity",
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

    args.append(str(ENTRYPOINT))
    print("Running:", " ".join(args))
    proc = subprocess.run(args, cwd=str(ROOT))
    if proc.returncode != 0:
        return proc.returncode

    exe = ROOT / "dist" / "SkyHover.exe"
    if exe.is_file():
        size_mb = exe.stat().st_size / (1024 * 1024)
        print(f"Built {exe} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
