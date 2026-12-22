"""Looking at the result before saying done."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pytest

import skyhover.engine as engine_mod
from test_job import _Model
from test_regressions import _Run

SAME, OTHER = np.zeros((40, 60, 3), np.uint8), np.full((40, 60, 3), 9, np.uint8)


@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "UNCHANGED_PX", 5)
    with _Run(tmp_path, safety_mode="yolo", check_results="auto", hard_model="") as run:
        run.events = []
        run.engine.cb.on_activity = lambda kind, data: run.events.append((kind, data))

        def _ask(task, *replies, pictures=(SAME, OTHER), remote=False, **settings):
            for name, value in settings.items():
                setattr(run.engine.settings, name, value)
            left = list(pictures)
            run.engine._picture = lambda: left.pop(0) if len(left) > 1 else left[0]
            run.finished.clear()
            model = _Model(*replies)
            with patch.object(engine_mod, "resolve_provider", return_value=model):
                run.engine.start()
                run.engine.submit_task(task, remote=remote)
                ok, commands = run.wait()
            return ok, commands, model, run.events[-1][1]

        yield _ask


def test_a_quick_step_that_shows_is_done_at_once(ask):
    ok, commands, model, end = ask("please click export", "move 1 1\nclick 5 5\ndone\n")
    assert ok and len(model.prompts) == 1 and "checked" not in end and end["text"] == ""


def test_steps_without_any_effect_are_noticed(ask):
    ok, commands, model, end = ask("scroll down this window", "scroll 5 5 0 300\ndone\n", "scroll 30 30 0 300\ndone\n", pictures=(SAME, SAME, SAME, SAME))
    assert ok and "looks exactly as it did before" in model.prompts[1] and commands == ["scroll 5 5 0 300", "scroll 30 30 0 300", "done"]
    ok, _commands, model, end = ask("scroll down this window", "scroll 5 5 0 300\ndone\n", 'checked unsure "The page does not move."\n', pictures=(SAME, SAME))
    assert ok and end["checked"] == "unsure" and end["text"].endswith("The page does not move.") and len(model.prompts) == 2


def test_what_is_not_meant_to_show_may_pass(ask):
    _ok, _commands, model, end = ask("click save please", "click 5 5\ndone\n", 'checked ok "Saving shows nothing."\n', pictures=(SAME, SAME))
    assert end == {"ok": True, "text": "", "asks": False, "checked": "ok"} and len(model.prompts) == 2
    _ok, _commands, model, _end = ask("copy this please", "press ctrl+c\ndone\n", pictures=(SAME, SAME))
    assert len(model.prompts) == 1, "copying never shows"


def test_a_planned_job_is_checked_and_put_right(ask):
    ok, commands, model, end = ask(
        "build the whole thing please",
        'task add "Base"\nclick 1 1\ntask done 1\ndone "It is built."\n',
        "click 2 2\ndone\n",
    )
    assert ok and "[CHECK THE RESULT]" in model.prompts[1] and "every part" in model.prompts[1]
    assert commands == ["click 1 1", "click 2 2", "done"] and end["checked"] == "ok" and end["text"] == "It is built."


@pytest.mark.parametrize("wants, looks", [("never", 1), ("always", 2)])
def test_the_user_decides(ask, wants, looks):
    _ok, _c, model, _end = ask("please click export", "click 5 5\ndone\n", 'checked ok "It opened."\n', check_results=wants)
    assert len(model.prompts) == looks


def test_a_job_from_the_phone_gets_a_look(ask):
    _ok, _c, model, end = ask("please click export", "click 5 5\ndone\n", 'checked ok "It opened."\n', remote=True, ask_new_app="never")
    assert len(model.prompts) == 2 and end["checked"] == "ok"


def test_questions_and_answers_are_not_checked(ask):
    _ok, _c, model, _end = ask("what is on my screen?", 'done "A letter."\n', check_results="always")
    assert len(model.prompts) == 1
    _ok, _c, model, end = ask("email the invoice please", 'click 1 1\ndone "Which Dana?"\n', check_results="always")
    assert len(model.prompts) == 1 and end["asks"]


def test_the_word_checked_means_nothing_before_a_check(ask):
    ok, _c, model, end = ask("please click export", 'click 5 5\nchecked ok "sure"\ndone\n')
    assert ok and "checked" not in end and len(model.prompts) == 1


def test_it_cannot_go_round_for_ever(ask):
    ok, _c, model, _end = ask("build the whole thing please", 'task add "A"\nclick 1 1\ntask done 1\ndone\n', *["click 2 2\ndone\n"] * 9)
    assert ok and len(model.prompts) == 2
