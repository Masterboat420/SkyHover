"""Going back after a job: nothing is ever lost on the way."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
import skyhover.undo as undo_mod
from skyhover.undo import KEEP_JOBS, SafetyNet, document_in, listing, wants_undo
from test_job import _Model
from test_regressions import _Run
from test_ui import _until, app, ui  # noqa: F401


@pytest.fixture
def desk(tmp_path):
    home = tmp_path / "Desktop"
    for name in ("a.txt", "b.pdf", "photos/one.jpg", "photos/two.jpg", "old/note.md"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(name)
    return home


@pytest.fixture
def net(tmp_path, desk):
    net = SafetyNet(tmp_path / "undo", folders=lambda: [desk], documents=lambda: [desk / "a.txt"])
    net.begin("tidy my desktop")
    return net


def _files(home: Path) -> dict[str, str]:
    return {p.relative_to(home).as_posix(): p.read_text() for p in home.rglob("*") if p.is_file()}


def test_files_go_back_where_they_were(net, desk):
    before = _files(desk)
    net.protect("Desktop")
    (desk / "Documents").mkdir()
    os.rename(desk / "a.txt", desk / "Documents" / "a.txt")
    os.rename(desk / "b.pdf", desk / "Documents" / "bill.pdf")
    os.rename(desk / "photos", desk / "Documents" / "pictures")
    changes = net.finish()
    assert len(changes.moved) == 3, "a folder counts once, not with everything in it"
    assert net.describe(changes) == "put 3 files and folders back where they were"
    ok, said = net.undo()
    assert ok and said == "3 files and folders are back where they were." and _files(desk) == before
    assert not (desk / "Documents").exists() and net.last() is None and net.undo()[0] is False


def test_a_taken_place_is_never_overwritten(net, desk):
    net.protect("")
    os.rename(desk / "a.txt", desk / "old" / "a.txt")
    net.finish()
    (desk / "a.txt").write_text("something new")
    ok, said = net.undo()
    assert not ok and "a.txt" in said and (desk / "a.txt").read_text() == "something new" and (desk / "old" / "a.txt").exists()


def test_folders_with_new_things_in_them_stay(net, desk):
    net.protect("")
    (desk / "Sorted").mkdir()
    os.rename(desk / "a.txt", desk / "Sorted" / "a.txt")
    net.finish()
    (desk / "Sorted" / "mine.txt").write_text("x")
    assert net.undo()[0] and (desk / "Sorted" / "mine.txt").exists() and (desk / "a.txt").exists()


def test_a_document_comes_back_and_the_present_one_is_kept(net, desk, tmp_path):
    net.protect("a.txt - Notepad")
    net.protect("a.txt - Notepad")
    time.sleep(0.02)
    (desk / "a.txt").write_text("spoiled by the job")
    changes = net.finish()
    assert len(changes.copies) == 1 and "earlier version of “a.txt”" in net.describe(changes)
    ok, said = net.undo()
    assert ok and "close it without saving" in said and (desk / "a.txt").read_text() == "a.txt"
    assert [p.read_text() for p in (tmp_path / "undo").rglob("present-*")] == ["spoiled by the job"]


def test_a_job_that_changed_nothing_offers_nothing(net, desk):
    net.protect("a.txt - Notepad")
    net.finish()
    assert net.last() is None


def test_too_many_files_or_a_missing_folder_are_no_problem(desk, tmp_path, monkeypatch):
    assert listing([tmp_path / "nowhere"]) == {}
    monkeypatch.setattr(undo_mod, "MOST_FILES", 2)
    assert listing([desk]) is None
    net = SafetyNet(tmp_path / "undo", folders=lambda: [desk], documents=lambda: [])
    net.begin("x")
    net.protect("")
    os.rename(desk / "a.txt", desk / "z.txt")
    assert net.finish() is None


def test_only_the_last_jobs_are_kept(desk, tmp_path):
    net = SafetyNet(tmp_path / "undo", folders=lambda: [desk], documents=lambda: [])
    for n in range(KEEP_JOBS + 3):
        net.begin(str(n))
        net._here = tmp_path / "undo" / f"{n:03}"
        net.protect("")
        source = next(desk.glob("a*.txt"))
        os.rename(source, desk / f"a{n}.txt")
        net.finish()
    assert len(net._jobs()) == KEEP_JOBS and net.last()[1].what == str(KEEP_JOBS + 2)
    net.clear()
    assert net._jobs() == []


def test_finding_the_document_in_a_title():
    documents = [Path("C:/x/Budget 2026.xlsx"), Path("C:/x/Budget.xlsx"), Path("C:/x/a.md")]
    assert document_in("Budget.xlsx - Excel", documents).name == "Budget.xlsx"
    assert document_in("Budget 2026 - Excel", documents).name == "Budget 2026.xlsx"
    assert document_in("Budgets - Excel", documents) is None and document_in("a - Notepad", documents) is None


def test_words_for_going_back():
    for text in ("undo", "Undo that, please", "put it back", "No, put them back where they were!", "annule ça", "remets tout en place"):
        assert wants_undo(text), text
    for text in ("undo the last commit", "put the milk back", "annule ma réunion", "undo the first step only", "don't undo that"):
        assert not wants_undo(text), text


def test_a_job_can_be_undone_from_the_island(app, ui, desk, tmp_path):  # noqa: F811
    ui.settings.mode, engine = "drive", ui.engine
    engine.net = SafetyNet(tmp_path / "undo", folders=lambda: [desk], documents=lambda: [])
    engine._backend_factory = engine_mod._NullBackend

    class _Mover(_Model):
        async def stream(self, messages, **kwargs):
            yield "move 1 1\n"
            os.rename(desk / "a.txt", desk / "old" / "a.txt")
            yield "done\n"

    ui.settings.check_results = "never"
    with patch.object(engine_mod, "resolve_provider", return_value=_Mover()):
        ui.submit("please tidy my desktop up")
        _until(app, lambda: ui.island.result is not None)
    assert ui.island.state == "tick" and not ui.island.undo_btn.isHidden()
    ui.island.undo_btn.click()
    assert ui.island.confirming and "“a.txt”" in ui.island.confirm_text.text()
    ui.island.decide(True)
    assert (desk / "a.txt").exists() and ui.island.result == (True, "It is back where it was.")


def test_undo_without_a_job_is_for_the_program_in_front(app, ui, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(ui.engine, "submit_task", lambda text, **how: asked.append(text))
    ui.submit("undo that")
    assert asked == ["undo that"]


def test_it_can_be_switched_off(tmp_path, desk):
    with _Run(tmp_path, workflow=["move 1 1"], keep_way_back=False) as run:
        run.engine.net = SafetyNet(tmp_path / "undo", folders=lambda: pytest.fail("listed"), documents=lambda: pytest.fail("read"))
        run.submit("run workflow demo")
        assert run.wait()[0]
