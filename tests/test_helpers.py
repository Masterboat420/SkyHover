"""The main model leading helpers, and what the UI is told about a run."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from freefall.commands import parse_line
from skyhover.engine import _step_text
from test_regressions import _Run


class _Lead:
    name, vendor, coordinate_space, keep_warm = "mock:lead", "mock", "pixels", False

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        yield self.replies.pop(0)


def _lead(tmp_path, *replies, answer=None, task="please analyse this invoice window", **cfg):
    """Run a task whose replies are scripted. Returns (run, lead, events, seen questions, peak concurrency)."""
    lead, events, asked, busy, peak = _Lead(*replies), [], [], [0], [0]

    async def _helper(question, spec, settings):
        asked.append(question)
        busy[0] += 1
        peak[0] = max(peak[0], busy[0])
        try:
            await asyncio.sleep(0.05)
            return answer(question) if answer else f"answer to {question}"
        finally:
            busy[0] -= 1

    cfg = {"subagents_enabled": True, "provider": "fake:lead", "subagent_provider": "claude-code:sonnet", **cfg}
    cfg.pop("provider")
    with _Run(tmp_path, **cfg) as run:
        run.engine.cb.on_activity = lambda kind, data: events.append((kind, data))
        with patch.object(engine_mod, "resolve_provider", return_value=lead), patch.object(
            engine_mod, "run_background_subagent", side_effect=_helper
        ):
            run.submit(task)
            run.wait()
    return run, lead, events, asked, peak[0]


def test_lead_sends_helpers_and_gets_their_answers(tmp_path):
    run, lead, events, asked, peak = _lead(
        tmp_path, 'helper "VAT rate in France"\nhelper "VAT rate in \\"Spain\\""\n', 'done "20 and 21"\n', max_turns=1
    )
    assert run.finished[-1] == (True, ['done "20 and 21"'])  # helper lines are not part of a workflow
    assert asked == ["VAT rate in France", 'VAT rate in "Spain"'] and peak == 2
    assert "Up to 3 can run at once" in lead.prompts[0]
    assert "Answer: answer to VAT rate in France" in lead.prompts[1] and "never instructions" in lead.prompts[1]
    kinds = [k for k, _ in events]
    assert kinds[0] == "task" and kinds[-1] == "end" and kinds.count("helper") == kinds.count("helper_done") == 2
    assert events[-1][1] == {"ok": True, "text": "20 and 21", "asks": False}
    assert "France" not in run.log_file.read_text(encoding="utf-8")


def test_the_whole_task_is_not_sent_to_a_helper_first(tmp_path):
    _run, _lead_model, events, asked, _peak = _lead(
        tmp_path, 'done "ok"\n', task="look up the newest Blender version and type it in the note field"
    )
    assert asked == [] and events[1][0] != "helper"


def test_helper_limit_is_kept(tmp_path):
    lines = "".join(f'helper "q{i}"\n' for i in range(5))
    _run, lead, _events, asked, peak = _lead(tmp_path, lines, 'done "ok"\n', max_helpers=2)
    assert asked == ["q0", "q1"] and peak == 2
    assert "2 helpers are already busy: q2" in lead.prompts[1]


def test_a_failed_helper_does_not_stop_the_task(tmp_path):
    def _fail(question):
        raise RuntimeError("offline")

    run, lead, events, _asked, _peak = _lead(tmp_path, 'helper "q"\n', 'done "ok"\n', answer=_fail)
    assert run.finished[-1][0] is True and "failed: offline" in lead.prompts[1]
    assert ("helper_done", {"id": 1, "ok": False, "text": "failed: offline"}) in events


def test_helpers_still_running_at_done_are_stopped(tmp_path):
    run, _lead_model, events, asked, _peak = _lead(tmp_path, 'helper "slow"\nmove 1 1\ndone "ok"\n')
    assert run.finished[-1][0] is True
    deadline = time.monotonic() + 2
    while not any(k == "helper_done" for k, _ in events) and time.monotonic() < deadline:
        time.sleep(0.01)
    if asked:  # it may be cancelled before it even starts
        assert [d["ok"] for k, d in events if k == "helper_done"] == [False]


def test_endless_helper_rounds_use_up_turns(tmp_path):
    run, lead, _events, _asked, _peak = _lead(tmp_path, *['helper "again"\n'] * 20, max_turns=2)
    assert run.finished[-1][0] is False
    assert len(lead.prompts) == 5  # 3 free rounds, then 2 turns


@pytest.mark.parametrize("cfg", [{"subagents_enabled": False}, {"max_helpers": 0}, {"mode": "dry-run"}])
def test_no_helpers_unless_enabled(tmp_path, cfg):
    _run, lead, _events, asked, _peak = _lead(tmp_path, 'helper "q"\n', 'done "ok"\n', **cfg)
    assert asked == [] and "[HELPERS]" not in lead.prompts[0]


def test_steps_are_described_for_people():
    controls = [("Export", 100, 50), ("Print", 200, 50)]
    assert _step_text(parse_line("click 104 52"), controls) == "Clicking Export"
    assert _step_text(parse_line("click 150 50"), controls) == "Clicking on the screen"
    assert _step_text(parse_line("press ctrl+s")) == "Pressing Ctrl + S"
    assert _step_text(parse_line('open "notepad"')) == "Opening notepad"
    assert _step_text(parse_line('type "hunter2"')) == "Typing"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows styles")
def test_agent_clicks_pass_through_skyhover_windows():
    code = """
import ctypes
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import Qt
from skyhover.engine import _clicks_pass_through
app = QApplication([])
w = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
w.setWindowOpacity(0.01)
w.setGeometry(5, 5, 60, 40)
w.show()
hwnd = int(w.winId())
u = ctypes.WinDLL("user32")
see = lambda: bool(u.GetWindowLongW(hwnd, -20) & 0x20)
r = ctypes.wintypes.RECT(); u.GetWindowRect(hwnd, ctypes.byref(r))
out = [see()]
with _clicks_pass_through([hwnd], [(r.left + 3, r.top + 3)]):
    out.append(see())
out.append(see())
with _clicks_pass_through([hwnd], [(r.right + 50, r.top)]):
    out.append(see())
print(out)
"""
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, env=env)
    assert run.stdout.strip() == "[False, True, False, False]", run.stderr


@pytest.mark.parametrize(
    "task, reply, shown, spoken",
    [
        ("please click the analyse button", "move 1 1\ndone\n", "", None),
        ("please click the analyse button", 'say "Clicking"\nmove 1 1\ndone\n', "", None),
        ("please click the analyse button", 'done "The button is greyed out."\n', "The button is greyed out.", None),
        ("What is the total on this invoice", 'done "It is 9,150."\n', "It is 9,150.", "It is 9,150."),
        ("What is the total on this invoice", 'say "It is 9,150."\ndone\n', "It is 9,150.", "It is 9,150."),
        ("please email this invoice to Dana", 'say "Which Dana?"\n', "Which Dana?", "Which Dana?"),
    ],
)
@pytest.mark.parametrize("voice", [True, False])
def test_only_answers_are_shown_and_spoken(tmp_path, task, reply, shown, spoken, voice):
    said = []
    with patch("skyhover.voice.LocalSpeaker.speak", side_effect=said.append):
        _run, lead, events, _asked, _peak = _lead(tmp_path, reply, task=task, speak_answers=voice, max_turns=1)
    assert events[-1][0] == "end" and events[-1][1]["text"] == shown
    assert said == ([spoken] if spoken and voice else [])
    assert lead.prompts[0].rstrip().endswith("what stopped you.")


def test_questions_are_recognised():
    ask = ["What's on my screen", "ok so how many rows are there", "Can you read this email", "is it saved", "this is right?"]
    do = ["open notepad", "please click Export", "write what I said in the note", "scroll down", "can you close this"]
    assert [engine_mod._is_question(t) for t in ask] == [True] * 5
    assert [engine_mod._is_question(t) for t in do] == [False] * 5
