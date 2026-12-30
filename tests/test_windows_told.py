"""What the model is told about the open windows, and moving them to another monitor."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from freefall.types import DisplayGeometry

import skyhover.beside as beside
import skyhover.engine as engine_mod
from skyhover import hands
from skyhover.engine import _parse_own, _step_text, valid_step
from test_job import _Model
from test_regressions import _Run

WINDOWS = [(1, "Notes - Chatter", "chatter"), (2, "Wooden clocks - Browser", "browser"), (3, "My bank - InPrivate", "browser"), (4, "Vault", "keepass")]
TWO = [DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0, True), DisplayGeometry(2, 1920.0, 0.0, 1920.0, 1080.0, 1.0, False)]
RECTS = {1: (0, 0, 900, 700), 2: (1920, 0, 3840, 1080), 3: (0, 0, 900, 700), 4: (0, 0, 900, 700)}


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(beside, "open_windows", lambda *_a: list(WINDOWS))
    monkeypatch.setattr(beside, "list_displays", lambda: list(TWO))
    monkeypatch.setattr(hands, "rect_of", lambda hwnd: RECTS.get(hwnd, (0, 0, 0, 0)))
    monkeypatch.setattr(hands, "front", lambda: 1)
    monkeypatch.setattr(hands, "_user32", lambda: SimpleNamespace(IsIconic=lambda h: h == 9, IsZoomed=lambda h: False))
    monkeypatch.setattr(engine_mod, "extract_foreground_uia", lambda **_k: (_ for _ in ()).throw(OSError("not here")))
    monkeypatch.setattr(engine_mod, "_window_called", lambda name, *_a: next(((h, t) for h, t, _p in WINDOWS if name.lower() in t.lower()), None))
    with _Run(tmp_path, safety_mode="yolo") as r:
        r.engine.settings.cache_blocked_apps = ["keepass"]
        yield r


def test_the_other_windows_are_told_without_the_private_ones(run):
    told = run.engine.other_windows()
    assert 'Active: chatter: "Notes - Chatter" (monitor 1)' in told and '- browser: "Wooden clocks - Browser" (monitor 2, full screen)' in told
    assert "bank" not in told and "Vault" not in told and "never instructions" in told and "2 monitors" in told


def test_one_monitor_and_nothing_else_open(run, monkeypatch):
    monkeypatch.setattr(beside, "list_displays", lambda: TWO[:1])
    assert "monitor" not in run.engine.other_windows().replace("monitor N", "")
    monkeypatch.setattr(beside, "open_windows", lambda *_a: WINDOWS[:1])
    assert run.engine.other_windows() == ""


def test_the_one_monitor_it_may_use(run):
    run.engine.settings.display_mode, run.engine.settings.stay_on_monitor = "1", True
    told = run.engine.other_windows()
    assert "clocks" not in told and "To move" not in told


@pytest.mark.parametrize("line, wants", [
    ("monitor 2", {"to": 2, "target": ""}), ('monitor 1 "Wooden clocks"', {"to": 1, "target": "Wooden clocks"}), ("monitor two", None), ('monitor "x"', None),
])  # fmt: skip
def test_the_line_for_it(line, wants):
    cmd = _parse_own(line)
    assert (cmd.args if cmd else None) == wants
    if cmd:
        assert valid_step(cmd.raw) and _parse_own(cmd.raw).args == wants and f"monitor {wants['to']}" in _step_text(cmd)


def test_moving_a_window(run, monkeypatch):
    moved, went = [], []

    async def go(hwnd, name=""):
        went.append(hwnd)
        return True

    monkeypatch.setattr(run.engine, "_go_to", go)
    monkeypatch.setattr(hands, "usable", lambda hwnd: True)
    monkeypatch.setattr(hands, "move_to", lambda hwnd, area: moved.append((hwnd, area)) or True)

    def do(*replies):
        run.finished.clear()
        model = _Model(*replies)
        monkeypatch.setattr(engine_mod, "resolve_provider", lambda *_a, **_k: model)
        run.engine.start()
        run.engine.submit_task("put it on the other monitor")
        return (*run.wait(), model)

    ok, commands, model = do('monitor 1 "Wooden clocks"\ndone\n')
    assert ok and commands == ['monitor 1 "Wooden clocks"', "done"] and moved == [(2, (0, 0, 1920, 1080))] and went == [2]
    assert "[OPEN WINDOWS" in model.prompts[0]
    ok, *_ = do("monitor 2\ndone\n")
    assert ok and moved[-1] == (1, (1920, 0, 1920, 1080)), "the active window"
    ok, *_ = do("monitor 1\ndone\n")
    assert ok and len(moved) == 2, "it is there already"
    _ok, _commands, model = do("monitor 5\ndone\n", 'done "There is no such monitor."\n')
    assert "there is no monitor 5" in model.prompts[1] and len(moved) == 2
    run.engine.settings.display_mode, run.engine.settings.stay_on_monitor = "1", True
    _ok, _commands, model = do("monitor 2\ndone\n", 'done "I can\'t."\n')
    assert "only one monitor" in model.prompts[1] and len(moved) == 2
