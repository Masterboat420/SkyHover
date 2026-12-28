"""Restarting, shutting down and signing out always need a yes."""

from __future__ import annotations

from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover import power
from skyhover.controls import Control
from test_job import _Model
from test_regressions import _Run
from test_ui import _until, app, ui  # noqa: F401


@pytest.mark.parametrize("name, app_name, kind", [
    ("Restart", "setup.exe", "restart"), ("Restart now", "SystemSettings.exe", "restart"), ("Shut down", "StartMenuExperienceHost.exe", "off"),
    ("Update and restart", "StartMenuExperienceHost.exe", "restart"), ("Update and shut down", "explorer.exe", "off"), ("Shut down anyway", "LogonUI.exe", "off"),
    ("Sign out", "explorer.exe", "out"), ("Sleep", "StartMenuExperienceHost.exe", "sleep"), ("Redémarrer", "explorer.exe", "restart"),
    ("Arrêter", "StartMenuExperienceHost.exe", "off"), ("Neu starten", "explorer.exe", "restart"), ("Restart your computer", "chrome.exe", "restart"),
    ("Sign out", "chrome.exe", ""), ("Arrêter", "vlc.exe", ""), ("Sleep", "notepad.exe", ""), ("Restart level", "game.exe", ""),
    ("How to restart a router", "chrome.exe", ""), ("Restarted.docx", "explorer.exe", ""), ("Shut down report.pdf", "explorer.exe", ""), ("Power", "StartMenuExperienceHost.exe", ""), ("", "explorer.exe", ""),
])  # fmt: skip
def test_which_buttons_switch_the_pc_off(name, app_name, kind):
    assert power.switches_off(name, app_name) == kind


def test_the_old_dialog_and_the_menu_with_letters():
    assert power.switches_off("OK", "explorer.exe", "Shut Down Windows") == "off"
    assert power.switches_off("Cancel", "explorer.exe", "Shut Down Windows") == ""
    menu = power.Menu()
    assert [menu.risky(k) for k in ("cmd+x", "u", "r")] == [False, False, True]
    menu = power.Menu()
    assert [menu.risky(k) for k in ("cmd+x", "i", "return", "r", "ctrl+x", "u", "u")] == [False] * 7


@pytest.fixture
def job(tmp_path, monkeypatch):
    with _Run(tmp_path, safety_mode="yolo") as run:
        run.asked, run.answer = [], False

        async def _ask(what, why):
            run.asked.append((what, why, run.engine.are_you_sure))
            return run.answer

        run.engine.cb.on_approval = _ask

        def _do(lines, *, answer=False, under=None, focus="", app_name="explorer.exe", title="Start", **how):
            run.answer, run.finished[:], run.asked[:], run.posted[:] = answer, [], [], []
            monkeypatch.setattr(engine_mod, "_front_app", lambda exclude: (app_name, title))
            monkeypatch.setattr(engine_mod, "focused_control", lambda: ("button", focus, ""))
            monkeypatch.setattr("skyhover.controls.shared.at", lambda x, y: (Control("Button", under, (0, 0, 9, 9)), 1) if under else None)
            with patch.object(engine_mod, "resolve_provider", return_value=_Model(lines)):
                run.engine.start()
                run.engine.submit_task("please get this machine ready for the day", **how)
                return run.wait()

        run.do = _do
        yield run


@pytest.mark.parametrize("lines, seen", [
    ("click 50 50\ndone\n", {"under": "Restart"}), ("press enter\ndone\n", {"focus": "Shut down"}), ("press win+x\npress u\npress r\ndone\n", {}),
    ("press enter\ndone\n", {"title": "Shut Down Windows"}), ('type "\\n"\ndone\n', {"focus": "Sign out"}),
])  # fmt: skip
def test_it_asks_even_when_asking_is_off(job, lines, seen):
    ok, done = job.do(lines, **seen)
    before = len(job.posted)
    assert len(job.asked) == 1 and job.asked[0][2] and not ok and "done" not in done
    ok, done = job.do(lines, answer=True, **seen)
    assert ok and len(job.asked) == 1 and len(job.posted) > before, "one yes is enough, and then it is done"


def test_other_steps_are_as_before(job):
    ok, _ = job.do("click 50 50\npress enter\npress ctrl+x\npress r\ndone\n", under="Save", focus="Save", app_name="notepad.exe", title="notes")
    assert ok and not job.asked


def test_a_risky_name_is_noticed_without_a_list_of_controls(job):
    job.engine.settings.safety_mode = "safety"
    ok, _ = job.do("click 50 50\ndone\n", under="Pay now", app_name="chrome.exe", title="Shop")
    assert not ok and len(job.asked) == 1 and not job.asked[0][2]
    ok, _ = job.do("click 50 50\ndone\n", under="Show details", app_name="chrome.exe", title="Shop")
    assert ok and not job.asked


def test_the_card_says_are_you_sure(app, ui):  # noqa: F811
    import asyncio

    ui.engine.start()
    ui.engine._remote = True
    answer = asyncio.run_coroutine_threadsafe(ui.engine._sure("restart"), ui.engine._loop)
    _until(app, lambda: ui.island.confirming)
    assert ui.island.confirm_head.text() == "Are you sure?" and ui.island.confirm_text.text() == "Restart the PC"
    assert ui.phone._question["title"] == "Are you sure?" and "loses the connection" in ui.phone._question["reason"]
    ui.island.decide(True)
    _until(app, answer.done)
    assert answer.result() is True
