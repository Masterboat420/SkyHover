"""Listening more patiently: long requests, pauses, and words that were heard badly."""

from __future__ import annotations

import numpy as np
import pytest

from skyhover import hearing, voice
from skyhover.voice import Ears, _VADState, shaky_words
from test_open_mic import _quiet, _speech, chat, line, _Ears, _next  # noqa: F401
from test_phone import _until_true, remote, sent  # noqa: F401
from test_routine import _texts, desk  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401

RATE = 16000


# Sound ---------------------------------------------------------------------------------------------


def _feed(vad, *parts):
    out = []
    for part in parts:
        for at in range(0, len(part), 1600):
            pcm, _level, _on = vad.feed(part[at : at + 1600])
            if pcm:
                out.append((len(pcm) / 2 / RATE, vad.cut))
    return out


def test_something_long_is_read_in_parts_at_a_breath():
    vad = _VADState(RATE, silence_ms=700)
    talk = [_quiet(0.5), _speech(10), _quiet(0.3), _speech(9), _quiet(0.3), _speech(3), _quiet(1)]
    parts = _feed(vad, *talk)
    assert [cut for _s, cut in parts] == [True, False] and 19 < parts[0][0] < 20, "cut in the breath after 18 seconds, not in a word"
    assert sum(s for s, _c in parts) > 22.5, "nothing is left out"
    assert _feed(_VADState(RATE), _quiet(0.5), _speech(30), _quiet(2))[0] == (pytest.approx(28, abs=0.3), True), "without a breath, before it is too much"


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def ears():
    clock, got, made = _Clock(), [], []

    def _make(says, **how):
        texts = iter(says)
        e = Ears(RATE, transcribe=lambda pcm, rate: next(texts, ""), turn=None, clock=clock, on_partial=lambda _t: None, on_pause=lambda _t: None,
                 on_transcript=lambda t: got.append(("new", t)), on_goes_on=lambda t: got.append(("more", t)), **how)  # fmt: skip
        e._live.enabled = False
        made.append(e)

        def _say(*parts):
            for part in parts:
                for at in range(0, len(part), 1600):
                    clock.now += 0.1
                    e.feed(part[at : at + 1600])

        e.say, e.got, e.clock = _say, got, clock
        return e

    yield _make
    for e in made:
        e.stop()


def test_a_long_request_arrives_as_one(ears):
    e = ears(["make a table", "with three columns", "and sort it"])
    e.say(_quiet(0.5), _speech(18.5), _quiet(0.3), _speech(18.5), _quiet(0.3), _speech(2), _quiet(1))
    _until_true(lambda: e.got)
    assert e.got == [("new", "make a table with three columns and sort it")]


def test_a_part_with_nothing_after_it_is_not_forgotten(ears):
    e = ears(["one very long sentence"])
    e.say(_quiet(0.5), _speech(18.5), _quiet(0.2))
    _until_true(lambda: e._parts)
    e.clock.now += 3
    _until_true(lambda: e.got)
    assert e.got == [("new", "one very long sentence")]


def test_what_follows_at_once_goes_on_with_it(ears):
    e = ears(["open my email", "and answer Dana", "open Spotify"])
    e.say(_quiet(0.5), _speech(1), _quiet(1.5), _speech(1), _quiet(8), _speech(1), _quiet(1))
    _until_true(lambda: len(e.got) == 3)
    assert e.got == [("new", "open my email"), ("more", "and answer Dana"), ("new", "open Spotify")]


def test_after_skyhover_has_spoken_it_is_an_answer_not_the_rest(ears):
    e = ears(["open my email", "the one from Dana"])
    e.say(_quiet(0.5), _speech(1), _quiet(0.8))
    e.muted = True
    e.say(_quiet(0.5))
    e.muted = False
    e.say(_quiet(0.4), _speech(1), _quiet(1))
    _until_true(lambda: len(e.got) == 2)
    assert e.got[1] == ("new", "the one from Dana")


def test_the_microphone_opened_by_its_name_knows_what_was_said_before(ears):
    e = ears(["and answer Dana"], after=99.5)
    e.say(_quiet(0.5), _speech(1), _quiet(1))
    _until_true(lambda: e.got)
    assert e.got == [("more", "and answer Dana")]


# What becomes of the words -------------------------------------------------------------------------


@pytest.fixture
def busy(app, chat, monkeypatch):  # noqa: F811
    """A job is running, asked for by voice."""
    told = []
    monkeypatch.setattr(chat.engine, "tell", lambda text, **how: told.append((text, how)) or True)
    chat._on_vad_transcript("open my email")
    chat.told = told
    return chat


def _list(ui):  # noqa: F811
    return [w.text for w in ui.routine.list.items]


def test_the_rest_of_a_request_joins_its_job(busy):
    busy._on_goes_on("and answer Dana")
    assert busy.told[0][0] == "and answer Dana" and busy.told[0][1]["goes_on"] and not _list(busy)
    busy._on_goes_on("play some music by Beirut")
    assert _list(busy) == ["play some music by Beirut"] and len(busy.told) == 1, "a request of its own waits its turn"
    busy._on_goes_on("on the second album")
    assert _list(busy) == ["play some music by Beirut on the second album"], "and can be finished there too"
    busy._on_goes_on("then write to Marc")
    assert _list(busy)[1:] == ["write to Marc"]


def test_a_correction_goes_to_the_job_at_once(busy):
    busy._on_vad_transcript("no wait, make that four")
    assert busy.told == [("no wait, make that four", {"goes_on": False, "spoken": True, "careful": False})] and not _list(busy)
    assert "Got it" in busy.island.work_step.full_text()


def test_when_it_is_not_clear_it_asks(app, busy):  # noqa: F811
    busy._on_vad_transcript("the blue one")
    assert busy.island.confirming and "what I'm doing now" in busy.island.confirm_head.text() and not busy.told and not _list(busy)
    busy.island.decide(True)
    assert busy.told[0][0] == "the blue one"
    busy._on_vad_transcript("four copies please")
    busy.island.decide(False)
    assert _list(busy) == ["four copies please"], "words are never lost"


def test_typing_never_asks_which(busy):
    busy.submit("the blue one")
    assert _list(busy) == ["the blue one"] and not busy.island.confirming
    busy.submit("actually, use red")
    assert busy.told[0][0] == "actually, use red"
    busy.open_ask()
    busy.island.input.setText("the green one")
    assert [r.suggestion.title for r in busy.island.rows][:2] == ["Do this after that", "Change this job"]
    busy.island.rows[1].suggestion.run()
    assert busy.told[1][0] == "the green one"


def test_wait_holds_the_job(busy, monkeypatch):
    held = []
    monkeypatch.setattr(busy.engine, "take_over", lambda who="you": held.append(who) or True)
    busy._on_vad_transcript("wait")
    assert held == ["you"] and not _list(busy) and not busy.told


def test_no_wait_to_a_question_refuses_the_step_and_tells_the_job(app, busy):  # noqa: F811
    import asyncio

    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    busy._on_approval("Send the email", "This sends something", (loop, fut))
    busy._on_vad_transcript("no wait, send it to Marc instead")
    loop.run_until_complete(asyncio.sleep(0))
    assert fut.result() is False and busy.told[0][0] == "no wait, send it to Marc instead"
    loop.close()


def test_words_that_came_too_late_are_next(app, busy):  # noqa: F811
    busy._on_activity("late", {"texts": ["and close it"]})
    assert _list(busy) == ["and close it"]


def test_the_phone_says_which_words_go_on(line, app):  # noqa: F811
    remote, page = line  # noqa: F811
    page.send_json({"t": "sound", "do": "open"})
    _until_true(lambda: _Ears.made)
    _Ears.made[0].heard["on_goes_on"]("and answer Dana")
    _until_true(lambda: remote.commands)
    assert remote.commands[-1][1]["more"] is True and remote.commands[-1][1]["text"] == "and answer Dana"


def test_from_the_phone_too(busy):
    busy.phone._on_command("ask", {"text": "and answer Dana", "spoken": True, "open": True, "more": True}, "Fold")
    assert busy.told[0][1]["goes_on"] and busy.told[0][1]["careful"]
    assert [c["who"] for c in busy.phone._chat[-2:]] == ["you", "skyhover"]
    busy.phone._on_command("ask", {"text": "non, prends le bleu", "spoken": True, "open": True}, "Fold")
    assert len(busy.told) == 2


# Words heard badly -----------------------------------------------------------------------------------


def test_shaky_words_from_their_letter_groups():
    tokens = [" send", " it", " to", " Ko", "lo", "wski", ".", " now", "!"]
    sure = np.log([0.99, 0.95, 0.9, 0.8, 0.3, 0.99, 0.4, 0.99, 0.2])
    assert shaky_words(tokens, list(sure)) == ["Kolowski", "now"]
    assert shaky_words([], []) == []


def test_the_model_is_told_and_the_words_stay(monkeypatch):
    monkeypatch.setattr(hearing, "_unsure", hearing.deque(maxlen=16))
    hearing.unsure_of("SkyHover, send it to Kolowski", ["Kolowski"])
    hearing.unsure_of("and to Beirut", ["Beirut"])
    assert hearing.unsure_in("send it to Kolowski and to Beirut") == ["Kolowski", "Beirut"]
    assert hearing.unsure_in("send it to Kolowski") == ["Kolowski"] and hearing.unsure_in("open the mail") == []
    note = hearing.note("send it to Kolowski", [])
    assert 'Heard badly, so perhaps wrong: "Kolowski"' in note and "ask about that word" in note
    assert "Heard badly" not in hearing.note("open the mail", [])


def test_another_speech_model_is_read_the_plain_way(monkeypatch):
    from skyhover import compat

    mod = compat.local_speech()
    monkeypatch.setattr(mod, "_model", None)
    monkeypatch.setattr(mod, "_run", lambda spec, pcm, rate: " plain words ")
    assert voice.understand(b"\0\0" * 9000) == "plain words"
