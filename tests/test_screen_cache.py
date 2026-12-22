"""Screen cache: what it reads, what it refuses to read, and how requests use it."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from unittest.mock import patch

import pytest
from PIL import Image

from freefall.act.mapping import Mapping
from freefall.providers.base import Message
from skyhover.config import SkyHoverSettings
from skyhover.providers.antigravity import _has_uia_elements
from skyhover.providers.claude_code import _build_content_blocks
from skyhover.screen_cache import (
    DEFAULT_BLOCKED_APPS,
    TEXT_MARKER,
    OcrUnavailable,
    Screen,
    ScreenCache,
    TextLine,
    format_text_block,
    is_blocked,
)
from test_regressions import _Run
from test_skyhover import _make_frame


class _Reader:
    """A fake desktop with one active window."""

    def __init__(self, texts=("a", "b", "c", "d", "e", "f"), app="editor.exe", title="Doc"):
        self.show(texts, app, title)
        self.reads, self.is_busy, self.password, self.covered = 0, False, False, set()
        self.on_read = lambda: None
        self.threads: set[str] = set()

    def show(self, texts, app="editor.exe", title="Doc", hwnd=7):
        self.texts, self.app, self.title, self.hwnd = list(texts), app, title, hwnd

    def prepare(self):
        pass

    def init_thread(self):
        pass

    def busy(self):
        return self.is_busy

    def active_window(self, exclude):
        self.threads.add(threading.current_thread().name)
        return self.hwnd, self.app, self.title

    def has_password_field(self, hwnd):
        return self.password

    def grab(self, hwnd):
        shade = sum(map(ord, "".join(self.texts))) % 256
        return Image.new("RGB", (200, 100), (shade, shade, shade)), 10, 20

    def read_lines(self, image):
        self.reads += 1
        self.on_read()
        return [(text, 50.0, 10.0 * i) for i, text in enumerate(self.texts)]

    def belongs_to(self, hwnd, x, y):
        return y not in self.covered


@pytest.fixture
def desk():
    reader = _Reader()
    cache = ScreenCache(reader=reader)
    with patch("skyhover.screen_cache.INTERVAL_S", 60):  # only explicit reads
        cache.start()
        yield reader, cache
        cache.stop()


def _read(cache):
    return cache.refresh().result(2)


def test_reads_once_and_again_only_after_a_change(desk):
    reader, cache = desk
    screen = _read(cache)
    assert [(line.text, line.x, line.y) for line in screen.lines][:2] == [("a", 60.0, 20.0), ("b", 60.0, 30.0)]
    assert _read(cache) is screen and reader.reads == 1
    reader.show(["changed"])
    assert _read(cache).lines[0].text == "changed" and reader.reads == 2
    assert all(name.startswith("skyhover-screen-cache") for name in reader.threads)


@pytest.mark.parametrize("app, title", [("Bitwarden.exe", "Vault"), ("chrome.exe", "Bank - Incognito"), ("msedge.exe", "x [InPrivate]")])
def test_blocked_windows_are_never_read(desk, app, title):
    reader, cache = desk
    reader.show(["secret"], app, title)
    assert _read(cache) is None
    assert reader.reads == 0 and cache.history_block() == "" and cache.last_app == ""


def test_password_windows_are_never_kept(desk):
    reader, cache = desk
    reader.password = True
    assert _read(cache) is None and reader.reads == 0
    reader.password = False
    reader.on_read = lambda: setattr(reader, "password", True)  # appears while reading
    assert _read(cache) is None
    assert not cache._screens and cache._last is None


def test_text_is_dropped_if_the_window_changes_while_reading(desk):
    reader, cache = desk
    reader.on_read = lambda: setattr(reader, "hwnd", 99)
    assert _read(cache) is None and not cache._screens


def test_text_of_windows_on_top_is_dropped(desk):
    reader, cache = desk
    reader.covered = {20.0}
    assert "a" not in [line.text for line in _read(cache).lines]


def test_stopping_during_a_read_keeps_nothing(desk):
    reader, cache = desk
    reader.on_read = cache.stop
    cache.refresh().exception(2)
    assert not cache._screens and cache._last is None and cache.refresh() is None


def test_no_picture_is_kept(desk):
    _reader, cache = desk
    _read(cache)
    kept = [v for v in cache._last if isinstance(v, Image.Image)]
    assert [im.size for im in kept] == [(96, 60)]


def test_history_describes_earlier_screens(desk):
    reader, cache = desk
    _read(cache)
    reader.show(["Export failed: disk full"], title="Error", hwnd=8)
    _read(cache)
    for i in range(20):
        reader.show([f"page {i}"], title=f"T{i}")
        _read(cache)
    block = cache.history_block()
    assert block.count("\n- ") == 9 and "T18" in block and "T19" not in block  # the current one is sent in full
    cache.clear()
    assert cache.history_block() == ""


def test_small_changes_do_not_fill_the_history(desk):
    reader, cache = desk
    for i in range(5):
        reader.show(["a", "b", "c", "d", "e", f"clock {i}"])
        _read(cache)
    assert len(cache._screens) == 1


def _wait(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def test_watcher_pauses_when_busy_or_a_task_runs():
    reader, running = _Reader(), [True]
    reader.is_busy = True
    with patch("skyhover.screen_cache.INTERVAL_S", 0.02), patch("skyhover.screen_cache.IDLE_INTERVAL_S", 0.02):
        cache = ScreenCache(reader=reader, engine_running=lambda: running[0])
        cache.start()
        time.sleep(0.15)
        assert reader.reads == 0
        running[0] = False
        time.sleep(0.15)
        assert reader.reads == 0
        reader.is_busy = False
        assert _wait(lambda: reader.reads == 1)
        cache.stop()


def test_missing_ocr_stops_the_cache_and_says_why():
    reader, reasons = _Reader(), []

    def _fail():
        raise OcrUnavailable("no language")

    reader.on_read = _fail
    with patch("skyhover.screen_cache.INTERVAL_S", 0.02):
        cache = ScreenCache(reader=reader, on_unavailable=reasons.append)
        cache.start()
        assert _wait(lambda: reasons == ["no language"])
        assert not cache.is_running


def test_blocked_names():
    assert is_blocked("KeePassXC.exe", "", DEFAULT_BLOCKED_APPS)
    assert is_blocked("game.exe", "", ["Game"])
    assert not is_blocked("notepad.exe", "notes", ["", " "])


def test_only_enough_text_replaces_the_screenshot():
    frame = _make_frame()
    mapping = Mapping.for_frame(frame)

    def block(n, **kw):
        lines = [TextLine(f"line {i}", 10, 10 + i) for i in range(n)] + [TextLine("off screen", 9999, 5)]
        return format_text_block(Screen(1, "a", "t", lines), mapping, **kw)

    assert block(5).startswith(TEXT_MARKER) and '"line 0" (10, 10)' in block(5) and "off screen" not in block(5)
    assert not _has_uia_elements([Message("user", block(4))])
    assert not _has_uia_elements([Message("user", block(5, known=["Line 0"]))])
    blocks, used_image = _build_content_blocks([Message("user", block(5))], frame, include_system=False)
    assert used_image is False and "reply with only: look" in blocks[0]["text"]
    assert len(block(500)) < 2500


class _Model:
    name, vendor, coordinate_space, keep_warm = "mock:m", "mock", "pixels", False

    def __init__(self, *replies):
        self.replies, self.prompts, self.forced = list(replies), [], []

    async def stream(self, messages, force_vision=False, **kwargs):
        self.prompts.append(messages[-1].content)
        self.forced.append(force_vision)
        yield self.replies.pop(0)


def _ask(tmp_path, model, **cfg):
    with _Run(tmp_path, **cfg) as run:
        reader = _Reader(["Invoice", "Total", "Tax", "Export", "Print", "Close"])
        run.engine.screen_cache._reader = reader
        with patch("skyhover.engine.resolve_provider", return_value=model), patch(
            "skyhover.engine.is_warm_cli_provider", return_value=True
        ), patch("skyhover.engine.extract_foreground_uia", side_effect=OSError):
            run.submit("please export this invoice")
            result = run.wait()
        return run, reader, result


def test_request_carries_the_screen_text_but_the_log_does_not(tmp_path):
    model = _Model('done "ok"\n')
    run, reader, (ok, _cmds) = _ask(tmp_path, model, screen_cache=True)
    assert ok and TEXT_MARKER in model.prompts[0] and '"Export"' in model.prompts[0]
    assert "Export" not in run.log_file.read_text(encoding="utf-8")


def test_cache_is_off_by_default(tmp_path):
    assert SkyHoverSettings().screen_cache is False
    model = _Model('done "ok"\n')
    _run, reader, (ok, _cmds) = _ask(tmp_path, model)
    assert ok and reader.reads == 0 and TEXT_MARKER not in model.prompts[0]


@pytest.mark.parametrize("mode", ["drive", "dry-run"])
def test_model_can_ask_for_a_screenshot(tmp_path, mode):
    model = _Model("look\n", 'done "ok"\n')
    _run, _reader, (ok, _cmds) = _ask(tmp_path, model, mode=mode, screen_cache=True, max_turns=1)
    assert ok and model.forced == [False, True]
    assert TEXT_MARKER not in model.prompts[1]


def test_asking_twice_does_not_loop(tmp_path):
    model = _Model("look\n", "look\n")
    _run, _reader, (ok, _cmds) = _ask(tmp_path, model, screen_cache=True, max_turns=1)
    assert not ok and len(model.forced) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR")
def test_real_text_recognition_in_a_fresh_process():
    """In a new process nothing has loaded COM yet, which once broke the worker thread."""
    code = """
from PIL import Image, ImageDraw, ImageFont
import skyhover.screen_cache as sc
im = Image.new("RGB", (500, 120), "white")
ImageDraw.Draw(im).text((20, 40), "Export document", font=ImageFont.truetype("segoeui.ttf", 28), fill="black")
cache = sc.ScreenCache()
sc.INTERVAL_S = 60
cache.start()
try:
    lines = cache._pool.submit(cache._reader.read_lines, im).result(20)
    text, x, y = lines[0]
    print(text, 60 < x < 200 and 30 < y < 90)
except sc.OcrUnavailable:
    print("NO OCR")
cache.stop()
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=40)
    if "NO OCR" in out.stdout:
        pytest.skip("no Windows OCR language installed")
    assert out.stdout.strip() == "Export document True", out.stderr
