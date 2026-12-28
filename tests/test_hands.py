"""Its own mouse and keyboard, and staying on one monitor. Windows here are only numbers; nothing real is touched."""

from __future__ import annotations

import asyncio
import threading
import time
import types
from unittest.mock import patch

import pytest
from PIL import Image

import skyhover.beside as beside_mod
import skyhover.engine as engine_mod
from freefall.commands import Command
from freefall.types import DisplayGeometry
from skyhover import hands, uia
from skyhover.hands import Hands, reaches_everywhere
from skyhover.wording import say
from test_regressions import _FakeMonitor, _Run

MINE, THEIRS, NEW, OTHER = 11, 22, 33, 44
yes = lambda hwnd: True  # noqa: E731


@pytest.fixture
def me():
    clock = types.SimpleNamespace(t=100.0)
    h = Hands(lambda: clock.t)
    h.clock = clock
    h.reset(on=True)
    assert h.choose(MINE, exists=yes) == MINE
    return h


def test_their_window_is_never_the_one_to_work_in(me):
    assert me.used("mouse_down", THEIRS) is False and me.beside
    assert me.choose(THEIRS, exists=yes) == MINE
    me.clock.t += 5
    assert me.used("key_down", THEIRS, 0x41) is False and me.choose(THEIRS, exists=yes) == MINE


def test_going_into_its_window_means_they_want_it(me):
    me.used("mouse_down", THEIRS)
    assert me.used("mouse_down", MINE) is True and not me.beside
    assert me.used("mouse_move", 0) is False, "moving the mouse takes nothing from anybody"


def test_while_it_has_the_real_mouse_any_click_is_a_take_over(me):
    me.borrowing = True
    assert me.used("mouse_down", THEIRS) is True


def test_a_window_its_step_opened_is_the_next_one_to_work_in(me):
    me.used("mouse_down", THEIRS)
    me.clock.t += 3
    me.acted()
    assert me.choose(NEW, ours=lambda h: h == NEW, exists=yes) == NEW and me.beside
    # what they type goes on for a moment while it comes forward, and that is not theirs to be blamed for
    assert me.used("key_down", OTHER, 0x41) is False and me.person == THEIRS


def test_one_they_go_to_is_left_alone(me):
    me.acted()
    me.clock.t += 1
    me.used("key_down", MINE, 0x12)  # alt+tab
    assert me.choose(OTHER, exists=yes) == MINE and me.person == OTHER


def test_somebody_who_left_is_not_worked_around(me):
    me.used("mouse_down", THEIRS)
    me.clock.t += hands.AWAY_S + 1
    assert not me.beside


def test_it_waits_for_quiet_hands(me):
    me.used("key_down", THEIRS, 0x41)
    me.clock.t += 0.5
    assert not me.quiet()
    me.clock.t += 0.5
    assert me.quiet()
    me.used("mouse_move", 0)
    assert not me.quiet() and me.keys_quiet


def test_switched_off_it_is_the_front_window_as_before():
    h = Hands()
    assert h.choose(MINE, exists=yes) == MINE and h.choose(THEIRS, exists=yes) == THEIRS
    assert h.used("mouse_down", OTHER) is True and not h.beside


@pytest.mark.parametrize("keys, far", [(["cmd"], True), (["cmd", "d"], True), (["option", "tab"], True), (["rightoption", "tab"], True), (["control", "escape"], True), (["control", "c"], False), (["tab"], False), (["option", "f4"], False)])  # fmt: skip
def test_keys_that_reach_other_monitors(keys, far):
    assert reaches_everywhere(keys) is far


# In the engine ----------------------------------------------------------------------------------


class _Desk:
    """A pretend desktop: which window is in front and where they are."""

    def __init__(self, monkeypatch, engine, front=MINE):
        self.front, self.raised, self.moved, self.gentle, self.windows = front, [], [], [], {MINE: (10, 10, 90, 90), THEIRS: (200, 10, 290, 90)}
        for name, what in {
            "front": lambda: self.front, "usable": lambda h: h in self.windows, "rect_of": lambda h: self.windows.get(h, (0, 0, 0, 0)),
            "to_front": self.raise_, "move_to": self.move, "pointer_at": lambda: (7, 8), "put_pointer": lambda x, y: self.raised.append(("mouse", x, y)),
            "root_at": lambda x, y: self.front, "keyboard_focus": lambda w: 0, "show": lambda h: None, "under_pointer": lambda: self.front,
            "send_click": lambda x, y, w: self.gentle.append((x, y)) or 5 if self.takes else 0, "send_wheel": lambda *a: False,
            "belongs": lambda p, w: False,
        }.items():  # fmt: skip
            monkeypatch.setattr(hands, name, what)
        monkeypatch.setattr(beside_mod, "open_windows", lambda own=(): [(h, f"w{h}", f"app{h}") for h in self.windows])
        monkeypatch.setattr(beside_mod, "process_of", lambda h: h)
        monkeypatch.setattr(beside_mod, "top_window_on", lambda area, own=(): next((h for h in self.windows if hands.inside(h, area)), 0))
        monkeypatch.setattr(uia, "chooser", None)
        self.takes, self.engine = True, engine
        engine._frame_provider, self._frames = None, engine._frame_provider
        engine._safe_capture = lambda seq, zoom=None: self._frames(seq)

    def raise_(self, hwnd, wait_s=0.4):
        self.front = hwnd
        self.raised.append(hwnd)
        return True

    def move(self, hwnd, area):
        self.moved.append((hwnd, area))
        self.windows[hwnd] = (area[0] + 1, area[1] + 1, area[0] + 50, area[1] + 50)
        return True


@pytest.fixture
def desk(tmp_path, monkeypatch):
    if engine_mod.sys.platform != "win32":
        pytest.skip("Windows only")
    with _Run(tmp_path, safety_mode="yolo") as run:
        run.engine.start()
        d = _Desk(monkeypatch, run.engine)
        d.run = run
        yield d


def _do(desk, *cmds, live=True):
    engine = desk.engine

    async def _go():
        executor = engine_mod.Executor(engine._backend_factory(), engine_mod.SessionClock(), live=live)
        out = [await engine._hand([c], executor, desk._frames(1)) for c in cmds]
        engine.hands._watch_until = 0
        return out

    return asyncio.run_coroutine_threadsafe(_go(), engine._loop).result(10)


CLICK = Command("click", {"x": 20, "y": 20}, "click 20 20")
KEYS = Command("press", {"keys": ["control", "s"]}, "press ctrl+s")


def test_beside_somebody_a_click_moves_no_mouse(desk):
    me = desk.engine.hands
    me.reset(on=True)
    me.go(MINE)
    me.used("mouse_down", THEIRS)
    desk.front = THEIRS
    assert _do(desk, CLICK) == [None]
    assert len(desk.gentle) == 1 and desk.run.posted == [] and desk.front == THEIRS


def test_a_shortcut_borrows_the_keyboard_and_gives_everything_back(desk):
    me = desk.engine.hands
    me.reset(on=True)
    me.go(MINE)
    me.used("key_down", THEIRS, 0x41)
    desk.front = THEIRS
    began = time.monotonic()
    assert _do(desk, KEYS) == [None]
    assert time.monotonic() - began >= 0.8, "not in the middle of a word"
    assert [e.key for e in desk.run.posted if e.kind == "key_down"] == ["control", "s"]
    assert desk.raised[0] == MINE and ("mouse", 7, 8) in desk.raised and desk.front == THEIRS and not me.borrowing


def test_a_held_key_keeps_the_loan_until_it_is_let_go(desk):
    engine, me = desk.engine, desk.engine.hands
    me.reset(on=True)
    me.go(MINE)
    me.used("mouse_down", THEIRS)
    desk.front = THEIRS

    async def _go():
        ex = engine_mod.Executor(engine._backend_factory(), engine_mod.SessionClock(), live=True)
        await engine._hand([Command("hold", {"key": "shift"}, "hold shift")], ex, desk._frames(1))
        between = desk.front, me.borrowing
        await engine._hand([Command("release", {"key": "all"}, "release all")], ex, desk._frames(1))
        me._watch_until = 0
        return between

    assert asyncio.run_coroutine_threadsafe(_go(), engine._loop).result(10) == (MINE, True)
    assert desk.front == THEIRS and not me.borrowing and engine._loan is None


def test_nobody_there_means_the_real_mouse_as_before(desk):
    desk.engine.hands.reset(on=True)
    desk.engine.hands.go(MINE)
    assert _do(desk, CLICK) == [None] and desk.gentle == [] and [e.kind for e in desk.run.posted][-1] == "mouse_up"


TWO = [DisplayGeometry(1, 0.0, 0.0, 150.0, 100.0, 1.0, True), DisplayGeometry(2, 150.0, 0.0, 150.0, 100.0, 1.0, False)]


@pytest.fixture
def only_one(desk, monkeypatch):
    monkeypatch.setattr(beside_mod, "list_displays", lambda: TWO)
    monkeypatch.setattr(engine_mod, "list_displays", lambda: TWO)
    desk.engine.settings.display_mode, desk.engine.settings.stay_on_monitor = "1", True
    desk.engine.hands.reset(on=True)
    return desk


def test_only_windows_on_its_monitor_count(only_one):
    engine = only_one.engine
    assert engine.window_to_use(THEIRS) == MINE and engine.window_to_use(MINE) == MINE
    only_one.windows.pop(MINE)
    assert engine.window_to_use(THEIRS) == 0, "better none than one it may not see"
    engine.settings.stay_on_monitor = False
    assert engine.window_to_use(THEIRS) == THEIRS


def test_the_limit_holds_outside_a_job_too(only_one):
    only_one.engine.hands.reset(on=False)
    assert only_one.engine.window_to_use(THEIRS) == MINE


def test_nothing_happens_outside_its_monitor(only_one):
    alt_tab = Command("press", {"keys": ["option", "tab"]}, "press alt+tab")
    with patch.object(beside_mod, "_points", lambda cmd, mapping: [(200.0, 20.0)] if cmd.verb == "click" else []):
        far, keys = _do(only_one, CLICK, alt_tab)
    assert "outside the monitor" in far and "reaches past" in keys and only_one.run.posted == []


def test_typing_with_no_window_there_is_refused(only_one):
    only_one.windows.pop(MINE)
    only_one.front = THEIRS
    with patch.object(uia, "_find_target_hwnd", lambda own=(): 0):
        assert "nowhere to type" in _do(only_one, KEYS)[0]
    assert only_one.run.posted == []


@pytest.mark.parametrize("answer", [True, False])
def test_an_open_window_moves_over_only_with_a_yes(only_one, answer):
    engine, asked = only_one.engine, []

    async def _asked(what, why):
        asked.append(what)
        return answer

    engine.cb.on_approval = _asked
    ok = asyncio.run_coroutine_threadsafe(engine._go_to(THEIRS), engine._loop).result(5)
    assert ok is answer and asked == [say("bring_over", "en", app="App22")]
    assert bool(only_one.moved) is answer and (engine.hands.work == THEIRS) is answer
    assert answer or "stays there" in engine._problem


def test_a_new_window_is_put_on_its_monitor(only_one):
    engine = only_one.engine
    engine._windows_before = {MINE, THEIRS}
    only_one.windows[NEW] = (200, 10, 290, 90)
    asyncio.run_coroutine_threadsafe(engine._settle_open(MINE), engine._loop).result(5)
    engine.hands._watch_until = 0
    assert only_one.moved == [(NEW, (0, 0, 150, 100))] and engine.hands.work == NEW


def test_a_window_the_person_opened_is_not_moved(only_one):
    engine = only_one.engine
    engine.hands.go(MINE)
    engine._windows_before = {MINE, THEIRS}
    engine.hands.used("mouse_down", THEIRS)
    only_one.windows[NEW] = (200, 10, 290, 90)
    only_one.front = NEW
    engine._mind_once()
    assert only_one.moved == [] and engine.hands.work == MINE


def test_without_its_monitor_the_job_does_not_start(only_one):
    ends = []
    only_one.engine.settings.display_mode = "3"
    only_one.engine.cb.on_activity = lambda kind, data: ends.append(data["text"]) if kind == "end" else None
    only_one.run.submit("click export please")
    assert only_one.run.wait()[0] is False and ends == [say("no_monitor", "en")]


def test_the_phone_does_not_widen_the_limit(only_one):
    only_one.engine._display = 2
    assert only_one.engine.monitor_wanted() == "1"
    only_one.engine.settings.stay_on_monitor = False
    assert only_one.engine.monitor_wanted() == "2"


def test_a_covered_window_is_seen_as_if_it_were_on_top(desk, monkeypatch):
    me = desk.engine.hands
    me.reset(on=True)
    me.go(MINE)
    me.used("mouse_down", THEIRS)
    desk.front = THEIRS
    monkeypatch.setattr(hands, "picture_of", lambda h: Image.new("RGB", (80, 80), "red"))
    monkeypatch.setattr(hands, "visible_rect", lambda h: (12, 10, 88, 88))
    seen = desk.engine.as_if_uncovered(Image.new("RGB", (150, 100), "white"), TWO[0])
    assert seen.getpixel((50, 50)) == (255, 0, 0) and seen.getpixel((11, 50)) == (255, 255, 255) == seen.getpixel((120, 50))
    desk.front = MINE
    assert desk.engine.as_if_uncovered(Image.new("RGB", (150, 100), "white"), TWO[0]).getpixel((50, 50)) == (255, 255, 255)


def test_their_clicks_elsewhere_do_not_pause_the_job(tmp_path, monkeypatch):
    seen = []

    class _Spy(_FakeMonitor):
        def __init__(self, killswitch, on_user_input=None, on_kill=None):
            super().__init__(killswitch, on_user_input, on_kill)
            seen.append(on_user_input)

    monkeypatch.setattr(engine_mod, "UserInputMonitor", _Spy)
    monkeypatch.setattr(engine_mod, "in_own_window", lambda kind, own: False)
    where = [THEIRS]
    monkeypatch.setattr(hands, "under_pointer", lambda: where[0])
    with _Run(tmp_path, workflow=["wait 1500"], hooks=True) as run:
        run.submit("run workflow demo")
        until = time.monotonic() + 5
        while not seen and time.monotonic() < until:
            time.sleep(0.01)
        run.engine.hands.go(MINE)
        run.engine._is_acting = True
        seen[0]("mouse_down", None, time.monotonic() + 2)
        assert not run.engine.paused and run.engine.hands.beside and not run.engine.handover.out_of_date
        where[0] = MINE
        seen[0]("mouse_down", None, time.monotonic() + 2)
        assert run.engine.paused
        run.engine.stop()


# The pointer ------------------------------------------------------------------------------------


def test_the_pointer_shows_and_steps_aside():
    from PySide6.QtWidgets import QApplication

    from skyhover.pointer import TIP, Pointer

    app = QApplication.instance() or QApplication([])
    p = Pointer()
    p.show_at(300, 200, "click")
    assert p.isVisible() and (p.pos() + TIP.toPoint()).x() == 300 and not p.grab().isNull()
    helper = threading.Thread(target=p.step_aside)
    helper.start()
    until = time.monotonic() + 2
    while helper.is_alive() and time.monotonic() < until:
        app.processEvents()
    assert not p.isVisible() and not helper.is_alive()
    p.show_at(10, 10, "move")
    p.show_at(0, 0, "gone")
    assert not p.isVisible()
    p.close()
