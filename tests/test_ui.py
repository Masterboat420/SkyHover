"""The island, Formation, the settings window and the controller between them and the engine."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from skyhover.config import SkyHoverSettings, short_model
from skyhover.engine import SkyHoverEngine
from skyhover.formation import Flight, FormationView
from skyhover.memory import MemoryStore
from skyhover.overlay import ScreenOverlay
from skyhover.ui import SkyHoverUI, end_message
from skyhover.workflows import WorkflowStore
from test_skyhover import _make_frame


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(app, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("skyhover.ui.list_input_devices", lambda: [])
    settings = SkyHoverSettings(provider="fake:demo", mode="dry-run", setup_done=True, _path=tmp_path / "s.json")
    store = WorkflowStore(tmp_path / "wf.json")
    engine = SkyHoverEngine(
        settings=settings,
        workflows=store,
        memory=MemoryStore(tmp_path / "m.json"),
        frame_provider=lambda seq: _make_frame(),
        install_hooks=False,
        log_path=tmp_path / "log",
    )
    monkeypatch.setattr(engine, "warm_up_provider", lambda *a: None)
    ui = SkyHoverUI(
        settings=settings, workflows=store, overlay=ScreenOverlay(), engine=engine,
        enable_hotkey=False, enable_tray=False, keys_path=tmp_path / "k.json",
    )  # fmt: skip
    ui.island._anim.setDuration(0)
    ui.show()
    yield ui
    engine.shutdown()
    ui.close()


def _until(app, condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert condition()


def _click(island, pos: QPointF, to: QPointF | None = None) -> None:
    def send(kind, at, buttons):
        event = QMouseEvent(kind, at, island.mapToGlobal(at), Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(island, event)

    send(QEvent.Type.MouseButtonPress, pos, Qt.MouseButton.LeftButton)
    if to is not None:
        send(QEvent.Type.MouseMove, to, Qt.MouseButton.LeftButton)
        pos = pos if to is None else to
    send(QEvent.Type.MouseButtonRelease, pos, Qt.MouseButton.NoButton)


def test_click_opens_ask_and_enter_runs_it(app, ui):
    island = ui.island
    assert island.state == "rest"
    _click(island, island.panel.center())
    assert island.state == "ask"
    QTest.keyClicks(island.input, "scroll down")
    assert [r.suggestion.title for r in island.rows] == ["Do this now"]
    QTest.keyClick(island.input, Qt.Key.Key_Return)
    _until(app, lambda: island.state == "tick")
    assert island.result == (True, "") and island.tick_label.full_text() == "Done"
    assert island.work_title.full_text() == "scroll down"
    _click(island, island.panel.center())  # ready again at once, without waiting for the tick to go
    assert island.state == "ask"
    assert [r.suggestion.title for r in island.rows] == ["scroll down"]  # asked earlier
    QTest.keyClick(island.input, Qt.Key.Key_Escape)
    assert island.state == "rest"


def test_workflows_and_commands_are_suggested(app, ui):
    ui.workflows.save_workflow("Send invoices", ["move 1 1"])
    ui.open_ask()
    island = ui.island
    island.input.setText("invo")
    assert [r.suggestion.title for r in island.rows] == ["Do this now", "Send invoices"]
    QTest.keyClick(island.input, Qt.Key.Key_Down)
    assert island.selected == 1
    QTest.keyClick(island.input, Qt.Key.Key_Return)
    _until(app, lambda: island.result is not None)
    assert "run workflow Send invoices" == island.work_title.full_text()
    ui.open_ask()
    island.input.setText("/rem")
    QTest.keyClick(island.input, Qt.Key.Key_Return)
    assert island.input.text() == "/remember "
    island.input.setText("/remember tea at four")
    QTest.keyClick(island.input, Qt.Key.Key_Return)
    assert ui.engine.memory.list_entries()[0].summary == "tea at four"
    ui.submit("/nonsense")
    assert island.result[0] is False


@pytest.mark.parametrize("answer", [True, False])
def test_permission_is_answered_once(app, ui, answer):
    got = []
    ui.engine.start()
    threading.Thread(
        target=lambda: got.append(
            asyncio.run_coroutine_threadsafe(ui.engine.cb.on_approval("press ctrl+w", "closes a tab"), ui.engine._loop).result(5)
        )
    ).start()
    _until(app, lambda: ui.island.state == "confirm")
    assert ui.island.confirm_text.text() == "press ctrl+w"
    (ui.island.allow_btn if answer else ui.island.deny_btn).click()
    ui.island.decide(not answer)  # too late, ignored
    _until(app, lambda: got)
    assert got == [answer] and ui.island.state == "rest"


def test_permission_runs_out_as_no(ui):
    answers = []
    ui.island.decided.connect(answers.append)
    ui.island.ask_permission("press ctrl+w", "closes a tab")
    ui.island._confirm_left = 1
    ui.island._confirm_tick()
    assert answers == [False] and not ui.island._confirm_timer.isActive()


def test_stopping_closes_an_open_question(ui):
    ui._on_activity("task", {"title": "x"})
    ui.island.ask_permission("press ctrl+w", "closes a tab")
    ui._on_activity("end", {"ok": False, "text": "Esc pressed twice"})
    assert ui.island.state == "tick" and ui.island.tick_label.full_text() == "Stopped"


def test_helpers_show_as_cards_then_paths(ui):
    island = ui.island
    ui._on_activity("task", {"title": "Plan"})
    small = island.target().height()
    ui._on_activity("helper", {"id": 1, "model": "claude-code:sonnet", "task": "q1", "standalone": False})
    assert island.cards_box.count() == 1 and island.target().height() > small
    island.toggle_formation()
    assert not island.formation.isHidden() and island.cards.isHidden()
    ui._on_activity("helper_done", {"id": 1, "ok": True, "text": "42"})
    assert island.flight.helpers[0].text == "42"
    ui._on_activity("end", {"ok": True, "text": "ok"})
    ui._on_activity("helper_done", {"id": 9, "ok": False, "text": "late"})  # after the end: harmless


def test_a_single_helper_reports_by_itself(ui):
    ui._on_activity("helper", {"id": 4, "model": "claude-code:sonnet", "task": "q", "standalone": True})
    ui._on_activity("helper_done", {"id": 4, "ok": True, "text": "The answer"})
    assert ui.island.result == (True, "The answer")


def test_dragging_moves_and_remembers_the_island(ui, tmp_path):
    island = ui.island
    before, at = island.pos(), island.panel.center()
    _click(island, at, at + QPointF(-120, 90))
    assert island.state == "rest", "a drag is not a click"
    assert island.pos() != before
    assert SkyHoverSettings.load(tmp_path / "s.json").island_pos == ui.settings.island_pos != []
    island.place((-9999, -9999))  # that screen is gone
    assert island.pos() == before


def test_every_state_fits_its_text(app, ui):
    """No label in any state may be cut off or squeezed below the height it needs."""
    island, long = ui.island, "word " * 80
    ui.settings.subagents_enabled = True
    ui._refresh_status()

    def check(name):
        island.sync(animate=False)
        app.processEvents()
        assert island.state == name
        page = island.pages[name]
        assert island.target().right() < island.width() and island.target().bottom() < island.height()
        for w in page.findChildren(QLabel):
            if w.isVisible() and w.text():
                need = w.heightForWidth(w.width()) if w.wordWrap() else w.fontMetrics().height()
                assert w.height() >= min(need, w.fontMetrics().height()), (name, w.text())
                if w.wordWrap() and w.text() != long:
                    assert w.height() >= need - 1, (name, w.text(), w.height(), need)

    check("rest")
    ui.open_ask()
    island.input.setText("/")
    check("ask")
    ui.close_ask()
    ui._on_activity("task", {"title": long})
    check("work")
    island.ask_permission(long, "closes a tab")
    assert "more characters" in island.confirm_text.text() and island.confirm_text.toolTip() == long
    check("confirm")
    island.ask_permission("press ctrl+w", "closes a tab")
    check("confirm")
    ui._on_activity("end", {"ok": True, "text": long})
    check("result")
    ui._on_activity("end", {"ok": True, "text": ""})
    check("tick")


def test_flight_lanes_and_positions(app):
    flight = Flight()
    flight.step("a")
    flight.send(1, "Sonnet", "x")
    flight.send(2, "Sonnet", "y")
    assert [h.lane for h in flight.helpers] == [-1, 1]
    flight.finish(1, True, "done")
    flight.finish(1, True, "twice")
    flight.finish(99, True, "unknown")
    assert flight.now == 2
    flight.step("b")
    flight.send(3, "Sonnet", "z")
    assert flight.helpers[2].lane == -1  # free again
    assert [h.id for h in flight.running()] == [2, 3]
    view = FormationView(flight)
    view.resize(780, 240)
    view.refresh(instant=True)
    first, second = view.x_of(1), view.x_of(3)
    assert first < second < view.lead_x
    assert view.helper_at(QPointF(view.lead_x, 120 + 48)).id == 2
    for n in range(60):  # a long run keeps drawing without trouble
        flight.step(str(n))
        flight.send(100 + n, "Sonnet", "t")
        if n % 2:
            flight.finish(100 + n, n % 3 == 0, "r")
    view.active = True
    view.refresh(instant=True)
    assert not view.grab().isNull()


def test_settings_change_what_is_saved(ui, tmp_path):
    w = ui.window

    def saved():
        return SkyHoverSettings.load(tmp_path / "s.json")

    assert w.sub_model_row.isHidden()
    w.helpers_switch.setChecked(True)
    assert saved().subagents_enabled and not w.sub_model_row.isHidden()
    w.model_combo.pick("claude-code:opus")
    w.sub_model_combo.pick("claude-code:sonnet")
    w.max_helpers_combo.pick(2)
    assert (saved().provider, saved().subagent_provider, saved().max_helpers) == ("claude-code:opus", "claude-code:sonnet", 2)
    assert ui.island.models_btn.text() == "Opus, with Sonnet helpers"
    w.mode_combo.pick("drive")
    w.safety_switch.setChecked(False)
    assert saved().safety_mode == "yolo" and ui.island.rest_note.text() == "Won't ask"
    w.safety_switch.setChecked(True)
    assert saved().safety_mode == "safety" and ui.island.rest_note.isHidden()
    w.blocked_edit.setText("bank, , secret.exe ")
    w.blocked_edit.editingFinished.emit()
    assert saved().cache_blocked_apps == ["bank", "secret.exe"]
    w.custom_label.setText("Mine")
    w.custom_spec.setText("ollama:mine")
    w.add_model_btn.click()
    assert w.model_combo.findData("ollama:mine") >= 0 and ["Mine", "ollama:mine"] in saved().model_presets
    w.key_edits["OPENAI_API_KEY"].setText("k")
    os.environ.pop("OPENAI_API_KEY", None)
    w.save_keys_btn.click()
    assert '"OPENAI_API_KEY": "k"' in (tmp_path / "k.json").read_text()
    os.environ.pop("OPENAI_API_KEY", None)


def test_opening_the_ui_changes_no_settings(ui, tmp_path):
    assert not (tmp_path / "s.json").exists()


def test_a_model_missing_from_the_list_is_kept(ui):
    ui.settings.provider = "ollama:special"
    ui._fill_models()
    assert ui.window.model_combo.currentData() == "ollama:special" == ui.settings.provider


def test_words_for_people():
    assert short_model("claude-code:sonnet") == "Sonnet"
    assert short_model("antigravity:gemini-4-hydrogen-low") == "Hydrogen"
    assert short_model("chatgpt:") == "Codex"
    assert end_message("User took over input (mouse_down)") == "I stopped because you used the mouse or keyboard."
    assert end_message("All sent") == "All sent"


def test_an_answer_stays_but_never_blocks_the_next_request(ui):
    ui._on_activity("task", {"title": "What is the total?"})
    ui._on_activity("end", {"ok": True, "text": "The total is 9,150."})
    assert ui.island.state == "result"
    _click(ui.island, ui.island.panel.center())
    assert ui.island.state == "ask" and ui.island.result is None


def test_self_test_passes_from_source(tmp_path):
    """The same checks run inside the packaged app after each build."""
    import json
    import subprocess
    import sys

    report = tmp_path / "r.json"
    subprocess.run([sys.executable, "-m", "skyhover.app", "--self-test", str(report)], timeout=90)
    checks = json.loads(report.read_text(encoding="utf-8"))["checks"]
    assert {name: c["detail"] for name, c in checks.items() if not c["ok"]} == {}


def test_memory_switch_in_the_island(ui, tmp_path):
    island = ui.island
    assert island.memory_btn.text() == "Memory off"
    ui.open_ask()
    island.memory_btn.click()
    assert island.memory_btn.text() == "Memory on" and ui.window.memory_switch.isChecked()
    assert SkyHoverSettings.load(tmp_path / "s.json").persistent_memory
    ui.engine.job.add("Core")
    assert (tmp_path / "job.json").exists()
    island.memory_btn.click()
    assert island.memory_btn.text() == "Memory off" and not (tmp_path / "job.json").exists()


def test_the_plan_shows_while_working(ui):
    ui._on_activity("task", {"title": "Build a cube"})
    ui._on_activity("plan", {"progress": (2, 5, "Add the core"), "done": 1, "total": 5})
    ui._on_activity("step", {"text": "Clicking OK"})
    assert ui.island.work_step.full_text() == "2 of 5: Add the core · Clicking OK"
    ui._on_activity("plan", {"progress": None, "done": 5, "total": 5})
    assert ui.island.work_step.full_text() == "Clicking OK"


@pytest.mark.parametrize("answer", [True, False])
def test_a_big_fusion_job_offers_to_connect_first(ui, monkeypatch, answer):
    from skyhover import fusion

    asked, installs = [], []
    monkeypatch.setattr(fusion, "available", lambda: True)
    monkeypatch.setattr(fusion, "connected", lambda: False)
    monkeypatch.setattr(fusion, "installed", lambda: bool(installs))
    monkeypatch.setattr(fusion, "install", lambda: installs.append(1))
    monkeypatch.setattr(ui.engine, "submit_task", lambda text, **how: asked.append(text))
    ui.settings.mode = "drive"
    ui.submit("zoom out in fusion")
    assert asked == ["zoom out in fusion"], "small requests are not interrupted"
    job = "build a mechanism in fusion so every layer can turn"
    ui.submit(job)
    assert ui.island.state == "confirm" and ui.island.confirm_head.text() == "Connect Fusion first?" and len(asked) == 1
    (ui.island.allow_btn if answer else ui.island.deny_btn).click()
    if answer:
        assert installs and "restart Fusion" in ui.island.result[1] and len(asked) == 1
        ui.submit(job)
        assert ui.island.confirm_head.text() == "Fusion isn't connected yet"
    else:
        assert asked[-1] == job and not installs
        ui.submit(job)
        assert len(asked) == 3, "asked only once per session"
    ui.island.ask_permission("press ctrl+w", "closes a tab")
    assert ui.island.confirm_head.text() == "Allow this step?" and ui.island.allow_btn.text() == "Allow once"


def test_long_thinking_shows_in_the_island(ui):
    ui._on_activity("task", {"title": "x"})
    ui._on_activity("thinking", {"text": "Planning, 1 min 12 s"})
    assert ui.island.work_step.full_text() == "Planning, 1 min 12 s" and ui.island.flight.steps == []


def test_time_so_far_and_left_are_shown(ui, tmp_path, monkeypatch):
    now = [100.0]
    island = ui.island
    monkeypatch.setattr(island.pace, "_now", lambda: now[0])

    def later(seconds, done=None, total=4):
        now[0] += seconds
        if done is not None:
            ui._on_activity("plan", {"progress": (done + 1, total, "x") if done < total else None, "done": done, "total": total})
        island._show_pace()
        return island.time_label.text()

    ui._on_activity("task", {"title": "Build"})
    assert later(3) == "", "nothing to track in a quick task"
    assert later(7) == "0:10"
    assert later(0, done=0) == "0:10  ·  time left after this step", "no guess before there is something to go by"
    assert later(60, done=1) == "1:10  ·  about 3 min left"
    assert island.pace.share() == 0.25
    ui.island.ask_permission("x", "y")
    now[0] += 500
    ui.island.decide(True)
    assert later(0) == "1:10  ·  about 3 min left", "waiting for the user is not counted"
    ui._on_activity("thinking", {"text": "No sign from Opus, 50 s", "stalled": True})
    assert "#a85a00" in island.work_step.styleSheet()
    ui._on_activity("step", {"text": "Typing"})
    assert "#a85a00" not in island.work_step.styleSheet()
    ui._on_activity("end", {"ok": True, "text": ""})
    assert not island._pace_timer.isActive()
    assert list(SkyHoverSettings.load(tmp_path / "s.json").step_pace.values()) == [60.0]
    ui._on_activity("task", {"title": "Build again"})
    assert later(5, done=0).endswith("about 4 min left"), "the next job starts with what was learned"
