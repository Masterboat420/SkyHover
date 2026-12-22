"""The real entry point, started the way a user starts it: once, and then again while it runs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid

import pytest

# The real app.main(), except that speech is not loaded (it could start a 660 MB download).
CODE = """
import sys
from skyhover.voice import VoiceRecorder
VoiceRecorder.preload_async = lambda self, on_ready=None, on_progress=None: on_ready(True, "skipped")
import skyhover.ui as ui_mod
from PySide6.QtCore import QTimer
made = []
real_show = ui_mod.SkyHoverUI.show
def show(self):
    real_show(self)
    made.append(self)
    QTimer.singleShot(0, lambda: print("ready", flush=True))
ui_mod.SkyHoverUI.show = show
real_open = ui_mod.SkyHoverUI._on_reopened
def _reopened_and_quit(self):  # must not share the signal's name: Qt would connect it to itself
    real_open(self)
    print("reopened", self.island.state, flush=True)
    QTimer.singleShot(0, self.quit)
ui_mod.SkyHoverUI._on_reopened = _reopened_and_quit
import skyhover.app
sys.argv = ["skyhover"]
sys.exit(skyhover.app.main())
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows app")
def test_starts_reopens_and_quits(tmp_path):
    profile = tmp_path / ".skyhover"
    profile.mkdir()
    (profile / "settings.json").write_text(json.dumps({"provider": "fake:demo", "mode": "dry-run"}), encoding="utf-8")
    env = {
        **os.environ,
        "USERPROFILE": str(tmp_path),
        "SKYHOVER_INSTANCE": f"-{uuid.uuid4().hex}",
        "QT_QPA_PLATFORM": "offscreen",
    }
    first = subprocess.Popen([sys.executable, "-c", CODE], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = first.stdout.readline().strip()
        assert line == "ready", first.communicate(timeout=10)[1][-2000:]
        t0 = time.monotonic()
        second = subprocess.run([sys.executable, "-m", "skyhover.app"], env=env, capture_output=True, text=True, timeout=30)
        assert second.returncode == 0, second.stderr[-2000:]
        assert time.monotonic() - t0 < 20
        out, err = first.communicate(timeout=20)
        assert out.strip() == "reopened ask", err[-2000:]
        assert first.returncode == 0, err[-2000:]
        assert "Voice: skipped" in (profile / "skyhover.log").read_text(encoding="utf-8")
    finally:
        if first.poll() is None:
            first.kill()
