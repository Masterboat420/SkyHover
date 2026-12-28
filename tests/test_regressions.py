"""Regression tests for bugs that once shipped: open, Esc×2, install, Freefall drift, log privacy."""

from __future__ import annotations

import asyncio
import re
import sys
import time
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.config import SkyHoverSettings
from skyhover.engine import EngineCallbacks, SkyHoverEngine
from skyhover.memory import MemoryStore
from skyhover.privacy import redact_command, redact_message
from skyhover.workflows import WorkflowStore, missing_params, render_commands
from test_skyhover import _make_frame

ROOT = Path(__file__).resolve().parents[1]
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows hooks")


class _Run:
    """An engine with a fake input backend; nothing reaches the real desktop."""

    def __init__(self, tmp_path: Path, *, mode: str = "drive", workflow: list[str] | None = None, hooks=False, **cfg):
        self.logs: list[tuple[str, str]] = []
        cfg.setdefault("check_results", "never")  # its own tests are in test_checks.py
        self.finished: list[tuple[bool, list[str]]] = []
        self.states: list[tuple[str, str]] = []
        self.posted: list = []
        self.log_file = tmp_path / "skyhover.log"
        store = WorkflowStore(tmp_path / "wf.json")
        if workflow:
            store.save_workflow("demo", workflow)
        run = self

        class _Backend:
            def post(self, ev):
                run.posted.append(ev)

        self.memory = MemoryStore(tmp_path / "mem.json")
        self.engine = SkyHoverEngine(
            settings=SkyHoverSettings(mode=mode, provider="fake:demo", _path=tmp_path / "s.json", **cfg),
            workflows=store,
            memory=self.memory,
            callbacks=EngineCallbacks(
                on_log=lambda lvl, msg: self.logs.append((lvl, msg)),
                on_state=lambda s, d: self.states.append((s, d)),
                on_run_finished=lambda ok, cmds: self.finished.append((ok, cmds)),
            ),
            frame_provider=lambda seq: _make_frame(),
            backend_factory=_Backend,
            install_hooks=hooks,
            log_path=self.log_file,
        )

    def submit(self, task: str) -> None:
        self.engine.start()
        self.engine.submit_task(task)

    def wait(self, timeout: float = 5.0) -> tuple[bool, list[str]]:
        deadline = time.monotonic() + timeout
        while not self.finished and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.finished, f"task did not finish; logs: {self.logs}"
        return self.finished[-1]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.engine.shutdown()


class _FakeMonitor:
    """Stands in for the global keyboard hook."""

    instances: list["_FakeMonitor"] = []

    def __init__(self, killswitch, on_user_input=None, on_kill=None):
        self.killswitch, self.on_kill, self.error = killswitch, on_kill, None
        _FakeMonitor.instances.append(self)

    def start(self):
        pass

    def stop(self):
        pass

    def press_esc_twice(self):
        now = time.monotonic()
        self.killswitch.on_escape(now)
        if self.killswitch.on_escape(now + 0.1):
            self.on_kill()


@pytest.fixture
def fake_monitor(monkeypatch):
    _FakeMonitor.instances = []
    monkeypatch.setattr(engine_mod, "UserInputMonitor", _FakeMonitor)
    return _FakeMonitor


# 1. open


@pytest.mark.parametrize(
    "target, launched",
    [("paint", "mspaint.exe"), ("https://example.com/a?b=c", "https://example.com/a?b=c"), ("obsidian", "obsidian")],
)
def test_open_launches_the_target(tmp_path, monkeypatch, target, launched):
    started: list[str] = []
    monkeypatch.setattr(engine_mod.os, "startfile", started.append, raising=False)
    with _Run(tmp_path, workflow=[f'open "{target}"']) as run:
        run.submit("run workflow demo")
        assert run.wait()[0] is True
    assert started == [launched]


@pytest.mark.parametrize(
    "target", [r"\\\\host\\share\\x.exe", "evil.bat", "evil.ps1. ", "..\\\\x.exe", r"%TEMP%\\x.exe", "a/b.exe", "//h/x"]
)
def test_open_refuses_paths_and_scripts(tmp_path, monkeypatch, target):
    started: list[str] = []
    monkeypatch.setattr(engine_mod.os, "startfile", started.append, raising=False)
    with _Run(tmp_path, workflow=[f'open "{target}"']) as run:
        run.submit("run workflow demo")
        assert run.wait()[0] is False
    assert started == []


def test_failed_open_is_not_reported_as_success(tmp_path, monkeypatch):
    def _missing(target):
        raise FileNotFoundError(target)

    monkeypatch.setattr(engine_mod.os, "startfile", _missing, raising=False)
    with _Run(tmp_path, workflow=['open "nosuchapp"', "move 10 10"]) as run:
        run.submit("run workflow demo")
        assert run.wait()[0] is False
        assert run.posted == []


# 2. Esc×2


@windows_only
def test_esc_twice_stops_a_workflow_replay(tmp_path, fake_monitor):
    with _Run(tmp_path, workflow=["wait 5000", "move 10 10"], hooks=True) as run:
        run.submit("run workflow demo")
        deadline = time.monotonic() + 3
        while not any("Replaying" in m for _, m in run.logs) and time.monotonic() < deadline:
            time.sleep(0.01)
        t0 = time.monotonic()
        fake_monitor.instances[0].press_esc_twice()
        assert run.wait(2)[0] is False
        assert time.monotonic() - t0 < 1.0
        assert run.posted == []
        assert run.states[-1] == ("paused", "Esc pressed twice")


@windows_only
def test_esc_twice_stops_while_the_model_is_thinking(tmp_path, fake_monitor):
    thinking = []

    class _SlowModel:
        name, vendor, coordinate_space = "mock:slow", "mock", "pixels"

        async def stream(self, messages, **kwargs):
            thinking.append(1)
            await asyncio.sleep(30)
            yield "move 10 10\n"

    with _Run(tmp_path, hooks=True) as run, patch("skyhover.engine.resolve_provider", return_value=_SlowModel()):
        run.submit("please look at this window")
        deadline = time.monotonic() + 3
        while not thinking and time.monotonic() < deadline:
            time.sleep(0.01)
        fake_monitor.instances[0].press_esc_twice()
        assert run.wait(2)[0] is False


@windows_only
def test_esc_twice_kills_the_background_helper(tmp_path, fake_monitor, monkeypatch):
    procs = []

    class _Proc:
        def __init__(self):
            self.returncode, self.killed, self.stdout = None, False, self

        async def readline(self):
            await asyncio.sleep(30)

        async def wait(self):
            return self.returncode

        def kill(self):
            self.killed, self.returncode = True, -1

    async def _spawn(*cmd, **kwargs):
        procs.append(_Proc())
        return procs[-1]

    async def _ready(port, timeout_s):
        pass

    exe = tmp_path / "helper.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(engine_mod, "FREEFALL_WINDOWS_EXE", exe)
    monkeypatch.setattr(engine_mod, "_wait_for_port", _ready)
    with _Run(tmp_path, mode="background", hooks=True, background_app="notepad") as run:
        with patch("asyncio.create_subprocess_exec", side_effect=_spawn):
            run.submit("write a note")
            deadline = time.monotonic() + 3
            while len(procs) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            fake_monitor.instances[0].press_esc_twice()
            assert run.wait(2)[0] is False
    assert [p.killed for p in procs] == [True, True]


# 3. A clean install has everything the app imports


def test_declared_dependencies_cover_startup_imports():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    deps = " ".join(project["dependencies"]).lower()
    for name in ("numpy", "pillow", "mss", "pyside6", "comtypes", "pywin32"):
        assert name in deps
    extras = re.search(r"freefall\[([^\]]+)\]", deps)
    assert extras and {"voice", "local-stt"} <= set(extras.group(1).split(","))


# 4. Behaviour does not depend on a patched Freefall


def test_speech_model_revision_is_downloadable():
    from skyhover import compat

    model = compat.local_speech().MODELS["parakeet:v3"]
    assert model.revision == compat._PARAKEET_REVISION != compat._DEAD_PARAKEET_REVISION
    assert sum(size for _name, size, _sha in model.files.values()) == 660_024_433


@windows_only
def test_only_the_agents_own_input_is_not_a_person(monkeypatch):
    """Remote-control apps send software input too, and there a person is behind it."""
    from freefall._win32 import OUR_TAG
    from freefall.act import interrupt_win as iw
    from skyhover import compat
    from skyhover.compat import LLKHF_INJECTED, LLMHF_INJECTED, patch_input_hooks

    monkeypatch.setattr(compat, "_ours_at", {})

    patch_input_hooks()
    patch_input_hooks()
    key = iw.KBDLLHOOKSTRUCT(vkCode=0x41, flags=LLKHF_INJECTED)
    assert iw.key_event(iw.WM_KEYDOWN, key) == ("key_down", 0x41, False), "a phone or another PC"
    key.dwExtraInfo = OUR_TAG
    assert iw.key_event(iw.WM_KEYDOWN, key) == ("key_down", 0x41, True)
    key.dwExtraInfo = 0
    assert iw.key_event(iw.WM_KEYDOWN, key) == ("key_down", 0x41, True), "a key remapper repeating our own key"
    key.vkCode = 0x1B
    assert iw.key_event(iw.WM_KEYDOWN, key) == ("key_down", 0x1B, False), "Esc from anywhere stops the agent"
    key.vkCode, key.flags = 0x41, 0
    assert iw.key_event(iw.WM_KEYDOWN, key) == ("key_down", 0x41, False)
    assert iw.key_event(iw.WM_KEYUP, key) is None
    assert iw.mouse_event(iw.WM_LBUTTONDOWN, iw.MSLLHOOKSTRUCT(flags=LLMHF_INJECTED)) == ("mouse_down", False)
    assert iw.mouse_event(iw.WM_LBUTTONDOWN, iw.MSLLHOOKSTRUCT(flags=LLMHF_INJECTED, dwExtraInfo=OUR_TAG)) == ("mouse_down", True)
    assert iw.mouse_event(iw.WM_LBUTTONDOWN, iw.MSLLHOOKSTRUCT(flags=0)) == ("mouse_down", False)


# 5. Typed text stays out of files


@pytest.mark.parametrize("mode", ["drive", "dry-run"])
def test_log_file_never_contains_typed_text(tmp_path, mode):
    lines = ['type "{{pw}}"', 'say "typed hunter2"', 'note "hunter2"']
    with _Run(tmp_path, mode=mode, workflow=lines) as run, patch.object(
        engine_mod, "focused_is_password", return_value=False
    ):
        run.submit("run workflow demo pw=hunter2")
        assert run.wait()[0] is True
        run.finished.clear()
        run.submit("type hunter2")
        run.wait()
    written = run.log_file.read_text(encoding="utf-8")
    assert "hunter2" not in written
    assert "text hidden" in written


def test_rejected_and_denied_text_is_not_logged(tmp_path):
    with _Run(tmp_path, workflow=['type "hunter2', 'type "sudo hunter2"']) as run:
        run.submit("run workflow demo")
        assert run.wait()[0] is False
        assert run.posted == []
    assert "hunter2" not in run.log_file.read_text(encoding="utf-8")


def test_password_becomes_a_workflow_parameter(tmp_path):
    with _Run(tmp_path, workflow=['type "{{pw}}\\n"'], persistent_memory=True, safety_mode="yolo") as run:
        with patch.object(engine_mod, "focused_is_password", return_value=True):
            run.submit("run workflow demo pw=hunter2")
            ok, recorded = run.wait()
    assert ok is True
    assert run.posted, "the real password must still be typed"
    assert recorded == ['type "{{password}}\\n"']
    assert run.memory.list_entries() == []


def test_missing_parameter_stops_before_typing(tmp_path):
    with _Run(tmp_path, workflow=["move 10 10", 'type "{{city}}"']) as run:
        run.submit("run workflow demo")
        assert run.wait()[0] is False
        assert run.posted == []
        assert any("city=" in m for _, m in run.logs)


def test_parameter_values_survive_intact(tmp_path):
    from freefall.commands import parse_line

    store = WorkflowStore(tmp_path / "wf.json")
    wf = store.save_workflow("Login", ['type "{{Password}}"'])
    assert missing_params(wf, {"password": "x"}) == []
    for value in ("abc!", 'a"b\\c', "p.w."):
        matched = store.match_voice_trigger_with_params(f"run workflow login password={value}")
        assert matched is not None and matched[1] == {"password": value}
        assert parse_line(render_commands(*matched)[0]).args["text"] == value
    matched = store.match_voice_trigger_with_params('Run workflow login password="two words"')
    assert matched is not None and matched[1] == {"password": "two words"}
    assert store.match_voice_trigger("Run workflow login.") is not None


def test_redaction_patterns():
    assert redact_command("type hello world") == "type [text hidden]"
    assert redact_command('1. type #4 "x"') == "1. type #4 [text hidden]"
    assert redact_command("click 1 2") == "click 1 2"
    assert redact_message('ran type "a \\" b" then click 1 2') == "ran type [text hidden] then click 1 2"


# Speed: the warm session, the screenshot and the voice pause


class _CliProc:
    """A stream-json CLI. Each prompt is answered with `done` at once and a result after `delay`."""

    def __init__(self, delta, result, delay):
        self.lines: asyncio.Queue = asyncio.Queue()
        self.delta, self.result, self.delay = delta, result, delay
        self.returncode = None
        self.stdin = self.stdout = self
        self.stderr = None

    def write(self, data):
        self.lines.put_nowait(self.delta)
        asyncio.get_running_loop().call_later(self.delay, self.lines.put_nowait, self.result)

    async def drain(self):
        pass

    async def readline(self):
        return await self.lines.get()

    def is_closing(self):
        return False

    def close(self):
        self.returncode = 0

    async def wait(self):
        return self.returncode

    def kill(self):
        self.returncode = -1


def _cli(kind):
    import json

    def line(obj):
        return json.dumps(obj).encode() + b"\n"

    if kind == "agy":
        from skyhover.providers import antigravity as mod

        delta = {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": 'done "ok"\n'}}
        return mod, mod.AntigravityProvider("m", agy_bin="x"), line(delta), line({"event": "result", "result": {}})
    from skyhover.providers import claude_code as mod

    event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": 'done "ok"\n'}}
    delta = {"type": "stream_event", "event": event}
    return mod, mod.ClaudeCodeProvider("m", claude_bin="x"), line(delta), line({"type": "result", "result": ""})


@pytest.mark.parametrize("kind", ["agy", "claude"])
@pytest.mark.parametrize("keep, delay, spawned", [(True, 0.05, 1), (False, 0.05, 2), (True, 60, 2)])
def test_session_survives_done(kind, keep, delay, spawned, monkeypatch):
    from skyhover.providers import _drain

    monkeypatch.setattr(_drain, "SETTLE_TIMEOUT_S", 0.3)
    mod, provider, delta, result = _cli(kind)
    procs = []

    async def _spawn(*cmd, **kwargs):
        procs.append(_CliProc(delta, result, delay))
        return procs[-1]

    async def _task():
        from freefall.providers.base import Message

        gen = provider.stream([Message("system", "g"), Message("user", "u")])
        chunk = await gen.__anext__()
        provider.keep_warm = keep
        await gen.aclose()
        return chunk

    async def _go():
        mod._WARM_SESSIONS.clear()
        with patch("asyncio.create_subprocess_exec", side_effect=_spawn):
            assert await _task() == 'done "ok"\n'
            assert await _task() == 'done "ok"\n'  # never a leftover from the first turn
        await mod.reset_warm_sessions()
        assert len([t for t in asyncio.all_tasks() if t is not asyncio.current_task()]) == 0

    asyncio.run(_go())
    assert len(procs) == spawned
    assert all(p.returncode is not None for p in procs)


@pytest.mark.parametrize("reply, kept", [('done "ok"\n', True), ("open \"evil.bat\"\nmove 1 1\n", False)])
def test_engine_keeps_the_session_only_after_success(tmp_path, reply, kept):
    class _Model:
        name, vendor, coordinate_space, keep_warm = "mock:m", "mock", "pixels", False

        async def stream(self, messages, **kwargs):
            yield reply

    model = _Model()
    with _Run(tmp_path) as run, patch("skyhover.engine.resolve_provider", return_value=model):
        run.submit("please look at this window")
        run.wait()
    assert model.keep_warm is kept


def test_screen_is_grabbed_only_when_the_image_is_used(monkeypatch):
    from PIL import Image

    from freefall.types import DisplayGeometry

    grabs = []

    def _grab(display):
        grabs.append(1)
        return Image.new("RGB", (1920, 1080))

    monkeypatch.setattr(engine_mod, "list_displays", lambda: [DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0, True)])
    monkeypatch.setattr(engine_mod, "_grab_display_image", _grab)
    frame = engine_mod.capture_display_frame(display_mode="1")
    assert (frame.width, frame.height, grabs) == (1280, 720, [])
    assert frame.b64() and frame.jpeg.startswith(b"\xff\xd8")
    assert grabs == [1]


def test_old_default_voice_pause_is_shortened(tmp_path):
    path = tmp_path / "settings.json"
    for saved, expected in ((1100, 700), (1500, 1500)):
        path.write_text(f'{{"vad_silence_ms": {saved}}}', encoding="utf-8")
        assert SkyHoverSettings.load(path).vad_silence_ms == expected


def test_claude_reply_ends_without_waiting_for_the_cli_summary():
    import json

    from freefall.providers.base import Message
    from skyhover.providers import claude_code as mod

    def line(obj):
        return json.dumps(obj).encode() + b"\n"

    def event(**ev):
        return line({"type": "stream_event", "event": ev})

    reply = b"".join(
        [
            event(type="content_block_delta", delta={"type": "text_delta", "text": 'click 1 2\ndone "ok"'}),
            event(type="message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 9}),
            event(type="message_stop"),
        ]
    ).splitlines(keepends=True)
    procs, commands = [], []

    class _Proc(_CliProc):
        def write(self, data):
            for item in reply:
                self.lines.put_nowait(item)
            asyncio.get_running_loop().call_later(self.delay, self.lines.put_nowait, self.result)

    async def _spawn(*cmd, **kwargs):
        commands.append(cmd)
        procs.append(_Proc(None, line({"type": "result", "result": "stale"}), 0.4))
        return procs[-1]

    async def _go():
        mod._WARM_SESSIONS.clear()
        with patch("asyncio.create_subprocess_exec", side_effect=_spawn):
            for turn in (1, 2):
                provider = mod.ClaudeCodeProvider("m", claude_bin="x")
                text, t0 = "", None
                async for chunk in provider.stream([Message("user", "u")]):
                    t0 = t0 or time.monotonic()
                    text += chunk
                assert text == 'click 1 2\ndone "ok"'  # the unterminated last line is not lost
                assert time.monotonic() - t0 < 0.2
                assert provider.timing.output_tokens == 9
                assert mod.get_session_status("m", "x")[0] == turn
        await mod.reset_warm_sessions()

    asyncio.run(_go())
    assert len(procs) == 1
    assert '{"disableAllHooks": true}' in commands[0]


def test_speech_runtime_check_runs(monkeypatch):
    """It once raised "cannot access local variable 'importlib'", which broke all voice input."""
    import importlib.metadata

    from skyhover import compat

    speech = compat.local_speech()
    assert speech.runtime_available() is True
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert speech.runtime_available() is True
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    def _missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "distribution", _missing)
    assert speech.runtime_available() is False


def test_background_mode_output_stays_out_of_the_log_file(tmp_path, monkeypatch):
    """Freefall's own program prints what it does, which can repeat the request or typed text."""
    run = _Run(tmp_path, mode="background", background_app="notepad")
    exe = tmp_path / "freefall-windows.exe"
    exe.write_bytes(b"")

    class _Out:
        lines = [b"type my secret diary\n", b""]

        async def readline(self):
            return self.lines.pop(0)

    class _Proc:
        returncode = 0
        stdout = _Out()

        async def wait(self):
            return 0

    async def started(*_args, **_kwargs):
        return _Proc()

    async def ready(*_args, **_kwargs):
        return None

    monkeypatch.setattr(engine_mod, "FREEFALL_WINDOWS_EXE", exe)
    monkeypatch.setattr(engine_mod, "_wait_for_port", ready)
    monkeypatch.setattr(engine_mod.asyncio, "create_subprocess_exec", started)
    assert asyncio.run(run.engine._run_background_mode("write in my diary"))
    assert ("act", "type my secret diary") in run.logs, "still shown on screen"
    assert "secret diary" not in run.log_file.read_text(encoding="utf-8")
