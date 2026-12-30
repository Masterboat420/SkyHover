"""The tour at the first start."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from skyhover import languages, schedules, tellme, tour
from skyhover.undo import wants_undo
from skyhover.wording import closes_mic
from test_ui import app, ui  # noqa: F401


@pytest.fixture(autouse=True)
def any_language():
    yield
    languages.choose([])


@pytest.mark.parametrize("said, wants", [
    ("show me the tour", True), ("Can you show me the tutorial again?", True), ("start the SkyHover tour", True), ("montre-moi la visite", True),
    ("show me the tour dates", False), ("open the tour page in my browser", False), ("tour", False), ("show me the tutorial video", False),
])  # fmt: skip
def test_asking_for_it(said, wants):
    assert tour.asked(said) is wants


def test_it_comes_after_the_first_setup_and_only_once(app, ui):  # noqa: F811
    ui.settings.setup_done = False
    ui.open_setup()
    ui._finish_setup(False)
    t = ui.tour
    assert t.isVisible() and not ui.island.asking and int(t.winId()) in ui.engine.exclude_hwnds, "it never clicks in it or reads it"
    seen = []
    for _ in range(t.pages.count()):
        assert not ui.settings.tour_seen
        seen.append(t.texts[t.pages.currentIndex()])
        QTest.mouseClick(t.next_btn, Qt.MouseButton.LeftButton)
    assert len(set(seen)) == 6 and not t.isVisible() and ui.settings.tour_seen and ui.island.asking, "and then it is ready for a request"
    ui.close_ask()
    ui._finish_setup(False)
    assert not t.isVisible() and ui.island.asking
    ui.close_ask()
    ui.submit("show me the tour")
    assert t.isVisible() and t.pages.currentIndex() == 0 and not ui.engine.is_running
    t.close()
    assert not ui.island.asking, "only the first time"


def test_it_can_be_left_and_walked_with_the_keyboard(app, ui):  # noqa: F811
    ui.open_tour()
    t = ui.tour
    QTest.keyClick(t, Qt.Key.Key_Right)
    QTest.keyClick(t, Qt.Key.Key_Right)
    QTest.keyClick(t, Qt.Key.Key_Left)
    assert t.pages.currentIndex() == 1 and t.back_btn.isEnabled()
    QTest.keyClick(t, Qt.Key.Key_Escape)
    assert not t.isVisible() and ui.settings.tour_seen


def test_trying_an_example_sends_nothing(app, ui, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(ui, "submit", lambda *a, **k: sent.append(a))
    ui.open_tour()
    next(b for b in ui.tour.findChildren(QPushButton) if b.accessibleName() == "Try it: Open the calculator").click()
    assert ui.island.asking and ui.island.input.text() == "Open the calculator" and not sent


def test_languages_and_settings_from_the_tour(app, ui):  # noqa: F811
    ui.open_tour()
    first, second, _third = ui.tour.language_combos
    first.pick("en")
    second.pick("fr")
    assert ui.settings.spoken_languages == ["en", "fr"] and [c.currentData() for c in ui.window.language_combos] == ["en", "fr", ""]
    ui.window.language_combos[1].pick("")
    assert second.currentData() == "", "both show the same"
    for b in ui.tour.findChildren(QPushButton):
        if b.accessibleName().startswith("Show me:"):
            b.click()
            assert ui.window.isVisible()
    said = []
    ui.tour.wanted.disconnect()
    ui.tour.wanted.connect(said.append)
    for b in ui.tour.findChildren(QPushButton):
        if b.accessibleName().startswith("Show me:"):
            b.click()
    assert len(said) == 4 and all(s in ui.window.sections for s in said)


def test_it_is_read_aloud_for_those_who_cannot_see_it(app, ui, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr(ui.speaker, "speak", lambda text, lang="": said.append(text))
    ui.open_tour()
    assert not said
    ui.settings.eyes_free = True
    ui.tour.turn(1)
    ui.tour.turn(1)
    assert said[-2].startswith("Page 2 of 6. Just talk.") and "Esc, Esc" in said[-1]


def test_what_it_promises_is_understood(app, ui):  # noqa: F811
    import datetime

    assert wants_undo("undo that") and closes_mic("that's all") and tellme.parse("Tell me when the download is done") is not None
    assert schedules.parse("Every Friday at 4, make the weekly report", datetime.datetime(2026, 12, 30, 12)) is not None
    from skyhover import correct, joblist

    assert correct.changes("No, the other one") and joblist.wish("After that, close the window") is not None
