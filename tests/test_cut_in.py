"""Talking over SkyHover while it speaks."""

from __future__ import annotations

import time

import numpy as np
import pytest

from skyhover.cut_in import begins, cuts_in
from skyhover.voice import Ears, LocalSpeaker
from test_going_on import busy  # noqa: F401
from test_open_mic import _Ears, _next, _quiet, _speech, chat, line  # noqa: F401
from test_phone import _until_true, remote, sent  # noqa: F401
from test_routine import desk  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401

RATE = 16000
SAY = "I found three invoices from Dana, and I put them in the folder called March. Do you want me to send them to your accountant?"


@pytest.mark.parametrize("heard, said", [
    ("I found three invoices from Dana", ""), ("found 3 invoices from Donna and I put them", ""), ("in the folder called March. Do you want me to", ""), ("", ""),
    ("three invoices from Dana wait", "wait"), ("I found three invoices hold on that's the wrong folder", "hold on that s the wrong"),
    ("put them in the folder called actually send it to Julie", "actually send it to julie"), ("the folder called yes", ""), ("folder called March uh huh", ""),
])  # fmt: skip
def test_only_other_words_count(heard, said):
    assert cuts_in(heard, SAY) == said


def test_its_own_stop_is_not_yours():
    text = "Say stop to stop the recording, or wait until it ends."
    assert cuts_in("say stop to stop the recording or wait until", text) == "" == cuts_in("stop", text)


def test_where_it_begins():
    assert begins("hold on that s the wrong folder", ["I", "found", "hold", "on,", "that's", "the", "wrong", "folder."]) == 2


@pytest.fixture
def under():
    """Ears that hear SkyHover say SAY, and after two seconds somebody else."""
    got, clock = [], [50.0]
    heard = [[("invoices", 0.1), ("from", 0.5), ("Dana", 0.9)]]
    ears = Ears(RATE, transcribe=lambda pcm, rate: got.append(("sound", len(pcm) / 2 / RATE)) or "no wait, the other one", turn=None, clock=lambda: clock[0],
                timed=lambda pcm, rate: heard[-1], on_transcript=lambda t: got.append(("new", t)), on_over=lambda t: got.append(("over", t)),
                on_cut_in=lambda: got.append(("hush", "")) or setattr(ears, "muted", False))  # fmt: skip

    def _say(*parts):
        for part in parts:
            for at in range(0, len(part), 1600):
                clock[0] += 0.1
                ears.feed(part[at : at + 1600])

    ears.say, ears.got, ears.heard, ears.clock = _say, got, heard, clock
    ears.say(_quiet(0.5))
    ears.saying, ears.muted = SAY, True
    yield ears
    ears.stop()


def test_it_goes_quiet_and_keeps_every_word(under):
    under.say(_speech(2))
    time.sleep(0.6)
    assert under.got == [], "its own voice changes nothing"
    under.heard.append([("from", 0.1), ("Dana", 0.4), ("no", 1.0), ("wait,", 1.2), ("the", 1.4), ("other", 1.5)])
    under.clock[0] += 1
    under.say(_speech(0.5))
    _until_true(lambda: under.got)
    assert under.got == [("hush", "")]
    under.say(_speech(1), _quiet(1.5))
    _until_true(lambda: len(under.got) == 3)
    assert under.got[2] == ("over", "no wait, the other one")
    assert 2.6 < under.got[1][1] < 4.0, "from just before the first word, not from the beginning"
    under.say(_speech(1), _quiet(1.5))
    _until_true(lambda: len(under.got) == 5)
    assert under.got[4][0] == "new", "the next sentence is an ordinary one"


def test_switched_off_it_hears_nothing(under):
    under.saying = ""
    under.heard.append([("stop", 0.5)])
    under.say(_speech(3))
    time.sleep(0.4)
    assert under.got == []


def test_the_speaker_knows_what_it_is_saying(monkeypatch):
    import threading

    go, seen = threading.Event(), []
    speaker = LocalSpeaker(on_speaking_changed=lambda on: seen.append((on, speaker.saying)))
    monkeypatch.delenv("SKYHOVER_MUTE", raising=False)
    monkeypatch.setattr(LocalSpeaker, "_say", lambda self, *_a: go.wait(3))
    speaker.speak("One moment.")
    speaker.tone("listen")
    speaker.speak("Here it is.")
    assert speaker.saying == "One moment. Here it is." and seen[-1] == (True, "One moment. Here it is.")
    speaker.stop()
    assert speaker.saying == "" and seen[-1] == (False, "")
    go.set()
    speaker.shutdown()


def test_a_yes_over_its_own_voice_does_not_count(app, busy):  # noqa: F811
    import asyncio

    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    busy._on_approval("Send the email", "This sends something", (loop, fut))
    busy._on_over("yes")
    loop.run_until_complete(asyncio.sleep(0))
    assert not fut.done() and busy.island.confirming, "it may have heard its own 'say yes or no'"
    busy._on_vad_transcript("yes")
    loop.run_until_complete(asyncio.sleep(0))
    assert fut.result() is True
    busy._on_over("no wait, send it to Marc")
    assert busy.told[-1][0] == "no wait, send it to Marc"
    loop.close()


def test_the_switch_and_the_wake_word(app, chat, monkeypatch):  # noqa: F811
    told = []
    monkeypatch.setattr(chat.listener, "set_muted", lambda *a: told.append(a), raising=False)
    monkeypatch.setattr(type(chat.speaker), "saying", property(lambda self: "hello there"))
    chat._speaking_changed(True)
    chat.window.cut_switch.setChecked(False)
    chat._speaking_changed(True)
    assert told == [(True, "hello there"), (True, "")] and not chat.settings.cut_in


def test_on_the_phone(line):  # noqa: F811
    remote, page = line  # noqa: F811
    page.send_json({"t": "sound", "do": "open"})
    _until_true(lambda: _Ears.made)
    ears, phone = _Ears.made[0], remote._list()[0]
    phone.speaks_until, phone.saying = time.monotonic() + 30, SAY
    page.send_bytes(_speech(0.1).tobytes())
    _until_true(lambda: ears.fed)
    assert ears.fed[0][1] is True and ears.saying == SAY
    ears.heard["on_cut_in"]()
    assert _next(page, "hush")
    page.send_bytes(_speech(0.1).tobytes())
    _until_true(lambda: len(ears.fed) == 2)
    assert ears.fed[1][1] is False
    ears.heard["on_over"]("yes")
    _until_true(lambda: remote.commands and remote.commands[-1][0] == "ask")
    assert remote.commands[-1][1]["over"] is True
