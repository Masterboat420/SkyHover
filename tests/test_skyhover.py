"""Unit, engine, workflow, Antigravity provider, and offscreen UI tests for SkyHover."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from freefall.providers.antigravity import AntigravityProvider, _FenceStripper, strip_code_fences
from freefall.providers.base import Message
from freefall.types import DisplayGeometry, Frame

from skyhover.config import DEFAULT_MODEL_PRESETS, SkyHoverSettings, build_freefall_config
from skyhover.engine import EngineCallbacks, OverlayShape, SkyHoverEngine, _normalize_command_line
from skyhover.memory import MemoryStore
from skyhover.uia import format_elements
from skyhover.voice import _VADState, _to_int16_bytes, diagnose_recording, list_input_devices
from skyhover.workflows import WorkflowStore, render_commands


def _make_frame(width: int = 400, height: int = 200) -> Frame:
    im = Image.new("RGB", (width, height), (24, 30, 44))
    d = ImageDraw.Draw(im)
    d.rectangle([140, 75, 260, 125], fill=(60, 150, 240))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    disp = DisplayGeometry(1, 0.0, 0.0, float(width), float(height), 1.0, True)
    return Frame(seq=1, t=time.monotonic(), width=width, height=height, jpeg=buf.getvalue(), display=disp)


def test_fence_stripping():
    raw = "```text\nclick 100 200\ndone \"ok\"\n```\n"
    assert strip_code_fences(raw) == 'click 100 200\ndone "ok"\n'

    stripper = _FenceStripper()
    out = stripper.push("```cmd\nclick ") + stripper.push("50 60\n```") + stripper.flush()
    assert out == "click 50 60\n"


def test_antigravity_provider_streams_and_cleans_tempdir():
    lines = [
        json.dumps({"event": "init", "conversation_id": "abc"}).encode() + b"\n",
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "```\nclick 200 100\n"}}).encode() + b"\n",
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "```\n"}}).encode() + b"\n",
        json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "click 200 100\n", "usage": {"input_tokens": 100, "output_tokens": 12}}}).encode() + b"\n",
        b"",
    ]

    class _FakeStdout:
        def __init__(self, items):
            self._items = list(items)

        async def readline(self):
            return self._items.pop(0) if self._items else b""

    class _FakeStderr:
        async def read(self):
            return b""

    class _FakeProc:
        def __init__(self, cwd):
            self.cwd = Path(cwd)
            self.stdout = _FakeStdout(lines)
            self.stderr = _FakeStderr()
            self.returncode = 0

        async def wait(self):
            return 0

        def kill(self):
            pass

    captured_cwd: list[Path] = []

    async def _fake_exec(*cmd, **kwargs):
        cwd = Path(kwargs["cwd"])
        captured_cwd.append(cwd)
        assert (cwd / "screen.jpg").is_file()
        assert (cwd / "settings.json").is_file()
        return _FakeProc(cwd)

    async def _run():
        p = AntigravityProvider("gemini-4-hydrogen-low", agy_bin="agy.exe", use_persistent=False)
        with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
            chunks = [c async for c in p.stream([Message("user", "click")], images=[_make_frame()])]
        assert "".join(chunks).strip() == "click 200 100"
        assert p.timing.input_tokens == 100
        assert p.timing.output_tokens == 12
        assert captured_cwd and not captured_cwd[0].exists()

    asyncio.run(_run())


def test_antigravity_warm_session_reuses_process():
    import freefall.providers.antigravity as agy_mod

    turn_replies = [
        [
            json.dumps({"event": "init", "conversation_id": "s1"}).encode() + b"\n",
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "click 10 20\n"}}).encode() + b"\n",
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "click 10 20\n", "usage": {"input_tokens": 50, "output_tokens": 5}}}).encode() + b"\n",
        ],
        [
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "click 30 40\n"}}).encode() + b"\n",
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "click 30 40\n", "usage": {"input_tokens": 60, "output_tokens": 5}}}).encode() + b"\n",
        ],
    ]

    class _FakeStdin:
        def __init__(self):
            self.written = []
            self._closed = False

        def write(self, data: bytes):
            self.written.append(data)

        async def drain(self):
            pass

        def is_closing(self):
            return self._closed

        def close(self):
            self._closed = True

    class _FakeStdout:
        def __init__(self, stdin):
            self._stdin = stdin
            self._queue: list[bytes] = []

        async def readline(self):
            if not self._queue and turn_replies:
                self._queue.extend(turn_replies.pop(0))
            return self._queue.pop(0) if self._queue else b""

    class _FakeProc:
        def __init__(self):
            self.stdin = _FakeStdin()
            self.stdout = _FakeStdout(self.stdin)
            self.stderr = None
            self.returncode = None

        async def wait(self):
            self.returncode = 0
            return 0

        def kill(self):
            self.returncode = -1

    spawn_count = 0

    async def _fake_exec(*cmd, **kwargs):
        nonlocal spawn_count
        spawn_count += 1
        return _FakeProc()

    async def _run():
        agy_mod._WARM_SESSIONS.clear()
        p = AntigravityProvider("gemini-4-hydrogen-low", agy_bin="fake_agy.exe", use_persistent=True)
        with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
            uia_msg = Message("user", 'Clickable UI elements (screenshot px):\n- [Button] "OK" (10, 20)')
            c1 = [c async for c in p.stream([uia_msg], images=[_make_frame()])]
            c2 = [c async for c in p.stream([uia_msg], images=[_make_frame()])]
            assert "".join(c1).strip() == "click 10 20"
            assert "".join(c2).strip() == "click 30 40"
            assert p.used_vision is False
            assert spawn_count == 1
        sess = agy_mod._WARM_SESSIONS.get(("fake_agy.exe", "gemini-4-hydrogen-low"))
        if sess is not None:
            await sess.close()
            sess.cleanup_sync()
        agy_mod._WARM_SESSIONS.clear()

    asyncio.run(_run())


def test_uia_format_redacts_password_fields():
    snap = format_elements(
        process_name="chrome.exe",
        window_title="Sign in",
        window_rect=(0, 0, 1280, 720),
        raw_items=[
            ("Edit", "Email", 400, 200, False),
            ("Edit", "super_secret_pw", 400, 260, True),
            ("Button", "Next", 400, 320, False),
        ],
    )
    txt = snap.format_prompt_block()
    assert "super_secret_pw" not in txt
    assert "[PASSWORD FIELD]" in txt
    assert 'Clickable UI elements (screenshot px):' in txt
    assert '[Button] "Next" (400, 320)' in txt


def test_voice_float_conversion_and_bt_diagnosis():
    import numpy as np

    pcm, peak = _to_int16_bytes([np.array([[0.5], [-0.5]], dtype=np.float32)], is_float=True)
    assert len(pcm) == 4
    assert peak >= 16000

    msg = diagnose_recording("Headset (Pixel Buds Pro 2)", frames_received=0, peak_level=0)
    assert msg is not None and "Bluetooth Hands-Free/HFP" in msg
    assert diagnose_recording("USB Mic", frames_received=0, peak_level=0) is not None
    assert diagnose_recording("USB Mic", frames_received=16000, peak_level=5000) is None
    assert isinstance(list_input_devices(), list)


def test_workflow_store_crud_and_voice_match(tmp_path: Path):
    store = WorkflowStore(tmp_path / "workflows.json")
    wf = store.save_workflow("Open Gmail", ['open "https://mail.google.com"', 'done "opened"'], mode="drive")
    assert wf.name == "Open Gmail"
    assert len(store.list_workflows()) == 1
    assert store.match_voice_trigger("run workflow open gmail") is not None
    assert store.match_voice_trigger("replay Open Gmail!") is not None
    assert store.match_voice_trigger("Open Gmail") is not None
    assert store.match_voice_trigger("something unrelated") is None
    assert store.delete_workflow("open gmail") is True
    assert store.list_workflows() == []


def test_settings_roundtrip_and_freefall_config(tmp_path: Path):
    path = tmp_path / "settings.json"
    s = SkyHoverSettings(provider="antigravity:gemini-4-carbon-low", mode="guide", safety_mode="yolo", speak_replies=True)
    s.save(path)
    loaded = SkyHoverSettings.load(path)
    assert loaded.provider == "antigravity:gemini-4-carbon-low"
    assert loaded.mode == "guide"
    assert loaded.safety_mode == "yolo"
    assert loaded.speak_replies is True

    ff_cfg = build_freefall_config(loaded)
    assert ff_cfg.confirmations is False
    assert ff_cfg.base_urls["openai-compatible"] == "http://127.0.0.1:8080/v1"


def test_engine_instant_and_workflow_replay(tmp_path: Path):
    store = WorkflowStore(tmp_path / "workflows.json")
    store.save_workflow("Scroll Check", ["scroll 200 100 0 240", 'done "scrolled"'], mode="dry-run")

    settings = SkyHoverSettings(provider="fake:demo", mode="dry-run", safety_mode="safety")
    logs: list[tuple[str, str]] = []
    finished: list[tuple[bool, list[str]]] = []
    done_ev = []

    engine = SkyHoverEngine(
        settings=settings,
        workflows=store,
        callbacks=EngineCallbacks(
            on_log=lambda lvl, msg: logs.append((lvl, msg)),
            on_run_finished=lambda ok, cmds: (finished.append((ok, cmds)), done_ev.append(1)),
        ),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    engine.start()
    try:
        engine.submit_task("scroll down")
        deadline = time.time() + 5
        while not done_ev and time.time() < deadline:
            time.sleep(0.05)
        assert finished and finished[-1][0] is True
        assert any("Instant command" in m for _, m in logs)

        done_ev.clear()
        engine.submit_task("replay Scroll Check")
        deadline = time.time() + 5
        while not done_ev and time.time() < deadline:
            time.sleep(0.05)
        assert finished[-1][0] is True
        assert any("Replaying workflow 'Scroll Check'" in m for _, m in logs)
    finally:
        engine.shutdown()


def test_engine_approval_callback_drive_mode(tmp_path: Path):
    store = WorkflowStore(tmp_path / "workflows.json")
    posted: list = []

    class _FakeBackend:
        def post(self, ev):
            posted.append(ev)

    settings = SkyHoverSettings(provider="fake:demo", mode="drive", safety_mode="safety")
    store.save_workflow("Risky Close", ["press ctrl+w"], mode="drive")
    approvals: list[str] = []
    done_ev = []
    finished: list[tuple[bool, list[str]]] = []

    async def _deny(cmd_text: str, reason: str) -> bool:
        approvals.append(cmd_text)
        return False

    engine = SkyHoverEngine(
        settings=settings,
        workflows=store,
        callbacks=EngineCallbacks(
            on_approval=_deny,
            on_run_finished=lambda ok, cmds: (finished.append((ok, cmds)), done_ev.append(1)),
        ),
        frame_provider=lambda seq: _make_frame(),
        backend_factory=_FakeBackend,
        install_hooks=False,
    )
    engine.start()
    try:
        engine.submit_task("run workflow Risky Close")
        deadline = time.time() + 5
        while not done_ev and time.time() < deadline:
            time.sleep(0.05)
        assert approvals, "Expected SafetyGate to invoke approval callback for ctrl+w"
        assert posted == [], "Denied action must not inject OS input"
        assert finished and finished[-1][0] is False
    finally:
        engine.shutdown()


def test_normalize_command_lines():
    from freefall.commands import Command, LineParser

    assert _normalize_command_line("scroll 512 300 down 4") == "scroll 512 300 0 480"
    assert _normalize_command_line("scroll 512 300 up 2") == "scroll 512 300 0 -240"
    assert _normalize_command_line("click(520, 54)") == "click 520 54"
    assert _normalize_command_line("move(640, 704)") == "move 640 704"

    p = LineParser(width=1024, height=576, space="pixels")
    parsed = p.feed(_normalize_command_line("scroll 512 300 down 4") + "\n")
    assert len(parsed) == 1 and isinstance(parsed[0], Command)
    assert parsed[0].verb == "scroll" and parsed[0].args["dy"] == 480


def test_warmup_still_sends_system_grammar_once():
    import freefall.providers.antigravity as agy_mod

    sent_prompts: list[str] = []
    turn_replies = [
        [json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK"}}).encode() + b"\n"],
        [
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "scroll 512 300 0 360\n"}}).encode() + b"\n",
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "scroll 512 300 0 360\n"}}).encode() + b"\n",
        ],
        [
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "scroll 512 300 0 360\n"}}).encode() + b"\n",
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "scroll 512 300 0 360\n"}}).encode() + b"\n",
        ],
    ]

    class _FakeStdin:
        def write(self, data: bytes):
            sent_prompts.append(json.loads(data.decode())["message"]["content"])

        async def drain(self):
            pass

        def is_closing(self):
            return False

        def close(self):
            pass

    class _FakeStdout:
        def __init__(self):
            self._queue: list[bytes] = []

        async def readline(self):
            if not self._queue and turn_replies:
                self._queue.extend(turn_replies.pop(0))
            return self._queue.pop(0) if self._queue else b""

    class _FakeProc:
        def __init__(self):
            self.stdin = _FakeStdin()
            self.stdout = _FakeStdout()
            self.stderr = None
            self.returncode = None

        async def wait(self):
            self.returncode = 0
            return 0

        def kill(self):
            self.returncode = -1

    async def _fake_exec(*cmd, **kwargs):
        return _FakeProc()

    async def _run():
        agy_mod._WARM_SESSIONS.clear()
        p = AntigravityProvider("gemini-helium-medium", agy_bin="fake_agy.exe", use_persistent=True)
        with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
            await p.warm_up()
            msgs = [Message("system", "GRAMMAR: scroll X Y DX DY"), Message("user", "scroll down")]
            _ = [c async for c in p.stream(msgs, images=[_make_frame()])]
            _ = [c async for c in p.stream(msgs, images=[_make_frame()])]
        assert len(sent_prompts) == 3
        assert "scroll X Y DX DY" in sent_prompts[0]  # warm-up seed includes grammar
        assert "[SYSTEM]" in sent_prompts[1]  # first real turn STILL sends full [SYSTEM]
        assert "[SYSTEM]" not in sent_prompts[2]  # subsequent turn skips repeating it
        sess = agy_mod._WARM_SESSIONS.get(("fake_agy.exe", "gemini-helium-medium"))
        if sess is not None:
            await sess.close()
            sess.cleanup_sync()
        agy_mod._WARM_SESSIONS.clear()

    asyncio.run(_run())


def test_antigravity_early_break_closes_warm_session():
    import freefall.providers.antigravity as agy_mod

    class _FakeStdin:
        def write(self, data: bytes):
            pass

        async def drain(self):
            pass

        def is_closing(self):
            return False

        def close(self):
            pass

    class _FakeStdout:
        def __init__(self):
            self._lines = [
                json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "click 1 2\n"}}).encode() + b"\n",
                # Intentionally no result event before caller breaks out
            ]

        async def readline(self):
            return self._lines.pop(0) if self._lines else b""

    class _FakeProc:
        def __init__(self):
            self.stdin = _FakeStdin()
            self.stdout = _FakeStdout()
            self.stderr = None
            self.returncode = None
            self.closed = False

        async def wait(self):
            self.returncode = 0
            self.closed = True
            return 0

        def kill(self):
            self.returncode = -1
            self.closed = True

    procs: list[_FakeProc] = []

    async def _fake_exec(*cmd, **kwargs):
        pr = _FakeProc()
        procs.append(pr)
        return pr

    async def _run():
        agy_mod._WARM_SESSIONS.clear()
        p = AntigravityProvider("gemini-4-neon-low", agy_bin="fake_agy.exe", use_persistent=True)
        with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
            gen = p.stream([Message("user", "hi")], images=[_make_frame()])
            first = await gen.__anext__()
            assert "click 1 2" in first
            await gen.aclose()
        assert len(procs) == 1
        assert procs[0].closed is True
        agy_mod._WARM_SESSIONS.clear()

    asyncio.run(_run())


def test_vk_packet_ignored_while_real_input_triggers_takeover():
    from skyhover.engine import VK_PACKET, _handle_user_input_event

    # Clicking while model is only thinking (is_acting=False) must NOT abort the task
    assert _handle_user_input_event("drive", 10.0, "mouse_down", None, 12.0, is_acting=False) is None
    # VK_PACKET emitted by Windows KEYEVENTF_UNICODE typing must never abort Drive mode
    assert _handle_user_input_event("drive", 10.0, "key_down", VK_PACKET, 12.0, is_acting=True) is None
    # Real user keypress and click while acting must trigger takeover with detailed reason
    r_key = _handle_user_input_event("drive", 10.0, "key_down", 0x41, 12.0, is_acting=True)
    assert r_key is not None and "0x41" in r_key
    r_click = _handle_user_input_event("drive", 10.0, "mouse_down", None, 12.0, is_acting=True)
    assert r_click is not None and "mouse_down" in r_click
    # Non-drive modes never trigger takeover
    assert _handle_user_input_event("dry-run", 10.0, "key_down", 0x41, 12.0, is_acting=True) is None


def test_long_type_uses_paste_and_chunked_fallback(tmp_path: Path):
    from freefall.act.executor import Executor
    from freefall.clock import SessionClock
    from skyhover.engine import _paste_text_windows

    posted = []

    class _FakeBackend:
        max_type_chars = 1000

        def post(self, ev):
            posted.append(ev)

    frame = _make_frame()
    long_text = "x" * 1200 + "\n"

    # 1. Paste path (clipboard works): restores prior clipboard and sends ctrl+v + return
    clip = {"val": "PRIOR_CLIP"}

    def _get():
        return clip["val"]

    def _set(v):
        clip["val"] = v
        return True

    async def _run_paste():
        ex = Executor(_FakeBackend(), SessionClock(), live=True)
        with patch("skyhover.engine._clipboard_get_text", side_effect=_get), patch(
            "skyhover.engine._clipboard_set_text", side_effect=_set
        ):
            label, err = await _paste_text_windows(long_text, ex, frame)
        assert err is None
        assert "pasted 1200 chars" in label
        assert clip["val"] == "PRIOR_CLIP"

    asyncio.run(_run_paste())

    # 2. Fallback path (clipboard locked): splits into <=900-char chunks, zero refusal error
    async def _run_fallback():
        posted.clear()
        ex = Executor(_FakeBackend(), SessionClock(), live=True)
        with patch("skyhover.engine._clipboard_get_text", return_value=None), patch(
            "skyhover.engine._clipboard_set_text", side_effect=OSError("clipboard busy")
        ):
            label, err = await _paste_text_windows(long_text, ex, frame)
        assert err is None
        assert "chunks" in label
        assert len(posted) >= 2

    asyncio.run(_run_fallback())


def test_memory_store_cap_notes_and_clear(tmp_path: Path):
    mem = MemoryStore(tmp_path / "memory.json")
    mem.add_note("Fusion 360 project uses metric mm units", app="Fusion360.exe")
    for i in range(35):
        mem.record_task(f"Task {i}", f"Done {i}", app="chrome.exe")
    entries = mem.list_entries()
    pinned = [e for e in entries if e.pinned]
    tasks = [e for e in entries if not e.pinned]
    assert len(pinned) == 1
    assert len(tasks) == 30
    assert tasks[0].task == "Task 5"
    assert tasks[-1].task == "Task 34"
    block = mem.format_prompt_block(max_chars=1200)
    assert "[PERSISTENT MEMORY" in block
    assert "metric mm units" in block
    assert "Task 34" in block
    mem.clear(include_pinned=True)
    assert mem.list_entries() == []
    assert mem.format_prompt_block() == ""


def test_engine_persistent_memory_toggle_injects_and_records(tmp_path: Path):
    mem = MemoryStore(tmp_path / "memory.json")
    mem.add_note("Always keep Core_Spider centered")
    captured_prompts: list[str] = []

    class _MockProv:
        vendor = "mock"
        name = "mock:test"
        coordinate_space = "pixels"
        used_vision = False

        async def stream(self, messages, **kwargs):
            captured_prompts.append("\n".join(m.content for m in messages))
            yield 'done "completed step"\n'

    # 1. Persistent memory OFF -> does NOT inject or record
    s_off = SkyHoverSettings(provider="mock:test", mode="dry-run", persistent_memory=False, _path=tmp_path / "s.json")
    done_ev = []
    eng_off = SkyHoverEngine(
        settings=s_off,
        workflows=WorkflowStore(tmp_path / "wf.json"),
        memory=mem,
        callbacks=EngineCallbacks(on_run_finished=lambda ok, cmds: done_ev.append(ok)),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    eng_off.start()
    try:
        with patch("skyhover.engine.resolve_provider", return_value=_MockProv()):
            eng_off.submit_task("test off mode")
            deadline = time.time() + 5
            while not done_ev and time.time() < deadline:
                time.sleep(0.05)
        assert captured_prompts and "Always keep Core_Spider centered" not in captured_prompts[-1]
        assert len([e for e in mem.list_entries() if e.kind == "task"]) == 0
    finally:
        eng_off.shutdown()

    # 2. Persistent memory ON -> injects memory AND records task
    s_on = SkyHoverSettings(provider="mock:test", mode="dry-run", persistent_memory=True, _path=tmp_path / "s.json")
    done_ev.clear()
    captured_prompts.clear()
    eng_on = SkyHoverEngine(
        settings=s_on,
        workflows=WorkflowStore(tmp_path / "wf.json"),
        memory=mem,
        callbacks=EngineCallbacks(on_run_finished=lambda ok, cmds: done_ev.append(ok)),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    eng_on.start()
    try:
        with patch("skyhover.engine.resolve_provider", return_value=_MockProv()):
            eng_on.submit_task("build core mechanism")
            deadline = time.time() + 5
            while not done_ev and time.time() < deadline:
                time.sleep(0.05)
        assert captured_prompts and "Always keep Core_Spider centered" in captured_prompts[-1]
        tasks = [e for e in mem.list_entries() if e.kind == "task"]
        assert len(tasks) == 1 and tasks[0].task == "build core mechanism"
    finally:
        eng_on.shutdown()


def test_parameterized_workflows_and_voice_params(tmp_path: Path):
    store = WorkflowStore(tmp_path / "workflows.json")
    wf = store.save_workflow(
        "Search Web",
        ['open "https://google.com/search?q={{query}}"', 'say "Searched {{query}}"'],
        mode="drive",
    )
    rendered = render_commands(wf, {"query": "rubiks"})
    assert rendered == ['open "https://google.com/search?q=rubiks"', 'say "Searched rubiks"']
    matched = store.match_voice_trigger_with_params("run workflow search web query=rubiks")
    assert matched is not None
    assert matched[0].name == "Search Web"
    assert matched[1] == {"query": "rubiks"}


def test_focus_and_open_aliases():
    from skyhover.engine import _resolve_open_target, _try_parse_custom_focus

    cmd = _try_parse_custom_focus('focus "Fusion360"')
    assert cmd is not None and cmd.verb == "focus" and cmd.args["target"] == "Fusion360"
    assert _try_parse_custom_focus("focus #12") is None
    assert _resolve_open_target("paint") == "mspaint.exe"
    assert _resolve_open_target("MS Paint") == "mspaint.exe"
    assert _resolve_open_target("https://example.com") == "https://example.com"


def test_true_streaming_execution_runs_step1_before_chunk2(tmp_path: Path):
    events_order: list[str] = []

    class _StreamingProv:
        vendor = "mock"
        name = "mock:stream"
        coordinate_space = "pixels"
        used_vision = False

        async def stream(self, messages, **kwargs):
            events_order.append("yield1")
            yield 'say "step one"\n'
            await asyncio.sleep(0.05)
            events_order.append("yield2")
            yield 'done "finished"\n'

    settings = SkyHoverSettings(provider="mock:stream", mode="dry-run", _path=tmp_path / "s.json")
    done_ev = []

    def _on_log(lvl, msg):
        if msg == "step one":
            events_order.append("exec1")
        elif msg == "finished":
            events_order.append("exec2")

    engine = SkyHoverEngine(
        settings=settings,
        workflows=WorkflowStore(tmp_path / "wf.json"),
        memory=MemoryStore(tmp_path / "mem.json"),
        callbacks=EngineCallbacks(on_log=_on_log, on_run_finished=lambda ok, cmds: done_ev.append(ok)),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    engine.start()
    try:
        with patch("skyhover.engine.resolve_provider", return_value=_StreamingProv()):
            engine.submit_task("run two steps")
            deadline = time.time() + 5
            while not done_ev and time.time() < deadline:
                time.sleep(0.02)
        assert events_order.index("exec1") < events_order.index("yield2"), f"Expected streaming exec: {events_order}"
    finally:
        engine.shutdown()


def test_adaptive_wait_settles_early_on_static_screen():
    from freefall.safety.killswitch import KillSwitch
    from skyhover.engine import _adaptive_wait

    static = Image.new("L", (64, 36), 128)
    ks = KillSwitch()
    elapsed = asyncio.run(_adaptive_wait(4000, None, ks, capture_thumb=lambda: static, poll_interval_s=0.05))
    assert elapsed < 1500, f"Expected adaptive wait to settle early, took {elapsed}ms"


def test_router_tiers_and_background_subagent():
    from skyhover.router import classify_task

    s = SkyHoverSettings(provider="antigravity:gemini-4-neon-low", subagent_provider="antigravity:gemini-helium-low")
    # Simple UI -> Sub-Agent
    d2 = classify_task("click the search bar", s)
    assert d2.tier == 2 and d2.provider == s.subagent_provider and not d2.background_only
    assert d2.label == "Sub-Agent"

    # Heavy CAD/script -> Main
    d3 = classify_task("build the Rubik's cube mechanism in Fusion 360", s)
    assert d3.tier == 3 and d3.provider == s.provider and not d3.needs_research
    assert d3.label == "Main"

    # Research + GUI -> Main with needs_research=True
    d3r = classify_task("look up M3 heat-set insert hole size and add it in Fusion", s)
    assert d3r.tier == 3 and d3r.provider == s.provider and d3r.needs_research is True

    # Background-only -> Background Sub-Agent
    d4 = classify_task("in the background, look up M3 heat-set insert tolerances", s)
    assert d4.tier == 4 and d4.provider == s.subagent_provider and d4.background_only is True
    assert d4.label == "Background Sub-Agent"
    assert "look up M3 heat-set insert tolerances" in d4.cleaned_task

    d4b = classify_task("/bg summarize Fusion 360 loft API", s)
    assert d4b.tier == 4 and d4b.provider == s.subagent_provider and d4b.background_only is True


def test_engine_routes_tiers_and_injects_research(tmp_path: Path):
    chosen_specs: list[str] = []
    prompts: list[str] = []

    class _MockProv:
        def __init__(self, spec: str):
            self.vendor = "mock"
            self.name = spec
            self.coordinate_space = "pixels"
            self.used_vision = False

        async def stream(self, messages, **kwargs):
            prompts.append("\n".join(m.content for m in messages))
            yield 'done "ok"\n'

    def _fake_get(spec: str, settings=None):
        chosen_specs.append(spec)
        return _MockProv(spec)

    async def _fake_research(prompt: str, spec: str, settings=None, timeout_s=90.0):
        return "M3 heat-set insert hole: 4.0 mm diameter, 5.0 mm depth."

    settings = SkyHoverSettings(subagents_enabled=True, mode="dry-run", _path=tmp_path / "s.json")
    done_ev = []
    engine = SkyHoverEngine(
        settings=settings,
        workflows=WorkflowStore(tmp_path / "wf.json"),
        memory=MemoryStore(tmp_path / "mem.json"),
        callbacks=EngineCallbacks(on_run_finished=lambda ok, cmds: done_ev.append(ok)),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    engine.start()
    try:
        with patch("skyhover.engine.resolve_provider", side_effect=_fake_get), patch(
            "skyhover.engine.run_background_subagent", side_effect=_fake_research
        ):
            engine.submit_task("click the search bar")
            deadline = time.time() + 5
            while not done_ev and time.time() < deadline:
                time.sleep(0.05)
            assert chosen_specs[-1] == settings.subagent_provider

            done_ev.clear()
            engine.submit_task("look up M3 heat-set insert hole size and add it in Fusion")
            deadline = time.time() + 5
            while not done_ev and time.time() < deadline:
                time.sleep(0.05)
            assert chosen_specs[-1] == settings.provider
            assert "[SUB-AGENT RESEARCH]" in prompts[-1]
            assert "4.0 mm diameter" in prompts[-1]
    finally:
        engine.shutdown()


def test_default_presets_include_gemini_helium():
    specs = {spec for _, spec in DEFAULT_MODEL_PRESETS}
    assert "antigravity:gemini-helium-low" in specs
    assert "antigravity:gemini-helium-medium" in specs
    assert "antigravity:gemini-pro-orchestrator-neon" in specs
    assert "antigravity:gemini-pro-orchestrator" in specs


def test_logo_assets_and_resource_path():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from skyhover.config import LOGO_ICO_PATH, LOGO_PNG_PATH, resource_path
    from skyhover.ui import make_tray_icon

    assert resource_path("assets", "skyhover.ico") == LOGO_ICO_PATH
    assert LOGO_ICO_PATH.is_file() and LOGO_ICO_PATH.stat().st_size > 1000
    assert LOGO_PNG_PATH.is_file() and LOGO_PNG_PATH.stat().st_size > 1000
    _app = QApplication.instance() or QApplication([])
    icon = make_tray_icon()
    assert not icon.isNull()


def test_claude_code_provider_streams_and_reuses_warm_session():
    import skyhover.providers.claude_code as claude_mod
    from skyhover.providers.claude_code import ClaudeCodeProvider

    sent_payloads: list[dict] = []
    turn_replies = [
        [
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 10 20\n"}}}).encode() + b"\n",
            json.dumps({"type": "result", "is_error": False, "result": "click 10 20\n", "usage": {"input_tokens": 80, "output_tokens": 7}}).encode() + b"\n",
        ],
        [
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 30 40\n"}}}).encode() + b"\n",
            json.dumps({"type": "result", "is_error": False, "result": "click 30 40\n", "usage": {"input_tokens": 40, "output_tokens": 6}}).encode() + b"\n",
        ],
    ]

    class _FakeStdin:
        def write(self, data: bytes):
            sent_payloads.append(json.loads(data.decode()))

        async def drain(self):
            pass

        def is_closing(self):
            return False

        def close(self):
            pass

    class _FakeStdout:
        def __init__(self):
            self._queue: list[bytes] = []

        async def readline(self):
            if not self._queue and turn_replies:
                self._queue.extend(turn_replies.pop(0))
            return self._queue.pop(0) if self._queue else b""

    class _FakeProc:
        def __init__(self):
            self.stdin = _FakeStdin()
            self.stdout = _FakeStdout()
            self.stderr = None
            self.returncode = None

        async def wait(self):
            self.returncode = 0
            return 0

        def kill(self):
            self.returncode = -1

    spawn_count = 0

    async def _fake_exec(*cmd, **kwargs):
        nonlocal spawn_count
        spawn_count += 1
        return _FakeProc()

    async def _run():
        claude_mod._WARM_SESSIONS.clear()
        p = ClaudeCodeProvider("sonnet", claude_bin="fake_claude.exe", use_persistent=True)
        with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
            # Turn 1: no UIA list -> inline base64 image block attached
            c1 = [c async for c in p.stream([Message("user", "click button")], images=[_make_frame()])]
            assert "".join(c1).strip() == "click 10 20"
            assert p.used_vision is True
            assert p.timing.input_tokens == 80
            assert p.timing.output_tokens == 7
            assert any(b.get("type") == "image" for b in sent_payloads[0]["message"]["content"])

            # Turn 2: UIA fast path -> text-only content, same warm process
            uia_msg = Message("user", 'Clickable UI elements (screenshot px):\n- [Button] "OK" (30, 40)')
            c2 = [c async for c in p.stream([uia_msg], images=[_make_frame()])]
            assert "".join(c2).strip() == "click 30 40"
            assert p.used_vision is False
            assert all(b.get("type") == "text" for b in sent_payloads[1]["message"]["content"])
            assert spawn_count == 1
        await claude_mod.reset_warm_sessions()

    asyncio.run(_run())


def test_resolve_provider_model_agnostic_routing():
    from skyhover.providers import detect_installed_clis, resolve_provider
    from skyhover.providers.antigravity import AntigravityProvider
    from skyhover.providers.claude_code import ClaudeCodeProvider

    s = SkyHoverSettings()
    assert isinstance(resolve_provider("claude-code:sonnet", s), ClaudeCodeProvider)
    assert isinstance(resolve_provider("claude-cli:haiku", s), ClaudeCodeProvider)
    assert isinstance(resolve_provider("antigravity:gemini-helium-low", s), AntigravityProvider)
    assert resolve_provider("anthropic:claude-sonnet-4-6", s).name == "anthropic:claude-sonnet-4-6"
    assert resolve_provider("openai:gpt-4.1", s).name == "openai:gpt-4.1"
    assert resolve_provider("gemini:gemini-2.5-flash", s).name == "gemini:gemini-2.5-flash"
    assert resolve_provider("ollama:qwen2.5vl:7b", s).name == "ollama:qwen2.5vl:7b"
    assert resolve_provider("fake:demo", s).name == "fake:demo"
    clis = detect_installed_clis()
    assert set(clis.keys()) == {"claude-code", "antigravity", "codex"}


def test_api_keys_roundtrip_and_env_apply(tmp_path: Path):
    from skyhover.config import apply_api_keys_to_env, load_api_keys, save_api_keys

    keys_file = tmp_path / "keys.json"
    save_api_keys({"ANTHROPIC_API_KEY": "test-dummy-value", "UNKNOWN_KEY": "ignored"}, keys_file)
    loaded = load_api_keys(keys_file)
    assert loaded == {"ANTHROPIC_API_KEY": "test-dummy-value"}
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        apply_api_keys_to_env(keys_file)
        assert os.environ["ANTHROPIC_API_KEY"] == "test-dummy-value"
        os.environ.pop("ANTHROPIC_API_KEY", None)


def test_engine_fake_provider_no_vendor_error(tmp_path: Path):
    settings = SkyHoverSettings(provider="fake:demo", mode="dry-run", _path=tmp_path / "settings.json")
    store = WorkflowStore(tmp_path / "workflows.json")
    logs: list[tuple[str, str]] = []
    done_ev = []
    finished: list[tuple[bool, list[str]]] = []

    engine = SkyHoverEngine(
        settings=settings,
        workflows=store,
        callbacks=EngineCallbacks(
            on_log=lambda lvl, msg: logs.append((lvl, msg)),
            on_run_finished=lambda ok, cmds: (finished.append((ok, cmds)), done_ev.append(1)),
        ),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
    )
    engine.start()
    try:
        engine.submit_task("open demo panel please")
        deadline = time.time() + 5
        while not done_ev and time.time() < deadline:
            time.sleep(0.05)
        assert not any("has no attribute 'vendor'" in m for _, m in logs)
        assert finished
    finally:
        engine.shutdown()


def test_vad_state_detects_two_consecutive_utterances_and_ignores_clicks():
    import numpy as np

    sr = 16000
    chunk_len = 1600  # 100 ms
    silence = np.zeros(chunk_len, dtype=np.int16)
    speech = (np.sin(np.linspace(0, 20 * np.pi, chunk_len)) * 8000).astype(np.int16)

    vad = _VADState(sample_rate=sr, silence_ms=400, min_speech_ms=300, pre_roll_ms=200, trigger_ms=100)
    emitted: list[bytes] = []

    def feed(chunks):
        for ch in chunks:
            out, _lvl, _spk = vad.feed(ch)
            if out is not None:
                emitted.append(out)

    # Calibration silence (400 ms)
    feed([silence] * 4)
    # Brief 100 ms click too short to emit
    feed([speech] * 1 + [silence] * 5)
    assert len(emitted) == 0

    # Utterance 1: 500 ms speech + 500 ms silence
    feed([speech] * 5 + [silence] * 5)
    assert len(emitted) == 1
    assert len(emitted[0]) >= chunk_len * 2 * 5  # includes speech + pre-roll

    # Utterance 2 immediately after: 400 ms speech + 500 ms silence
    feed([speech] * 4 + [silence] * 5)
    assert len(emitted) == 2


def test_pyside6_ui_offscreen_smoke(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from skyhover.overlay import ScreenOverlay
    from skyhover.ui import ApprovalCard, SkyHoverBar

    app = QApplication.instance() or QApplication([])
    settings = SkyHoverSettings(provider="fake:demo", mode="dry-run", _path=tmp_path / "settings.json")
    store = WorkflowStore(tmp_path / "workflows.json")
    overlay = ScreenOverlay()
    overlay.show_shape(OverlayShape(kind="dot", x=100, y=100, label="test", color="amber"))
    engine = SkyHoverEngine(settings=settings, workflows=store, frame_provider=lambda seq: _make_frame(), install_hooks=False)
    bar = SkyHoverBar(settings=settings, workflows=store, overlay=overlay, engine=engine, enable_hotkey=False, enable_tray=False)
    assert bar.mic_combo.count() >= 1
    assert bar.display_combo.count() >= 1
    assert "0/20" in bar.context_btn.text()
    overlay.show_toast("Test toast", "emerald")
    assert "OFF" in bar.memory_btn.text()
    bar._toggle_memory()
    assert "ON" in bar.memory_btn.text()
    bar._toggle_memory()
    assert "OFF" in bar.memory_btn.text()
    assert bar.subagents_btn is bar.tiers_btn
    assert "Sub-Agents: OFF" in bar.tiers_btn.text()
    assert bar.sub_label.isHidden()
    assert bar.sub_model_combo.isHidden()
    with patch.object(engine, "warm_up_provider"):
        bar._toggle_tiers()
        assert "Sub-Agents: ON" in bar.tiers_btn.text()
        assert not bar.sub_label.isHidden()
        assert not bar.sub_model_combo.isHidden()
        bar._toggle_tiers()
        assert "Sub-Agents: OFF" in bar.tiers_btn.text()
        assert bar.sub_label.isHidden()
        assert bar.sub_model_combo.isHidden()
    assert bar.hands_free_btn.text() == "Auto-Send"
    assert "Live Mic" in bar.mic_btn.text()
    bar._toggle_hands_free()
    assert bar.hands_free_btn.text() == "Manual"
    assert "Speak" in bar.mic_btn.text()
    assert bar.vision_btn.text() == "⚡ Fast"
    bar._toggle_vision_mode()
    assert bar.vision_btn.text() == "👁 Vision"
    assert bar.settings_btn is not None
    from skyhover.ui import ModelsDialog

    dlg = ModelsDialog(settings, bar, keys_path=tmp_path / "keys.json")
    assert dlg.key_edits
    dlg.close()
    card = ApprovalCard()
    card.prompt("press ctrl+w", "closes tab", bar)
    card._finish(False)
    bar.close()
    overlay.close()
    engine.shutdown()
    assert app is not None
