"""Taking over pauses a job, and giving back makes the model look again first."""

from __future__ import annotations

import asyncio
import threading
import time
from unittest.mock import patch

import pytest
from freefall.safety.killswitch import KillSwitch

import skyhover.engine as engine_mod
from skyhover.handover import AppGuard, Brake, Handover, is_shortcut, says_go_on
from test_job import _Model
from test_regressions import _FakeMonitor, _Run, fake_monitor  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401


class _Slow(_Model):
    """A model that lets the test do something between two of its lines."""

    def __init__(self, *replies, between=lambda n: None):
        super().__init__(*replies)
        self.between = between

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        reply = self.replies.pop(0) if self.replies else "done\n"
        for line in reply.splitlines(keepends=True):
            yield line
            await asyncio.to_thread(self.between, line.strip())


@pytest.fixture
def job(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        run.events = []
        run.engine.cb.on_activity = lambda kind, data: run.events.append((kind, data))

        def _start(model, task="please tidy my desktop up", **kwargs):
            run.patch = patch.object(engine_mod, "resolve_provider", return_value=model)
            run.patch.start()
            run.engine.start()
            run.engine.submit_task(task, **kwargs)

        run.begin = _start
        yield run
        run.patch.stop()


def _wait(condition, timeout=5.0):
    until = time.monotonic() + timeout
    while not condition() and time.monotonic() < until:
        time.sleep(0.01)
    assert condition()


def test_taking_over_pauses_and_giving_back_carries_on(job):
    engine = job.engine
    model = _Slow("move 1 1\nmove 2 2\nmove 3 3\n", "move 4 4\ndone\n", between=lambda line: engine.take_over() if line == "move 1 1" else None)
    job.begin(model)
    _wait(lambda: engine.paused)
    time.sleep(0.3)
    assert engine.is_running and not job.finished, "the job waits, it does not end"
    assert len(model.prompts) == 1
    assert engine.give_back("use the blue one") and not engine.give_back()
    ok, commands = job.wait()
    assert ok and commands == ["move 1 1", "move 4 4", "done"], "steps planned before the take-over are dropped"
    assert "took over the mouse and keyboard" in model.prompts[1] and "The user says: use the blue one" in model.prompts[1]
    kinds = [k for k, _d in job.events]
    assert kinds.index("paused") < kinds.index("resumed") < kinds.index("end")


def test_stop_works_while_paused(job):
    engine = job.engine
    job.begin(_Slow("move 1 1\nmove 2 2\n", between=lambda line: engine.take_over()))
    _wait(lambda: engine.paused)
    engine.stop("Stopped")
    assert job.wait()[0] is False and not engine.paused and not engine.take_over(), "nothing left to take over"
    assert job.events[-1] == ("end", {"ok": False, "text": "Stopped", "asks": False})


def test_using_the_pc_while_it_thinks_makes_it_look_again(job, monkeypatch):
    engine = job.engine
    monkeypatch.setattr("skyhover.handover.IDLE_S", 0.05)
    once = []

    def _touch(line):
        if line == "move 1 1" and not once:
            once.append(1)
            engine.handover.touched()

    model = _Slow("move 1 1\nmove 2 2\n", "move 5 5\ndone\n", between=_touch)
    job.begin(model)
    ok, commands = job.wait()
    assert ok and commands == ["move 1 1", "move 5 5", "done"]
    assert "The user just used the PC" in model.prompts[1]


def test_someone_busy_at_the_pc_is_left_alone(job):
    engine = job.engine
    model = _Slow(*["move 1 1\n"] * 9, between=lambda line: None)
    real = model.stream

    async def _stream(messages, **kwargs):
        engine.handover.touched()
        async for chunk in real(messages, **kwargs):
            yield chunk

    model.stream = _stream
    job.begin(model)
    _wait(lambda: engine.paused, 9)
    assert len(model.prompts) == 3, "it stops asking the model instead of guessing on"
    engine.stop("Stopped")
    job.wait()


def test_a_replayed_workflow_waits_and_goes_on(tmp_path):
    with _Run(tmp_path, workflow=["move 1 1", "wait 400", "move 2 2", "move 3 3"]) as run:
        run.submit("run workflow demo")
        _wait(lambda: run.posted)
        assert run.engine.take_over()
        before = len(run.posted)
        time.sleep(0.6)
        assert len(run.posted) == before and not run.finished
        run.engine.give_back()
        assert run.wait() == (True, ["move 1 1", "wait 400", "move 2 2", "move 3 3"])


def test_a_click_while_it_acts_pauses_and_esc_twice_stops(tmp_path, fake_monitor, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engine_mod, "in_own_window", lambda kind, own: False)
    with _Run(tmp_path, workflow=["wait 5000"], hooks=True) as run:
        run.submit("run workflow demo")
        _wait(lambda: fake_monitor.instances)
        run.engine._start_input_monitor()
        seen = []

        class _Spy(_FakeMonitor):
            def __init__(self, killswitch, on_user_input=None, on_kill=None):
                super().__init__(killswitch, on_user_input, on_kill)
                seen.append(on_user_input)

        monkeypatch.setattr(engine_mod, "UserInputMonitor", _Spy)
        run.engine._start_input_monitor()
        run.engine._is_acting = True
        seen[0]("mouse_down", None, time.monotonic() + 2)
        assert run.engine.paused
        fake_monitor.instances[0].press_esc_twice()
        assert run.wait()[0] is False


def test_our_own_buttons_are_not_a_take_over(tmp_path, monkeypatch):
    seen = []

    class _Spy(_FakeMonitor):
        def __init__(self, killswitch, on_user_input=None, on_kill=None):
            super().__init__(killswitch, on_user_input, on_kill)
            seen.append(on_user_input)

    monkeypatch.setattr(engine_mod, "UserInputMonitor", _Spy)
    monkeypatch.setattr(engine_mod, "in_own_window", lambda kind, own: True)
    with _Run(tmp_path, workflow=["wait 300"], hooks=True) as run:
        run.submit("run workflow demo")
        _wait(lambda: seen)
        run.engine._is_acting = True
        seen[0]("mouse_down", None, time.monotonic() + 2)
        assert not run.engine.paused
        assert run.wait()[0] is True


def test_an_abandoned_job_ends():
    hand, brake_on = Handover(), KillSwitch()
    hand.take("a phone")
    assert Brake(brake_on, hand).stopped and Brake(brake_on, hand).reason == "You took over"
    assert asyncio.run(hand.returned(lambda: False, limit_s=0.1)) is False
    threading.Timer(0.1, hand.give_back).start()
    assert asyncio.run(hand.returned(lambda: False, limit_s=3)) is True


def test_words_that_mean_carry_on():
    for text in ("carry on", "OK, go on please", "Continue.", "I'm done", "your turn", "do the rest", "vas-y", "Continue s'il te plaît", "à toi"):
        assert says_go_on(text), text
    for text in ("continue with the second file", "open the calendar", "go on holiday next week", "stop"):
        assert not says_go_on(text), text


def test_modifiers_are_not_use_of_the_pc():
    assert is_shortcut(0xA2) and not is_shortcut(0x41) and not is_shortcut(None)


def test_the_guard_asks_about_password_programs_and_new_ones():
    guard, private = AppGuard(), lambda a, t: "keepass" in a.lower()
    guard.start({"chrome.exe"})
    assert guard.needs_leave("KeePass.exe", "", "open keepass", private), "even when it was named"
    assert not guard.needs_leave("outlook.exe", "", "", private) and not guard.needs_leave("", "", "", private)
    guard.start({"chrome.exe"}, ask_new=True)
    assert guard.needs_leave("OUTLOOK.EXE", "", "email the invoice", private)
    assert not guard.needs_leave("outlook.exe", "", "Send it with Outlook!", private)
    assert not guard.needs_leave("chrome.exe", "", "", private) and not guard.needs_leave("explorer.exe", "", "", private)
    guard.allow("OUTLOOK.EXE")
    assert not guard.needs_leave("outlook.exe", "", "", private)


@pytest.mark.parametrize("answer", [True, False])
def test_a_job_from_the_phone_asks_before_a_new_program(job, monkeypatch, answer):
    fronts = iter([("chrome.exe", "x")])
    monkeypatch.setattr(engine_mod, "_front_app", lambda exclude: next(fronts, ("outlook.exe", "Inbox")))
    asked = []

    async def _approve(text, reason):
        asked.append(text)
        return answer

    job.engine.cb.on_approval = _approve
    job.begin(_Slow("move 1 1\nmove 2 2\ndone\n"), "email the invoice please", remote=True)
    ok, commands = job.wait()
    assert asked == ["Use outlook for this job?"], "once per job"
    assert ok is answer and commands == (["move 1 1", "move 2 2", "done"] if answer else [])


def test_risky_steps_from_the_phone_are_asked_about_even_in_yolo(job):
    asked = []

    async def _approve(text, reason):
        asked.append(text)
        return False

    job.engine.cb.on_approval = _approve
    job.begin(_Slow("press alt+f4\n"), remote=True)
    job.wait()
    assert asked


def test_the_island_shows_it_and_carries_on(app, ui):  # noqa: F811
    ui.settings.mode = "drive"
    engine = ui.engine
    model = _Slow("move 1 1\nwait 200\nmove 2 2\n", "done\n", between=lambda line: engine.take_over() if line == "move 1 1" else None)
    engine._backend_factory = engine_mod._NullBackend
    with patch.object(engine_mod, "resolve_provider", return_value=model):
        ui.submit("please tidy my desktop up")
        _until(app, lambda: ui.island.paused)
        assert ui.island.state == "work" and ui.island.work_step.text().endswith("You have control")
        assert not ui.island.resume_btn.isHidden()
        ui.open_ask()
        assert ui.island.state == "ask", "a different instruction can be typed"
        ui.close_ask()
        ui.island.resume_btn.click()
        _until(app, lambda: not ui.island.running)
    assert ui.island.resume_btn.isHidden() and not engine.paused


def test_saying_carry_on_gives_it_back(app, ui):  # noqa: F811
    ui.settings.mode = "drive"
    engine = ui.engine
    engine._backend_factory = engine_mod._NullBackend
    model = _Slow("move 1 1\nwait 200\nmove 2 2\n", "done\n", between=lambda line: engine.take_over() if line == "move 1 1" else None)
    with patch.object(engine_mod, "resolve_provider", return_value=model):
        ui.submit("please tidy my desktop up")
        _until(app, lambda: ui.island.paused)
        ui.submit("carry on, but skip the photos", by_voice=True)
        _until(app, lambda: not ui.island.running)
    assert "The user says: carry on, but skip the photos" in model.prompts[1]
