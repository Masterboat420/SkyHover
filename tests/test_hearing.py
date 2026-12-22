"""Spoken requests: names that recognition gets wrong, and what is done about them."""

from __future__ import annotations

from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.hearing import likeness, note, sound_alikes
from test_job import _Model
from test_regressions import _Run

NAMES = ["Discord", "Tailscale", "Spotify", "Google Chrome", "Autodesk Fusion", "Dana Smith", "Bluebeam", "Calculator", "Calendar", "Notepad"]


@pytest.mark.parametrize(
    "heard, name",
    [
        ("Open disk cord and mute me", "Discord"), ("Open tail scale", "Tailscale"), ("Open spot if I", "Spotify"),
        ("Send it to Danny Smith", "Dana Smith"), ("Open blue bean", "Bluebeam"), ("Open goggle chrome", "Google Chrome"),
    ],
)  # fmt: skip
def test_names_that_sound_alike_are_pointed_out(heard, name):
    assert name in [n for _h, n in sound_alikes(heard, NAMES)]


@pytest.mark.parametrize(
    "text",
    ["Open the invoice and make it bigger", "Search for guitar lessons on YouTube", "Turn the volume down to 30%", "Rename this file to budget 2026",
     "Take a screenshot of the second monitor", "Open Discord", "Qu'est-ce qu'il y a sur mon écran ?", "What is on my screen right now?"],
)  # fmt: skip
def test_ordinary_requests_are_left_alone(text):
    assert sound_alikes(text, NAMES) == []


def test_likeness_and_odd_input():
    assert likeness("Claude", "claude") == 1.0 and likeness("", "x") == 0.0 and likeness("été", "ete") == 1.0
    assert sound_alikes("", NAMES) == [] and sound_alikes("...", NAMES) == []
    assert "ask, quoting what you heard" in note("x", [])


def test_the_model_is_told_only_about_spoken_requests(tmp_path):
    with _Run(tmp_path, safety_mode="yolo", known_names=["Dana Smith"]) as run:
        for spoken in (True, False):
            model = _Model("move 1 1\ndone\n")
            run.finished.clear()
            with patch.object(engine_mod, "resolve_provider", return_value=model):
                run.engine.start()
                run.engine.submit_task("send it to Danny Smith please", spoken=spoken)
                run.wait()
            assert ("[HEARD BY VOICE]" in model.prompts[0]) is spoken
            assert ('"Danny Smith" may be Dana Smith' in model.prompts[0]) is spoken


def test_open_windows_need_less_likeness():
    assert sound_alikes("Switch to the clogged window", ["Claude"]) == [] and sound_alikes("Switch to the clogged window", [], ["Claude"]) == [("clogged", "Claude")]
    assert '"clogged" may be Claude (open now)' in note("Switch to the clogged window", [], ["Claude"])


def test_nothing_is_ever_rewritten(tmp_path):
    """Dictated text, odd names and repeated words reach the model as they were heard."""
    heard = "type ha ha, scroll scroll, then open disk cord for Danny Smith"
    with _Run(tmp_path, safety_mode="yolo", known_names=["Dana Smith", "Discord"]) as run:
        model = _Model("move 1 1\ndone\n")
        with patch.object(engine_mod, "resolve_provider", return_value=model):
            run.engine.start()
            run.engine.submit_task(heard, spoken=True)
            run.wait()
        assert heard in model.prompts[0]


def test_other_readings_from_the_phones_service_reach_the_model(tmp_path):
    assert 'heard as: "open tail scale" / "open scale".' in note("open tale", [], [], ["open tail scale", "open scale"])


def test_a_word_it_did_not_get_is_asked_about_once(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        ends = []
        run.engine.cb.on_activity = lambda kind, data: ends.append(data) if kind == "end" else None
        model = _Model('say "I heard \'open the flurbish\', and I don\'t know what that means. What would you like me to do?"\n')
        with patch.object(engine_mod, "resolve_provider", return_value=model):
            run.engine.start()
            run.engine.submit_task("please open the flurbish and marn it", spoken=True)
            run.wait()
        assert len(model.prompts) == 1 and ends[0]["asks"] and "flurbish" in ends[0]["text"]
