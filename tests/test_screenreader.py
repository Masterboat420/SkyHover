"""Speaking through a running screen reader, and quick answers for finding one's way."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from skyhover.screenreader import NVDA_CLIENT, ScreenReader, spoken_seconds
from skyhover.voice import LocalSpeaker
from skyhover.whereabouts import Whereabouts, asks
from test_ui import _until, app, ui  # noqa: F401


class _Reader:
    name = "NVDA"

    def __init__(self, on=True, fails=False):
        self.on, self.fails, self.said, self.cancelled = on, fails, [], 0

    def running(self):
        return self.on

    def speak(self, text, stopped):
        if self.fails:
            raise OSError("gone")
        self.said.append(text)
        return True

    def cancel(self):
        self.cancelled += 1


def _wait_quiet(speaker):
    until = time.monotonic() + 5
    while speaker.busy and time.monotonic() < until:
        time.sleep(0.01)
    assert not speaker.busy


@pytest.fixture
def real_say(monkeypatch):
    """The real speaking path, with SkyHover's own voices replaced."""
    monkeypatch.undo()
    own = []
    monkeypatch.setattr("skyhover.natural_voice.installed", lambda *a: False)
    monkeypatch.setattr("skyhover.warm_voice.installed", lambda *a: False)
    monkeypatch.setattr(LocalSpeaker, "_say_with_windows", lambda self, text, lang, turn: own.append(text))
    return own


def test_a_running_screen_reader_does_the_talking(real_say):
    speaker, reader = LocalSpeaker(), _Reader()
    speaker.reader = ScreenReader(lambda: [reader], lambda: False)
    speaker.speak("Which file?")
    _wait_quiet(speaker)
    assert reader.said == ["Which file?"] and real_say == [], "never both at once"
    speaker.use_reader = False
    speaker.speak("Again")
    _wait_quiet(speaker)
    assert real_say == ["Again"]


@pytest.mark.parametrize("reader, locked", [(_Reader(on=False), False), (_Reader(fails=True), False), (_Reader(), True)])
def test_without_one_the_own_voice_speaks(real_say, reader, locked):
    speaker = LocalSpeaker()
    speaker.reader = ScreenReader(lambda: [reader], lambda: locked)
    speaker.speak("Hello")
    _wait_quiet(speaker)
    assert real_say == ["Hello"] and reader.said == []


def test_the_first_one_running_is_used_and_looked_up_rarely():
    looks = []
    off = SimpleNamespace(name="A", running=lambda: looks.append(1) or False)
    reader = ScreenReader(lambda: [off, _Reader()], lambda: False)
    assert [reader.name for _ in range(5)] == ["NVDA"] * 5 and len(looks) == 1
    assert 0 < spoken_seconds("a") < spoken_seconds("a" * 100) <= 40


def test_the_client_and_its_licence_are_shipped():
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    assert (root / NVDA_CLIENT).is_file() and "LESSER GENERAL PUBLIC LICENSE" in (root / NVDA_CLIENT.parent / "license.txt").read_text("utf-8")
    assert "assets/nvda" in (root / "build_exe.py").read_text("utf-8")


# Finding one's way --------------------------------------------------------------------------


def _el(role, name, x=0, y=0):
    return SimpleNamespace(role=role, name=name, cx=x, cy=y)


def test_questions_about_the_place():
    for text, kind in (("Where am I?", "where"), ("où suis-je ?", "where"), ("What can I do here", "do"), ("qu'est-ce que je peux faire ici", "do"),
                       ("What changed?", "changed"), ("What's new on my screen", "changed"), ("qu'est-ce qui a changé ?", "changed")):  # fmt: skip
        assert asks(text) == kind, text
    for text in ("where am I in the film", "what can I do about my taxes", "what changed in version 3", "open where am I"):
        assert asks(text) == "", text


def test_answers_name_the_program_first():
    places = Whereabouts()
    window = [_el("Button", "Send", 200, 10), _el("Edit", "To", 10, 10), _el("Text", "just words"), _el("Button", ""), _el("Button", "Send", 5, 90)]
    said = places.answer("where", "mail.exe", "New message", window, ("edit", "To", "dana@x.org"))
    assert said == "You are in mail, in the window “New message”. The keyboard is on: To edit. It contains: dana@x.org."
    assert places.answer("do", "mail.exe", "New message", window, ("", "", "")) == "In mail you can use: To, Send."
    assert places.answer("changed", "mail.exe", "New message", window, ("", "", "")) == "Nothing changed, as far as I can tell."
    assert places.answer("changed", "mail.exe", "New message", [*window[1:], _el("Button", "Undo send")], ("", "", "")) == "New: Undo send."
    assert places.answer("changed", "files.exe", "Home", [], ("", "", "")).startswith("You were in mail")
    assert "doesn't tell Windows" in places.answer("do", "game.exe", "x", [], ("", "", ""))
    assert places.answer("where", "", "", [], ("password field", "Password", "")).endswith("Password password field.")
    many = [_el("Button", f"B{n}", n) for n in range(12)]
    assert places.answer("do", "a", "b", many, ("", "", ""), "fr").endswith("B7, et 4 autres.")


def test_asked_aloud_it_answers_without_a_model(app, ui, monkeypatch):  # noqa: F811
    seen = SimpleNamespace(process_name="mail.exe", window_title="Inbox", elements=[_el("Button", "Reply")])
    monkeypatch.setattr("skyhover.ui.extract_foreground_uia", lambda **k: seen)
    monkeypatch.setattr("skyhover.screenreader.focused_control", lambda: ("button", "Reply", ""))
    monkeypatch.setattr(ui.engine, "submit_task", lambda *a, **k: pytest.fail("no model is needed"))
    ui.submit("Where am I?", by_voice=True)
    _until(app, lambda: ui.speaker.last_text)
    assert ui.speaker.last_text == "You are in mail, in the window “Inbox”. The keyboard is on: Reply button."
