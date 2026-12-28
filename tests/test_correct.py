"""Saying something about a job while it runs, and going on after a pause."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from skyhover import correct
from skyhover.correct import More
from test_handover import _Slow, _wait, job  # noqa: F401
from test_job import _Model


@pytest.mark.parametrize("said, change", [
    ("no wait, make that four", True), ("Actually, use the blue one.", True), ("sorry, I meant Friday", True), ("make it bigger", True), ("don't send it", True),
    ("not that one, the other one", True), ("oh no, I said Dana", True), ("send it to Marc instead", True), ("change that to 5 percent", True), ("it should be red", True),
    ("non attends, mets-en quatre", True), ("en fait, prends le bleu", True), ("pas celui-là", True), ("je voulais dire vendredi", True), ("mets le bleu plutôt", True),
    ("open Spotify", False), ("write an email to Dana", False), ("make a chart of the sales", False), ("what is the weather in Paris", False),
    ("search for flights to Rome in the first week of March", False), ("ouvre Word", False), ("find the one from Dana", False),
    ("the blue one", None), ("four copies please", None), ("no problem", None), ("la bleue", None),
])  # fmt: skip
def test_what_words_during_a_job_are_about(said, change):
    assert correct.changes(said) is change


@pytest.mark.parametrize("said, hold", [
    ("wait", True), ("No, wait!", True), ("hold on a second", True), ("attends", True), ("one moment please", True), ("wait for the page to load", False),
    ("wait, make that four", False), ("hold on to the file", False), ("no", False),
])  # fmt: skip
def test_only_wait(said, hold):
    assert correct.holds(said) is hold


@pytest.mark.parametrize("said, more", [
    ("and answer Dana", True), ("the one from Friday", True), ("to Marc and Julie", True), ("et envoie-le à Marc", True), ("Dana's email please", True),
    ("open Spotify", False), ("write a new report about the sales of last week", False), ("ouvre Word", False),
])  # fmt: skip
def test_what_goes_on_with_the_sentence_before(said, more):
    assert correct.goes_on(said) is more


def test_nothing_is_lost_between_threads():
    more = More()
    assert not more.add("too early")
    more.begin()
    assert more.add("one") and not more.close() and more.waiting
    task, told = more.take("draw a box", lambda text: "?")
    assert task.startswith("draw a box") and '"one"' in task and '"one"' in told and "?" not in told.splitlines()[-1]
    assert more.close() and not more.add("too late") and more.end() == []
    more.begin()
    more.add("and a circle", goes_on=True, spoken=True)
    assert more.take("draw a box", lambda text: f"heard {text}")[0] == "draw a box and a circle"
    more.add("last words")
    assert more.end() == ["last words"]


# In a running job -------------------------------------------------------------------------------


def test_a_correction_drops_the_planned_steps_and_keeps_the_job(job):  # noqa: F811
    engine = job.engine
    model = _Slow("move 1 1\nmove 2 2\nmove 3 3\ndone\n", "move 4 4\ndone\n", between=lambda line: engine.tell("no wait, make that four", spoken=True) if line == "move 1 1" else None)
    job.begin(model, "draw three boxes on the page")
    ok, commands = job.wait()
    assert ok and commands == ["move 1 1", "move 4 4", "done"], "what was done stays, what was planned is dropped"
    prompt = model.prompts[1]
    assert '"no wait, make that four"' in prompt and "draw three boxes on the page" in prompt and "HEARD BY VOICE" in prompt and "move 1 1" in prompt
    assert [k for k, _ in job.events].count("end") == 1


class _Silent(_Model):
    """Thinks without a word until it is interrupted."""

    cancelled = False

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        if len(self.prompts) == 1:
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        yield self.replies.pop(0)


def test_a_silent_model_is_interrupted_at_once(job):  # noqa: F811
    model = _Silent("move 7 7\ndone\n")
    job.begin(model)
    _wait(lambda: model.prompts)
    time.sleep(0.05)
    began = time.monotonic()
    assert job.engine.tell("and make it blue", goes_on=True)
    ok, commands = job.wait()
    assert ok and commands == ["move 7 7", "done"] and time.monotonic() - began < 2
    assert model.cancelled and model.keep_warm, "the conversation with the model is kept"
    assert "tidy my desktop up and make it blue" in model.prompts[1]


def test_stop_still_stops_a_silent_model(job):  # noqa: F811
    model = _Silent("move 7 7\ndone\n")
    job.begin(model)
    _wait(lambda: model.prompts)
    time.sleep(0.05)
    job.engine.tell("make it blue")
    job.engine.stop("Stopped")
    assert job.wait()[0] is False and job.events[-1][1]["text"] == "Stopped"


def test_a_word_just_before_the_end_still_counts(job):  # noqa: F811
    engine = job.engine
    model = _Slow("move 1 1\ndone\n", "move 2 2\ndone\n", between=lambda line: line == "move 1 1" and engine.tell("actually, move it more"))
    job.begin(model)
    assert job.wait() == (True, ["move 1 1", "move 2 2", "done"])
    assert not engine.tell("make it red"), "the job is over"


def test_a_correction_into_an_open_microphone_makes_it_careful(job):  # noqa: F811
    asked = []

    async def _no(what, _why):
        asked.append(what)
        return False

    engine = job.engine
    engine.cb.on_approval = _no
    model = _Slow("move 1 1\nmove 2 2\n", "press ctrl+w\ndone\n", between=lambda line: line == "move 1 1" and engine.tell("no, close it", careful=True))
    job.begin(model)
    job.wait()
    assert len(asked) == 1, "asking was off, but somebody else may have said that"
