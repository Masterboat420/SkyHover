"""Working while the user is still speaking: what may happen early, and what must wait."""

from __future__ import annotations

import asyncio
import threading
import time
from unittest.mock import patch

import numpy as np
import pytest

import skyhover.engine as engine_mod
from skyhover.engine import _early_step
from skyhover.held import same_words
from skyhover.voice import _LiveReader, _VADState, sounds_finished
from test_regressions import _Run


class _Model:
    name, vendor, coordinate_space = "mock:m", "mock", "pixels"

    def __init__(self, reply='move 1 1\nsay "moved"\ndone\n', delay=0.0):
        self.reply, self.delay, self.prompts, self.keep_warm = reply, delay, [], False
        self.asked, self.forgot, self.unwanted = True, False, False

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        await asyncio.sleep(self.delay)
        yield self.reply


@pytest.fixture
def run(tmp_path):
    with _Run(tmp_path) as r:
        r.events = []
        r.engine.cb.on_activity = lambda kind, data: r.events.append(kind)
        r.model = _Model()
        with patch.object(engine_mod, "resolve_provider", side_effect=lambda *a: r.model):
            r.engine.start()
            yield r


def _until(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


def test_nothing_happens_until_the_request_is_final(run):
    run.engine.prepare("please analyse the window")
    _until(lambda: run.model.prompts)
    time.sleep(0.15)  # the reply is here, and waiting
    assert (run.posted, run.events, run.logs, run.finished) == ([], [], [], [])
    assert not run.engine.is_running and not run.log_file.exists()
    run.engine.submit_task("Please analyse the window.")
    assert run.wait()[0] is True
    assert run.posted and run.events[0] == "task" and run.events[-1] == "end"
    assert len(run.model.prompts) == 1, "the prepared answer is used, not asked for again"


def test_going_on_discards_the_first_guess(run):
    first = run.model
    run.engine.prepare("please analyse the window")
    _until(lambda: first.prompts)
    run.engine.drop_prepared()
    run.model = _Model()
    run.engine.submit_task("please analyse the window and close it")
    assert run.wait()[0] is True
    assert run.events.count("task") == run.events.count("end") == 1
    assert first.unwanted and "none of it ran" in run.model.prompts[0]
    run.finished.clear()
    run.engine.submit_task("please analyse it again")
    run.wait()
    assert "none of it ran" not in run.model.prompts[1]


def test_different_final_words_never_use_the_prepared_reply(run):
    run.engine.prepare("please analyse and delete this")
    _until(lambda: run.model.prompts)
    run.model = _Model("done\n")
    run.engine.submit_task("please analyse and don't delete this")
    assert run.wait()[0] is True
    assert run.posted == []


def test_a_forgotten_guess_expires_and_can_still_be_asked(run, monkeypatch):
    monkeypatch.setattr("skyhover.held.HOLD_LIMIT_S", 0.1)
    run.engine.prepare("please analyse the window")
    held = run.engine._prepared
    _until(lambda: held.dropped)
    assert run.posted == [] and run.events == []
    run.engine.submit_task("please analyse the window")
    assert run.wait()[0] is True and run.posted


def test_expiring_at_the_moment_of_release_still_runs(run):
    run.engine.prepare("please analyse the window")
    held = run.engine._prepared
    _until(lambda: run.model.prompts)
    real = run.engine._release
    run.engine._release = lambda r: (run.engine._drop(r), real(r))
    run.engine.submit_task("please analyse the window")
    assert held.dropped and run.wait()[0] is True or run.wait()[0] is True


def test_stop_and_errors(run):
    run.engine.prepare("please analyse the window")
    held = run.engine._prepared
    run.engine.stop("Stopped")
    _until(lambda: held.dropped)
    assert run.posted == [] and run.engine._prepared is None

    class _Broken(_Model):
        async def stream(self, messages, **kwargs):
            raise RuntimeError("offline")
            yield

    run.model = _Broken()
    run.engine.prepare("please analyse the page")
    time.sleep(0.1)
    assert run.logs == []
    run.engine.submit_task("please analyse the page")
    assert run.wait()[0] is False
    assert any("offline" in m for _l, m in run.logs) and not run.engine.is_running


def test_workflows_wait_too(tmp_path):
    with _Run(tmp_path, workflow=["move 5 5"]) as run:
        run.engine.start()
        run.engine.prepare("run workflow demo")
        time.sleep(0.15)
        assert run.posted == []
        run.engine.submit_task("run workflow demo")
        assert run.wait()[0] is True and run.posted


def test_early_steps_are_only_harmless_ones():
    assert _early_step("Open Chrome and find my") == ("open", "chrome")
    assert _early_step("okay, can you open up the file explorer, then") == ("open", "file explorer")
    assert _early_step("please scroll down and") == ("scroll", "scroll down")
    for text in (
        "open chrome",  # may go on: "open chrome settings"
        "don't open chrome and",
        "close chrome and open paint and",
        "open my bank and",
        "delete this and open chrome and",
        "when I open chrome and",
        "click send and",
        "press enter and",
    ):
        assert _early_step(text) is None, text


def test_an_app_opens_once_after_hearing_it_twice(run, monkeypatch):
    opened = []
    monkeypatch.setattr(engine_mod, "_focus_window_windows", lambda *a: None)
    monkeypatch.setattr(engine_mod, "_safe_open_windows", lambda t, *a: opened.append(t) or "ok")
    run.engine.begin_speech()
    run.engine.hear("open paint and")
    assert opened == [] and run.engine._early_done == []
    run.engine.hear("open paint and draw")
    run.engine.hear("open paint and draw a")
    _until(lambda: opened)
    run.model = _Model("done\n")
    run.engine.submit_task("open paint and draw a house please")
    ok, commands = run.wait()
    assert ok and opened == ["paint"] and commands[0] == 'open "paint"'
    assert "paint was opened" in run.model.prompts[0] and "do not repeat" in run.model.prompts[0]
    assert run.engine._early_done == []


def test_nothing_early_in_practice_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "_safe_open_windows", lambda *a: pytest.fail("opened"))
    with _Run(tmp_path, mode="dry-run") as run:
        run.engine.start()
        for _ in range(3):
            run.engine.hear("open paint and draw")
        assert run.engine._early_done == []


def test_finished_or_not():
    for text in ("Open the calculator.", "What is the total?", "scroll down", "close it"):
        assert sounds_finished(text), text
    for text in ("Open the calculator and", "Open the", "find my", "Export this,", "", "..."):
        assert not sounds_finished(text), text
    assert same_words("Open Chrome.", "open chrome") and not same_words("", "") and not same_words("a b", "a")


class _Speech:
    """Feeds a voice detector with loud and silent blocks; the 'transcript' is whatever was said so far."""

    RATE = 16000

    def __init__(self, usual_ms=700):
        self.vad = _VADState(self.RATE, silence_ms=usual_ms)
        self.events, self.text, self.reads, self.now = [], "", 0, 0.0
        self.live = _LiveReader(
            self.vad, self.RATE, self._read, usual_ms=usual_ms, clock=lambda: self.now,
            on_begin=lambda: self.events.append("begin"),
            on_partial=lambda t: self.events.append(("partial", t)),
            on_pause=lambda t: self.events.append(("pause", t)),
            on_resume=lambda: self.events.append("resume"),
        )  # fmt: skip
        self.quiet(400)

    def _read(self, pcm):
        self.reads += 1
        return self.text

    def _feed(self, ms, level):
        """Returns ms until the utterance ended, or None."""
        block = 20
        for t in range(0, ms, block):
            n = self.RATE * block // 1000
            before = self.vad.progress()
            wave = (np.sin(np.arange(n) * 0.3) * level).astype(np.int16)
            pcm, _level, _speaking = self.vad.feed(wave)
            self.now += block / 1000
            if pcm is not None:
                self.events.append(("final", self.live.final(before[0], before[1])))
                return t + block
            self.live.step()
        return None

    def say(self, text, ms=600):
        self.text = f"{self.text} {text}".strip()
        self._feed(ms, 9000)

    def quiet(self, ms):
        return self._feed(ms, 0)


def test_a_finished_sentence_is_read_once_and_sent_sooner():
    s = _Speech()
    s.say("Export this invoice.")
    waited = s.quiet(2000)
    assert ("pause", "Export this invoice.") in s.events and s.events[-1] == ("final", "Export this invoice.")
    assert waited <= 620
    assert s.events[0] == "begin"


def test_trailing_off_waits_longer():
    s = _Speech()
    s.say("Open Chrome and")
    assert s.quiet(1000) is None  # would have been cut off at 700
    s.say("find my invoice.")
    s.quiet(2000)
    assert s.events[-1] == ("final", "Open Chrome and find my invoice.")
    assert not any(e == ("pause", "Open Chrome and") for e in s.events)


def test_going_on_after_a_pause_is_noticed():
    s = _Speech()
    s.say("Open Chrome.")
    s.quiet(300)
    assert s.events[-1] == ("pause", "Open Chrome.")
    s.say("and find it.")
    assert "resume" in s.events
    s.quiet(2000)
    assert s.events[-1] == ("final", "Open Chrome. and find it.")


def test_a_click_noise_does_not_restart():
    s = _Speech()
    s.say("Open Chrome.")
    s.quiet(300)
    reads = s.reads
    s._feed(40, 9000)
    s.quiet(1200)
    assert "resume" not in s.events and s.reads == reads
    assert s.events[-1] == ("final", "Open Chrome.")


def test_without_live_callbacks_nothing_changes():
    vad = _VADState(16000)
    assert _LiveReader(vad, 16000, lambda p: "", usual_ms=700).enabled is False
    assert threading.active_count() >= 1


def test_a_restarted_session_is_told_what_came_before(run):
    run.model = _Model('done "It is 42."\n')
    run.engine.submit_task("what is the total here")
    run.wait()
    run.finished.clear()
    first = run.model = _Model()
    first.forgot = True  # as Claude reports after a restart
    run.engine.prepare("please analyse the window")
    _until(lambda: first.prompts)
    run.engine.drop_prepared()
    run.model = _Model("done\n")
    run.engine.submit_task("please analyse the window and close it")
    run.wait()
    prompt = run.model.prompts[0]
    assert "User: what is the total here\nYou: It is 42." in prompt and "none of it ran" not in prompt


@pytest.mark.parametrize("kind, processes, forgot", [("claude", 2, True), ("agy", 1, False)])
def test_dropping_a_reply_leaves_a_ready_session(kind, processes, forgot):
    from freefall.providers.base import Message
    from test_regressions import _cli, _CliProc

    mod, provider, delta, result = _cli(kind)
    procs = []

    async def _spawn(*cmd, **kwargs):
        procs.append(_CliProc(delta, result, 0.05))
        return procs[-1]

    async def _go():
        mod._WARM_SESSIONS.clear()
        with patch("asyncio.create_subprocess_exec", side_effect=_spawn):
            gen = provider.stream([Message("user", "u")])

            async def _read():
                async for _ in gen:
                    await asyncio.sleep(30)

            task = asyncio.create_task(_read())
            await asyncio.sleep(0.02)
            provider.unwanted = True
            task.cancel()
            await asyncio.wait({task})
            await gen.aclose()
            assert provider.asked and provider.forgot is forgot and len(procs) == processes
            session = next(iter(mod._WARM_SESSIONS.values()))
            await session.settle()
            assert session.is_alive(asyncio.get_running_loop())
        await mod.reset_warm_sessions()

    asyncio.run(_go())
