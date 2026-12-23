"""An open microphone: where a request ends, chains of requests, and the phone."""

from __future__ import annotations

import time

import numpy as np
import pytest

from skyhover import compat, turn_end, voice
from skyhover.turn_end import TurnEnd
from skyhover.voice import Ears, how_long
from skyhover.wording import closes_mic
from test_phone import _live, _pair, _until_true, remote, sent  # noqa: F401
from test_routine import _texts, desk  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401

RATE = 16000
rng = np.random.default_rng(5)


def _speech(seconds: float) -> np.ndarray:
    return (rng.normal(0, 6000, int(RATE * seconds))).clip(-32000, 32000).astype(np.int16)


def _quiet(seconds: float) -> np.ndarray:
    return rng.normal(0, 8, int(RATE * seconds)).astype(np.int16)


# Where a request ends ----------------------------------------------------------------------------


def test_smart_turn_answers_and_never_gets_in_the_way(tmp_path):
    ear = TurnEnd()
    assert 0 <= ear.sure(_speech(1.5).tobytes()) <= 1
    assert 0 <= ear.sure(_speech(12).tobytes(), 48000) <= 1, "any length and rate"
    assert ear.sure(b"") is None and ear.sure(b"\0") is None
    gone = TurnEnd(tmp_path / "missing.onnx")
    assert gone.sure(_speech(1).tobytes()) is None and gone.sure(_speech(1).tobytes()) is None, "without it, the words decide"


def test_what_the_model_looks_at():
    shape = turn_end.features(np.zeros(100, np.float32)).shape
    assert shape == (1, 80, 800) == turn_end.features(rng.normal(0, 0.1, 200_000)).shape
    x = np.sin(2 * np.pi * 440 * np.arange(RATE) / RATE).astype(np.float32)
    bands = turn_end.features(x)[0, :, 750]
    assert 8 <= int(bands.argmax()) <= 13, "440 Hz is in the lower bands"


def test_the_wait_is_short_or_long_only_when_both_agree():
    quick, words, sound, slow = (how_long(700, w, s) for w, s in ((True, 0.95), (True, 0.3), (False, 0.95), (False, 0.1)))
    assert quick < 500 < words == sound < slow
    assert how_long(700, True, None) == 600 and how_long(700, False, None) == 1300, "as before, without the model"
    assert how_long(400, True, 0.9) >= 350


@pytest.mark.parametrize("sure, wants", [(0.95, 1), (0.05, 0)])
def test_a_thinking_pause_does_not_split_a_request(sure, wants):
    heard = []
    ears = Ears(RATE, transcribe=lambda pcm, rate: "open my email" if len(pcm) < RATE * 4 else "open my email and answer Dana", turn=lambda pcm, rate: sure, on_transcript=heard.append)
    try:
        ears.feed(_quiet(0.5))
        for part in (_speech(1.0), _quiet(0.7)):  # seven tenths of a second to think
            for at in range(0, len(part), 1600):
                ears.feed(part[at : at + 1600])
                time.sleep(0.1)
        assert len(heard) == wants
        if not wants:
            for part in (_speech(1.2), _quiet(2.4)):
                for at in range(0, len(part), 1600):
                    ears.feed(part[at : at + 1600])
                    time.sleep(0.03 if part is not None else 0)
            deadline = time.monotonic() + 3
            while not heard and time.monotonic() < deadline:
                time.sleep(0.02)
            assert heard == ["open my email and answer Dana"], "one request, with the pause in it"
    finally:
        ears.stop()


def test_waiting_for_its_name_reads_only_at_pauses():
    reads = []
    ears = Ears(RATE, transcribe=lambda pcm, rate: reads.append(1) or "hello there", turn=lambda *_: 0.9, on_transcript=lambda _t: None)
    try:
        ears.feed(_quiet(0.5))
        for _ in range(12):
            ears.feed(_speech(0.1))
            time.sleep(0.1)
        assert not reads, "a television would keep the PC busy otherwise"
    finally:
        ears.stop()


def test_muted_ears_forget():
    heard = []
    ears = Ears(RATE, transcribe=lambda *_: "x", turn=None, on_transcript=heard.append)
    ears.feed(_quiet(0.5))
    ears.feed(_speech(1))
    ears.muted = True
    assert ears.feed(_quiet(2)) == (0.0, False) and not ears.vad.is_speaking
    ears.stop()


@pytest.mark.parametrize("said, closes", [
    ("Stop listening.", True), ("that's all, thanks", True), ("Okay, that's all for now.", True), ("turn off the mic", True), ("C'est tout.", True),
    ("arrête d'écouter", True), ("coupe le micro", True), ("that's all the files I need, delete the rest", False), ("stop", False),
    ("stop listening to the radio", False), ("is that all", False), ("turn off the lights", False),
])  # fmt: skip
def test_words_that_close_it(said, closes):
    assert closes_mic(said) is closes


# The speech model ----------------------------------------------------------------------------------


@pytest.fixture
def models(monkeypatch):
    here = set()
    mod = compat.local_speech()
    monkeypatch.setattr(mod, "installed", lambda spec: spec in here)
    monkeypatch.setattr(compat, "_unusable", set())
    return here


def test_the_better_model_is_used_as_soon_as_it_is_there(models):
    assert compat.speech_model() == compat.ULTRA, "nothing here yet: get the better one"
    models.add(compat.V3)
    assert compat.speech_model() == compat.V3, "listening works while the other one downloads"
    models.add(compat.ULTRA)
    assert compat.speech_model() == compat.ULTRA
    assert compat.give_up_on(compat.ULTRA) and compat.speech_model() == compat.V3, "it does not load here"
    models.discard(compat.V3)
    assert not compat.give_up_on(compat.ULTRA)


def test_an_older_copy_upgrades_in_the_background(models, monkeypatch):
    mod, log, told = compat.local_speech(), [], []
    models.add(compat.V3)
    monkeypatch.setattr(mod, "python_supported", lambda: True)
    monkeypatch.setattr(mod, "runtime_available", lambda: True)
    monkeypatch.setattr(mod, "install", lambda spec, progress: (log.append(("get", spec)), progress(1.0), models.add(spec)))
    monkeypatch.setattr(mod, "_run", lambda spec, pcm, *_a: log.append(("load", spec)) or "")
    voice.VoiceRecorder().preload_async(on_ready=lambda ok, text: told.append((ok, text)))
    _until_true(lambda: len(told) == 2)
    assert log == [("load", compat.V3), ("get", compat.ULTRA), ("load", compat.ULTRA)] and all(ok for ok, _ in told)


def test_a_failed_upgrade_changes_nothing(models, monkeypatch):
    mod, told = compat.local_speech(), []
    models.add(compat.V3)
    monkeypatch.setattr(mod, "python_supported", lambda: True)
    monkeypatch.setattr(mod, "runtime_available", lambda: True)

    def _offline(spec, progress):
        raise mod.LocalSpeechError("offline")

    monkeypatch.setattr(mod, "install", _offline)
    monkeypatch.setattr(mod, "_run", lambda *_a: "")
    voice.VoiceRecorder().preload_async(on_ready=lambda ok, text: told.append((ok, text)))
    _until_true(lambda: len(told) == 2)
    assert told[-1] == (True, f"{compat.V3} ready")


# On the PC -------------------------------------------------------------------------------------------


@pytest.fixture
def chat(desk, monkeypatch):  # noqa: F811
    """The PC's microphone, opened by its name."""

    class _Mic:
        is_running = False

        def start(self, **heard):
            self.is_running, self.heard = True, heard
            return "mic"

        def stop(self):
            self.is_running = False

        def set_muted(self, _on):
            pass

    desk.listener = _Mic()
    monkeypatch.setattr(desk.routine.waker, "stop", lambda: None)
    desk.settings.wake_word = True
    return desk


def test_after_its_name_it_takes_one_request_after_another(app, chat):  # noqa: F811
    chat.routine._on_heard("SkyHover, open my email")
    _until(app, lambda: chat.listener.is_running)
    assert _texts(chat) == ["open my email"] and chat._answer_timer.isActive()
    chat._on_vad_transcript("find the one from Dana")
    chat._on_vad_transcript("hmm")
    assert [w.text for w in chat.routine.list.items] == ["find the one from Dana"] and chat.routine.list.items[0].careful
    assert chat.listener.is_running, "it stays open"
    chat.finish()
    _until(app, lambda: len(chat.started) == 2)
    assert chat.started[1][1]["careful"], "risky steps need a yes, also when it was waiting"
    chat._on_vad_transcript("that's all")
    assert not chat.listener.is_running and not chat._chat_mic and len(chat.started) == 2


def test_it_closes_after_a_quiet_while(app, chat):  # noqa: F811
    chat.routine._on_heard("SkyHover")
    _until(app, lambda: chat.listener.is_running)
    chat._sig_vad_begin.emit()
    assert chat._answer_timer.isActive(), "a noise that never becomes words does not keep it open for ever"
    chat._on_speaking(True)
    assert not chat._answer_timer.isActive()
    chat._on_speaking(False)
    assert chat._answer_timer.isActive()
    chat._stop_waiting_for_answer()
    assert not chat.listener.is_running and not chat._chat_mic
    chat._on_vad_transcript("delete the old backups")
    assert chat.started[0][1]["careful"], "words that arrive as it closes still count as said into it"


def test_what_an_open_microphone_hears_asks_before_risky_steps(tmp_path):
    from unittest.mock import patch

    import skyhover.engine as engine_mod
    from test_job import _Model
    from test_regressions import _Run

    for careful, asks in ((False, 0), (True, 1)):
        with _Run(tmp_path, safety_mode="yolo") as run:
            asked = []

            async def _no(what, _why, asked=asked):
                asked.append(what)
                return False

            run.engine.cb.on_approval = _no
            with patch.object(engine_mod, "resolve_provider", return_value=_Model("press ctrl+w\ndone\n")):
                run.engine.start()
                run.engine.submit_task("close this window for me", careful=careful)
                run.wait()
            assert len(asked) == asks


# On the phone -----------------------------------------------------------------------------------------


class _Ears:
    made: list["_Ears"] = []

    def __init__(self, **heard):
        self.heard, self.fed, self.muted, self.stopped = heard, [], False, False
        _Ears.made.append(self)

    def feed(self, chunk):
        self.fed.append((len(chunk), self.muted))
        return 0.0, bool(len(chunk) and abs(chunk).max() > 1000)

    def stop(self):
        self.stopped = True


@pytest.fixture
def line(remote):  # noqa: F811
    _Ears.made = []
    remote._make_ears = _Ears
    remote.commands.clear()
    with _live(remote, _pair(remote)) as page:
        yield remote, page


def _next(page, kind):
    for _ in range(40):
        message = page.receive()
        if message.get("text") and f'"t": "{kind}"' in message["text"]:
            import json

            return json.loads(message["text"])
    raise AssertionError(kind)


def test_the_phone_only_sends_sound(line):
    remote, page = line  # noqa: F811
    page.send_json({"t": "sound", "do": "open"})
    assert _next(page, "ears")["on"] is True
    ears = _Ears.made[0]
    page.send_bytes(_speech(0.1).tobytes())
    page.send_bytes(b"\1")  # half a sample
    _until_true(lambda: len(ears.fed) == 2)
    ears.heard["on_partial"]("open my")
    assert _next(page, "hearing")["text"] == "open my"
    ears.heard["on_transcript"]("open my email")
    ears.heard["on_transcript"]("  ")
    ears.heard["on_transcript"]("and find the one from Dana")
    asks = lambda: [(c[1]["text"], c[1].get("open")) for c in remote.commands if c[0] == "ask"]  # noqa: E731
    _until_true(lambda: len(asks()) == 2)
    assert asks() == [("open my email", True), ("and find the one from Dana", True)] and not ears.stopped
    ears.heard["on_transcript"]("That's all, thanks.")
    _until_true(lambda: ears.stopped)
    assert len(asks()) == 2, "that was not a request"


def test_it_does_not_hear_itself(line):
    remote, page = line  # noqa: F811
    page.send_json({"t": "sound", "do": "open"})
    _until_true(lambda: _Ears.made)
    ears, phone = _Ears.made[0], remote._list()[0]
    remote.speak(np.zeros(16000 * 30, np.float32), 16000)
    assert phone.speaks_until < time.monotonic(), "this phone does not play its voice"
    phone.speaks_until = time.monotonic() + 30
    page.send_bytes(_speech(0.1).tobytes())
    _until_true(lambda: ears.fed)
    assert ears.fed[0][1] is True
    phone.speaks_until = 0.0
    page.send_bytes(_speech(0.1).tobytes())
    _until_true(lambda: len(ears.fed) == 2)
    assert ears.fed[1][1] is False


def test_it_closes_with_the_page_and_after_a_quiet_minute(line, monkeypatch):
    import skyhover.remote.server as server_mod

    remote, page = line  # noqa: F811
    page.send_json({"t": "sound", "do": "open"})
    _until_true(lambda: _Ears.made)
    monkeypatch.setattr(server_mod, "QUIET_S", 0.0)
    remote._close_ears(remote._list()[0], "quiet")
    assert _next(page, "ears")["on"] is True and _next(page, "ears")["why"] == "quiet" and _Ears.made[0].stopped
    page.send_json({"t": "sound", "do": "open"})
    _until_true(lambda: len(_Ears.made) == 2)
    page.close()
    _until_true(lambda: _Ears.made[1].stopped)


def test_an_answer_can_be_spoken_into_the_phone(app, desk):  # noqa: F811
    phone, answers = desk.phone, []
    desk._remote = True
    desk._ask("Undo the last job?", "I'll move 2 files back.", "", "Undo", "Keep it", answers.append)
    phone._on_command("ask", {"text": "what do you mean exactly", "spoken": True, "open": True}, "Fold")
    assert not answers and desk.island.confirming and "yes or a no" in " ".join(c["text"] for c in phone._chat)
    assert [c["who"] for c in phone._chat[-2:]] == ["you", "skyhover"], "what was said comes before the reply"
    phone._on_command("ask", {"text": "yes please", "spoken": True, "open": True}, "Fold")
    assert answers == [True] and not desk.started and not desk.speaker.heard, "nothing is said in an empty room"


def test_a_cough_into_the_phone_is_not_a_job(app, desk):  # noqa: F811
    phone = desk.phone
    phone._on_command("ask", {"text": "open the mail", "spoken": True, "open": True}, "Fold")
    phone._on_command("ask", {"text": "uh", "spoken": True, "open": True}, "Fold")
    assert not desk.routine.list.items
    phone._on_command("ask", {"text": "then write to Dana", "spoken": True, "open": True}, "Fold")
    assert [w.text for w in desk.routine.list.items] == ["write to Dana"]
