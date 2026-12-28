"""Tell me when: what is understood, and never saying "finished" when it is not."""

from __future__ import annotations

import time

import pytest

from skyhover import tellme
from skyhover.tellme import Downloads, Item, Look, Teller, Wish, parse
from test_phone import _until_true
from test_routine import _texts, desk  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401


@pytest.mark.parametrize("said, kind, words", [
    ("Tell me when the export is done", "done", ""), ("let me know when it's finished", "done", ""), ("please tell me when the render finishes.", "done", ""),
    ("tell me when you're done", "you", ""), ("Tell me once the download has finished", "download", ""), ("let me know when my downloads are complete", "download", ""),
    ('tell me when it says "Export complete"', "text", "Export complete"), ("tell me when the screen shows ready to print", "text", "ready to print"),
    ("tell me when \u201cSlicing\u201d disappears", "gone", "Slicing"), ("tell me when Blender closes", "closes", "Blender"), ("notify me when it reaches 50%", "percent", ""),
    ("Dis-moi quand l'export est terminé", "done", ""), ("préviens-moi quand le téléchargement est fini", "download", ""), ("dis-moi quand tu as fini", "you", ""),
    ("préviens-moi dès que l'écran affiche terminé", "text", "terminé"), ("hey SkyHover, can you tell me when the installation is complete?", "done", ""),
])  # fmt: skip
def test_what_it_can_wait_for(said, kind, words):
    wish = parse(said)
    assert wish is not None and (wish.kind, wish.words) == (kind, words)
    assert kind != "done" or wish.sure


@pytest.mark.parametrize("said", [
    "tell me when Napoleon was born", "tell me when the next train to Paris leaves", "tell me if this sentence is correct", "export this and tell me when it's done",
    "tell me what is on the screen", "tell me when to add the eggs", "what is done", "let me know who wrote this",
])  # fmt: skip
def test_questions_stay_questions(said):
    assert parse(said) is None


def test_some_things_only_if_they_are_there():
    assert parse("tell me when the meeting is over").sure is False
    assert tellme.cancels("stop waiting for the export") and tellme.cancels("arrête d'attendre le rendu") and not tellme.cancels("stop the export")


def _after(wish, *looks):
    item = Item(1, wish, "Blender")
    return next(((n, text) for n, look in enumerate(looks) if (text := item.judge(look))), None)


DONE = Wish("done", "the export is done")


def test_a_progress_bar():
    assert _after(DONE, Look(bars=(10,)), Look(bars=(60,)), Look(bars=(100,))) == (2, "Finished in Blender: it says 100%.")
    assert _after(DONE, Look(bars=(10,)), Look(bars=(60,)), Look(), Look()) == (3, "It looks finished in Blender: the progress is gone.")
    assert _after(DONE, Look(bars=(100, 20)), Look(bars=(100, 100)))[0] == 1


def test_a_zoom_level_is_no_progress():
    page = Look(percents=(100.0,), lines=("Page 1 of 3", "100%"))
    assert _after(DONE, page, page, page, page) is None
    busy = Look(percents=(100.0,), lines=("Exporting page 2", "100%"))
    assert _after(DONE, busy, busy, page, page)[0] == 3
    assert _after(DONE, Look(percents=(100.0, 12.0)), Look(percents=(100.0, 40.0)), Look(percents=(100.0,)), Look(percents=(100.0,)))[0] == 3


def test_not_seeing_it_is_not_the_end():
    hidden = Look(seen=False)
    assert _after(DONE, Look(bars=(10,)), hidden, hidden, hidden, hidden) is None
    assert _after(DONE, Look(bars=(10,)), Look(), Look(bars=(20,)), Look(), Look(bars=(30,))) is None, "one missed look is nothing"
    assert "95%" in _after(DONE, Look(bars=(95,)), Look(there=False))[1] and "probably" in _after(DONE, Look(bars=(95,)), Look(there=False))[1]
    assert "before I saw" in _after(DONE, Look(there=False))[1]


def test_words_percent_and_closing():
    says = Wish("text", "it says ready", "Ready")
    assert _after(says, Look(lines=("Already there",)), Look(lines=("Printer: READY.",)))[0] == 1
    assert _after(Wish("gone", "x", "Slicing"), Look(), Look(), Look(lines=("Slicing plate",)), Look(), Look())[0] == 4
    assert _after(Wish("percent", "x", percent=50), Look(bars=(30,)), Look(bars=(51,))) == (1, "It is at 51% in Blender.")
    assert _after(Wish("closes", "Blender closes"), Look(), Look(seen=False), Look(there=False)) == (2, "Blender has closed.")
    a, b = Look(lines=("one", "two", "three", "four")), Look(lines=("five", "six", "seven", "four"))
    assert _after(Wish("change"), a, a, b)[0] == 2


def test_a_download(tmp_path):
    (tmp_path / "old.zip").write_text("x")
    (tmp_path / "Unconfirmed 1.crdownload").write_text("half")
    told, teller = [], Teller(lambda item, text: told.append(text), downloads=Downloads(tmp_path), every=0.02)
    teller.add(Wish("download", "the download is done"))
    time.sleep(0.15)
    assert told == [] and teller.items
    (tmp_path / "Unconfirmed 1.crdownload").rename(tmp_path / "new.zip")
    _until_true(lambda: told)
    assert told == ["The download is finished: new.zip"] and not teller.items
    (tmp_path / "b.part").write_text("half")
    teller.add(Wish("download", "it is done"))
    time.sleep(0.05)
    (tmp_path / "b.part").unlink()
    _until_true(lambda: len(told) == 2)
    assert "cancelled" in told[1]
    teller.close()


def test_the_downloads_folder_is_found():
    assert tellme.downloads_folder().name


def test_it_tells_once_and_can_be_stopped():
    told, looks = [], {1: Look(there=False), 2: Look(bars=(5,))}

    class _Eyes:
        def look(self, hwnd, *, read=True):
            if hwnd == 3:
                raise OSError
            return looks[hwnd]

    clock = [0.0]
    teller = Teller(lambda item, text: told.append((item.id, text)), eyes=_Eyes(), every=0.01, now=lambda: clock[0])
    for hwnd in (1, 2, 3):
        teller.add(DONE, hwnd=hwnd, place="X")
    _until_true(lambda: told)
    time.sleep(0.1)
    assert [i for i, _ in told] == [1] and len(teller.items) == 2
    clock[0] = tellme.GIVE_UP_S + 1
    _until_true(lambda: len(told) == 3)
    assert all("12 hours" in text for _i, text in told[1:]) and teller.items == []
    for _ in range(tellme.MOST):
        assert teller.add(DONE, hwnd=2)
    assert teller.add(DONE, hwnd=2) is None and teller.clear() == tellme.MOST
    teller.close()


# In the app -----------------------------------------------------------------------------------------


@pytest.fixture
def waiting(desk, monkeypatch):  # noqa: F811
    class _Eyes:
        now, there = Look(bars=(40,)), (7, "blender")

        def init_thread(self):
            pass

        def look(self, hwnd, *, read=True):
            return self.now

        def find(self, name, exclude=()):
            return self.there

    desk.routine.eyes = _Eyes()
    desk.routine.teller._every = 0.02
    monkeypatch.setattr(desk.engine, "window_meant", lambda display=0: (7, "blender.exe", "scene"))
    monkeypatch.setattr("skyhover.teach.program_name", lambda app, pid: "Blender")
    return desk


def _chat(ui):  # noqa: F811
    return " ".join(c["text"] for c in ui.phone._chat)


def test_from_asking_to_telling(app, waiting):  # noqa: F811
    waiting.submit("tell me when the export is done", remote=True)
    _until(app, lambda: waiting.routine.teller.items)
    assert not waiting.started and "I'll tell you when the export is done" in _chat(waiting)
    assert waiting.window.waits_card.isVisibleTo(waiting.window) or not waiting.window.waits_note.isVisibleTo(waiting.window)
    waiting.routine.eyes.now = Look(bars=(100,))
    _until(app, lambda: not waiting.routine.teller.items and "Finished in Blender" in _chat(waiting))
    _until(app, lambda: any("Finished in Blender" in text for text in waiting.speaker.heard))


def test_it_works_beside_a_job_and_says_when_that_is_done(app, waiting):  # noqa: F811
    waiting.submit("open the mail")
    waiting.submit("tell me when the export is done")
    _until(app, lambda: waiting.routine.teller.items)
    waiting.submit("tell me when you're done")
    assert not waiting.routine.list.items and _texts(waiting) == ["open the mail"]
    waiting.finish()
    _until(app, lambda: "Done." in waiting.speaker.heard)
    waiting.submit("stop waiting for the export")
    assert not waiting.routine.teller.items


def test_without_progress_it_asks_what_to_do(app, waiting):  # noqa: F811
    waiting.routine.eyes.now = Look(lines=("a", "b"))
    waiting.submit("tell me when the export is done")
    _until(app, lambda: waiting.island.confirming)
    assert "can't see any progress in Blender" in waiting.island.confirm_head.text()
    waiting.island.decide(True)
    assert waiting.routine.teller.items[0].wish.kind == "change"
    waiting.routine.eyes.now = Look(lines=("c", "d", "e"))
    _until(app, lambda: "Something has changed in Blender" in _chat(waiting))


def test_what_the_pc_cannot_see_goes_to_the_model(app, waiting):  # noqa: F811
    waiting.routine.eyes.now = Look(lines=("a",))
    waiting.submit("tell me when the meeting is over")
    _until(app, lambda: waiting.started)
    waiting.finish()
    waiting.routine.eyes.there = (0, "")
    waiting.submit("tell me when the pharmacy closes")
    _until(app, lambda: len(waiting.started) == 2)
    assert _texts(waiting) == ["tell me when the meeting is over", "tell me when the pharmacy closes"] and not waiting.routine.teller.items


def test_a_window_it_may_not_read(app, waiting):  # noqa: F811
    waiting.routine.eyes.now = Look(seen=False)
    waiting.submit("tell me when it's done")
    _until(app, lambda: "can't read Blender" in _chat(waiting))
    assert not waiting.routine.teller.items and not waiting.started
