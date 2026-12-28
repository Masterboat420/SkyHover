"""Questions are heard and can be answered by voice, and voice guidance needs no screen."""

from __future__ import annotations

import asyncio
import hashlib
import io
import threading
import time

import numpy as np
import pytest

import skyhover.engine as engine_mod
from freefall.commands import Command
from skyhover import natural_voice
from skyhover.config import SkyHoverSettings
from skyhover.voice import LocalSpeaker
from skyhover.wording import guidance_switch, permission, plain_reason, shorten, wants_repeat, yes_or_no
from test_job import _Model
from test_ui import _until, app, ui  # noqa: F401

# Words ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, answer",
    [
        ("Yes.", True), ("yes please", True), ("OK, go ahead", True), ("Oui, vas-y", True), ("D'accord.", True), ("bien sûr", True),
        ("No.", False), ("non merci", False), ("don't", False), ("not yes", False), ("Arrête", False), ("wait", False),
        ("yes but not that one", None), ("sure, delete the other", None), ("okay so what is it", None), ("I know", None), ("", None),
        ("the total is nine thousand", None), ("yes yes yes yes yes yes yes yes", None),
    ],
)  # fmt: skip
def test_only_a_plain_answer_counts(text, answer):
    assert yes_or_no(text) is answer


def test_a_misheard_oui():
    assert yes_or_no("Oi", "fr") is True and yes_or_no("Oi!", "en") is None and yes_or_no("Não.") is False


def test_other_spoken_requests():
    assert wants_repeat("Répète.") and wants_repeat("say that again please") and not wants_repeat("repeat the song")
    assert guidance_switch("Turn on voice guidance.") is True and guidance_switch("désactive le guidage vocal") is False
    assert guidance_switch("turn on the light") is None


def test_permission_is_a_question_for_the_ear():
    press = Command("el_press", {"element": {"title": "Delete"}}, "click #4")
    assert permission(press, "risk 1.00 >= 0.6", "en") == 'May I click "Delete"? This may delete, send or change something. Say yes or no.'
    assert permission(press, "risk 1.00 >= 0.6", "fr").startswith("Est-ce que je peux cliquer sur « Delete » ?")
    key = Command("press", {}, "press ctrl+w")
    assert permission(key, "quits or closes: control+w", "en") == "May I press Control W? This closes something. Say yes or no."
    assert "secret" not in permission(Command("type", {"text": "secret"}, 'type "secret"'), "", "en")
    assert plain_reason("runs a script in Fusion") == "runs a script in Fusion"


def test_language_sentences_and_length():
    assert natural_voice.language("Which file should I open?") == "en" and natural_voice.language("Quel fichier dois-je ouvrir ?") == "fr"
    assert natural_voice.language("42", "fr") == "fr"
    parts = natural_voice.sentences("One here. Two there! " + "word " * 100)
    assert parts[0] == "One here." and all(len(p) <= 232 for p in parts) and "".join(parts).count("word") == 100
    text = "A sentence. " * 200
    assert len(shorten(text)) <= 1500 and shorten(text).endswith(".") and shorten("short") == "short"


def test_a_damaged_download_is_refused(tmp_path, monkeypatch):
    good = b"x" * 10
    monkeypatch.setattr(natural_voice, "FILES", {"a/b.bin": (10, hashlib.sha256(good).hexdigest())})
    served = [b"y" * 10, good]
    monkeypatch.setattr(natural_voice.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(served.pop(0)))
    with pytest.raises(OSError, match="damaged"):
        natural_voice.install(folder=tmp_path)
    assert not natural_voice.installed(tmp_path) and not list(tmp_path.rglob("*.part"))
    natural_voice.install(folder=tmp_path)
    assert natural_voice.installed(tmp_path)


# The speaker ------------------------------------------------------------------------------


def _wait(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


def test_the_microphone_is_muted_from_the_first_moment(monkeypatch):
    calls = []
    release = threading.Event()
    monkeypatch.setattr(LocalSpeaker, "_say", lambda self, text, lang, turn: release.wait(2))
    speaker = LocalSpeaker(calls.append)
    speaker.speak("one")
    assert calls == [True] and speaker.busy, "before any sound is made"
    speaker.speak("two")
    release.set()
    _wait(lambda: calls[-1] is False)
    assert calls == [True, True, False] and not speaker.busy
    assert speaker.repeat() and speaker.last_text == "two"
    speaker.shutdown()


def test_stop_drops_what_was_queued(monkeypatch):
    said, calls = [], []

    def _say(self, text, lang, turn):
        said.append(text)
        while turn == self._turn:
            time.sleep(0.005)

    monkeypatch.setattr(LocalSpeaker, "_say", _say)
    speaker = LocalSpeaker(calls.append)
    speaker.speak("long")
    speaker.speak("never")
    _wait(lambda: said)
    speaker.stop()
    assert calls[-1] is False and not speaker.busy
    monkeypatch.setattr(LocalSpeaker, "_say", lambda self, text, lang, turn: said.append(text))
    speaker.speak("after")
    _wait(lambda: said[-1] == "after" and not speaker.busy)
    assert said == ["long", "after"]
    speaker.shutdown()


# Questions --------------------------------------------------------------------------------


@pytest.fixture
def talk(app, ui, monkeypatch):  # noqa: F811
    """The interface with a scripted model. `opened` counts microphone openings."""
    ui.settings.mode, ui.settings.safety_mode = "drive", "safety"
    ui.engine._backend_factory = lambda: type("B", (), {"post": lambda self, event: None})()
    monkeypatch.setattr(ui.engine, "_ensure_target_focused", lambda: None)
    ui.opened = []

    def _start():
        ui.opened.append(1)
        ui.island.set_listening(True, "Listening")

    monkeypatch.setattr(ui, "_start_listener", _start)

    def _ask(text, *replies, by_voice=True):
        ui.model = _Model(*replies)
        monkeypatch.setattr(engine_mod, "resolve_provider", lambda *a: ui.model)
        ui.submit(text, by_voice=by_voice)

    ui.ask, ui.heard = _ask, LocalSpeaker.heard
    return ui


def _settled(app, ui):  # noqa: F811
    _until(app, lambda: not ui.engine.is_running and not ui.speaker.busy and ui.island.result is not None)
    for _ in range(20):
        app.processEvents()


def test_a_question_at_the_end_is_read_and_the_microphone_opens(app, talk):  # noqa: F811
    talk.ask("please email the invoice", 'done "Which Dana should it go to?"\n')
    _settled(app, talk)
    assert talk.heard == ["Which Dana should it go to?"] and talk.opened == [1]
    talk.ask("Dana Smith", "done\n")
    _settled(app, talk)
    assert "probably the answer" in talk.model.prompts[0]
    assert talk.heard == ["Which Dana should it go to?"] and talk.opened == [1], "a finished action stays silent"


def test_a_question_without_done_is_asked_once(app, talk):  # noqa: F811
    talk.settings.eyes_free = True
    talk.ask("send this to Dana", 'say "What is her email address?"\n', 'say "What is her email address?"\n')
    _settled(app, talk)
    # In either order: this pretend model answers faster than the short sound starts
    assert sorted(talk.heard) == ["<heard>", "What is her email address?"] and len(talk.model.prompts) == 1 and talk.opened == [1]


def test_typed_requests_do_not_open_the_microphone(app, talk):  # noqa: F811
    talk.ask("please email the invoice", 'done "Which Dana should it go to?"\n', by_voice=False)
    _settled(app, talk)
    assert talk.heard == ["Which Dana should it go to?"] and talk.opened == []


@pytest.mark.parametrize("words, allowed", [("Yes.", True), ("Oui, vas-y.", True), ("No.", False)])
def test_permission_by_voice(app, talk, words, allowed):  # noqa: F811
    talk.ask("please tidy up this window", "press ctrl+w\ndone\n")
    _until(app, lambda: talk.island.confirming and talk.opened)
    assert talk.heard == ["May I press Control W? This closes something. Say yes or no."]
    talk._on_vad_transcript("hmm what")
    _until(app, lambda: not talk.speaker.busy)
    assert talk.island.confirming and "yes or a no" in talk.heard[-1]
    talk._on_vad_transcript("repeat")
    _until(app, lambda: not talk.speaker.busy)
    assert talk.heard[-1] == talk.heard[0]
    talk._on_vad_transcript(words)
    _settled(app, talk)
    assert not talk.island.confirming and talk.island.result[0] is allowed


def test_answering_by_hand_silences_the_question(app, talk):  # noqa: F811
    talk.ask("please tidy up this window", "press ctrl+w\ndone\n")
    _until(app, lambda: talk.island.confirming)
    talk.island.deny_btn.click()
    _settled(app, talk)
    assert not any("OK, I won't" in t for t in talk.heard)


def test_no_answer_means_no(app, talk):  # noqa: F811
    talk.ask("please tidy up this window", "press ctrl+w\ndone\n")
    _until(app, lambda: talk.island.confirming and not talk.speaker.busy)
    talk.island._confirm_left = 1
    talk.island._confirm_tick()
    _settled(app, talk)
    assert talk.heard[1].startswith("I didn't hear an answer") and talk.island.result[0] is False


def test_the_countdown_waits_for_the_question(talk):
    talk.island.ask_permission("x", "y")
    talk.island._confirm_left = 5
    talk._on_speaking(False)
    assert talk.island._confirm_left == 300


# Without the screen --------------------------------------------------------------------------


def test_voice_guidance_speaks_everything(app, talk):  # noqa: F811
    talk.settings.safety_mode = "yolo"
    talk.submit("turn on voice guidance", by_voice=True)
    _until(app, lambda: not talk.speaker.busy)
    assert "Voice guidance is on" in talk.heard[0] and talk.settings.eyes_free and talk.settings.safety_mode == "safety"
    talk.heard.clear()
    talk.ask("please press the button", 'task add "Find it"\ntask add "Press it"\ntask activate 1\nmove 1 1\n', "task done 1\n", "move 2 2\ntask done 2\ndone\n")
    _settled(app, talk)
    assert "THE USER CANNOT SEE THE SCREEN" in talk.model.prompts[0]
    assert talk.heard[0] == "<heard>" and talk.heard[-1] == "Done, and I checked it." and "Step 2 of 2: Press it." in talk.heard
    talk.heard.clear()
    talk.ask("ferme cette fenêtre s'il te plaît", "press ctrl+w\ndone\n")
    _until(app, lambda: talk.island.confirming and not talk.speaker.busy)
    assert talk.heard[1].startswith("Est-ce que je peux appuyer sur Contrôle double vé ?")
    talk._on_vad_transcript("oui")
    _settled(app, talk)
    assert talk.heard[-1] == "C'est fait, et j'ai vérifié."


def test_long_waits_are_told(ui, monkeypatch):  # noqa: F811
    ui.settings.eyes_free, ui._lead = True, "Opus"
    now = [0.0]
    monkeypatch.setattr(ui.island.pace, "elapsed", lambda: now[0])
    for second in range(0, 70):
        now[0] = float(second)
        ui._on_activity("thinking", {"text": "x", "stalled": second > 50})
        while ui.speaker.busy:
            time.sleep(0.005)
    assert [t[:14] for t in LocalSpeaker.heard] == ["Still working.", "I'm not gettin"]


def test_controls_are_read_when_focused(app, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr("skyhover.ui.screen_reader_running", lambda: False)
    ui.settings.eyes_free = True
    ui.window.show()
    ui._read_focus(None, ui.window.safety_switch)
    _until(app, lambda: LocalSpeaker.heard)
    assert LocalSpeaker.heard[-1].startswith("Ask before risky steps. on. Asks before deleting")
    count = len(LocalSpeaker.heard)
    monkeypatch.setattr("skyhover.ui.screen_reader_running", lambda: True)
    ui._read_focus(None, ui.window.memory_switch)
    time.sleep(0.05)
    assert len(LocalSpeaker.heard) == count, "a screen reader already does it"


def test_every_control_has_a_name_for_screen_readers(ui):  # noqa: F811
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit

    ui.open_setup()
    for window in (ui.window, ui.setup, ui.island):
        for kind in (QAbstractButton, QComboBox, QLineEdit):
            for control in window.findChildren(kind):
                name = control.accessibleName() or (control.text() if isinstance(control, QAbstractButton) else "")
                assert name or control.objectName().startswith("qt_") or control is ui.island.models_btn, (window, control)


def test_first_start_can_be_heard(app, ui, monkeypatch):  # noqa: F811
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    monkeypatch.setattr("skyhover.ui.screen_reader_running", lambda: False)
    ui.settings.setup_done = False
    ui.open_setup()
    _until(app, lambda: LocalSpeaker.heard)
    assert "press F2" in LocalSpeaker.heard[0]
    QTest.keyClick(ui.setup, Qt.Key.Key_F2)
    _until(app, lambda: any("Voice guidance is on" in t for t in LocalSpeaker.heard))
    assert ui.settings.eyes_free


def test_the_voice_is_only_downloaded_by_the_real_app(ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(natural_voice, "installed", lambda *a: False)
    monkeypatch.setattr(natural_voice, "install", lambda *a: pytest.fail("downloaded"))
    ui.fetch_voice()
    time.sleep(0.05)
    assert not ui._fetching


def test_settings(ui, tmp_path):  # noqa: F811
    w = ui.window
    w.voice_combo.pick("M3")
    w.speed_combo.pick(1.7)
    saved = SkyHoverSettings.load(tmp_path / "s.json")
    assert (saved.voice_name, saved.voice_speed) == ("M3", 1.7) and (ui.speaker.voice, ui.speaker.speed) == ("M3", 1.7)
    assert asyncio and np
