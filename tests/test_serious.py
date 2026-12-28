"""Paying, signing in and signing ask every time. Everyday steps do not."""

from __future__ import annotations

import types

import pytest

import skyhover.engine as engine_mod
from skyhover import controls, serious
from skyhover.controls import Control
from skyhover.wording import permission, plain_reason
from test_controls import _Program
from test_job import _Model
from test_regressions import _Run


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A web shop with asking before risky steps switched off."""

    def item(role, name, x, **kw):
        return Control(role, name, (x, 40, x + 30, 60), **kw)

    program = _Program(
        monkeypatch, item("Button", "Pay now", 10), item("Edit", "Card number", 48), item("Edit", "CVV", 86), item("Edit", "Username", 124),
        item("Edit", "Password", 162, password=True), item("Button", "Sign in", 200), item("ListItem", "Buy milk", 238),
        item("Button", "Add to cart", 276), item("Button", "Réserver", 314), item("Edit", "Search", 352),
    )  # fmt: skip
    with _Run(tmp_path, safety_mode="yolo") as run:
        asked, answer = [], [True]

        async def _approve(what, why):
            asked.append((what, why))
            return answer[0]

        run.engine.cb.on_approval = _approve

        def _do(*replies, task="please go on"):
            asked.clear()
            run.finished.clear()
            run.posted.clear()
            program.filled.clear()
            monkeypatch.setattr(engine_mod, "resolve_provider", lambda *a: _Model(*replies))
            run.submit(task)
            return run.wait(8)[0]

        yield types.SimpleNamespace(do=_do, asked=asked, answer=answer, run=run, program=program)


@pytest.mark.parametrize("line", ["click #1", "click 20 50", 'click "Pay now"', "click #9"])
def test_paying_asks_with_asking_off(site, line):
    assert site.do(line + "\ndone\n") and len(site.asked) == 1
    assert site.asked[0][1] == "This may cost money."
    site.answer[0] = False
    assert not site.do(line + "\ndone\n") and len(site.asked) == 1 and site.run.posted == []


@pytest.mark.parametrize("line", ["click #7", "click #8", 'set #10 "how to pay a bill"', "click 250 50"])
def test_what_only_looks_like_it_does_not(site, line):
    assert site.do(line + "\ndone\n") and site.asked == []


def test_a_sign_in_is_two_questions_not_three(site):
    assert site.do('set #4 "sam"\nset #5 "hunter2"\nclick #6\ndone\n')
    assert [why for _what, why in site.asked] == ["This signs in somewhere."] * 2
    assert [name for name, _text in site.program.filled] == ["Username", "Password"]
    log = site.run.log_file.read_text(encoding="utf-8")
    assert "hunter2" not in log and '"sam"' not in log


def test_a_yes_to_one_form_is_not_one_to_the_next(site, monkeypatch):
    assert site.do('set #4 "sam"\nset #2 "4111"\nset #3 "123"\nclick #1\ndone\n') and len(site.asked) == 3
    monkeypatch.setattr(engine_mod, "_front_app", lambda own: ("chrome.exe", f"page {len(site.program.filled)}"))
    assert site.do('set #2 "4111"\nset #3 "123"\ndone\n') and len(site.asked) == 2, "another page asks again"


def test_the_next_job_asks_again(site):
    assert site.do('set #5 "hunter2"\ndone\n') and len(site.asked) == 1
    assert site.do('set #5 "hunter2"\ndone\n') and len(site.asked) == 1


def test_no_means_nothing_is_typed(site):
    site.answer[0] = False
    assert not site.do('set #5 "hunter2"\ndone\n') and site.program.filled == [] and site.run.posted == []


@pytest.mark.parametrize("lines, asks", [('type "hunter2"', True), ("press return", True), ("press ctrl+c", False)])
def test_keys_are_judged_by_where_they_go(site, monkeypatch, lines, asks):
    on = Control("Edit", "Password", (0, 0, 9, 9), password=True) if "type" in lines else Control("Button", "Place order", (0, 0, 9, 9))
    monkeypatch.setattr(controls.shared, "focused", lambda: on)
    assert site.do(lines + "\ndone\n") and bool(site.asked) is asks


def test_a_table_is_typed_without_a_question(site):
    site.program.items = [c for c in site.program.items if not c.password]
    assert site.do('type "Name\\tPrice\\tTotal"\ndone\n') and site.asked == []


def test_locking_the_pc_is_asked_and_not_refused(site):
    assert site.do("press win+l\ndone\n", task="please lock it") and len(site.asked) == 1 and "locks" in site.asked[0][1]


def test_nobody_there_means_no(site):
    site.run.engine.cb.on_approval = None
    assert not site.do("click #1\ndone\n") and site.run.posted == []


def test_reasons_in_words_people_use():
    assert serious.kind_of("always asks: credentials: password field") == "sign_in" and serious.kind_of("risk 0.8 >= 0.6") == ""
    assert plain_reason("always asks: payment: button \"Pay\"", "fr") == "Ça peut coûter de l'argent."
    step = types.SimpleNamespace(verb="el_press", args={"element": {"title": "Payer"}}, raw="click #1")
    assert permission(step, "always asks: payment: x", "fr") == "Est-ce que je peux cliquer sur « Payer » ? Ça peut coûter de l'argent. Dis oui ou non."
