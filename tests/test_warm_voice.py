"""The warm voices: which one speaks, what is downloaded, and changing the speed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

import skyhover.warm_voice as warm
from skyhover.config import SkyHoverSettings
from skyhover.voice import LocalSpeaker
from skyhover.warm_voice import FILES, RATE, VOICES, stretch
from test_ui import app, ui  # noqa: F401


class _Model:
    rate = 100

    def __init__(self, name):
        self.name, self.closed = name, False

    def close(self):
        self.closed = True


@pytest.fixture
def speaker(monkeypatch):
    here = {"warm": {"en", "fr"}, "natural": True}
    monkeypatch.setattr("skyhover.warm_voice.installed", lambda lang, *a: lang in here["warm"])
    monkeypatch.setattr("skyhover.warm_voice.WarmVoice", lambda lang: _Model(f"warm {lang}"))
    monkeypatch.setattr("skyhover.natural_voice.installed", lambda *a: here["natural"])
    monkeypatch.setattr("skyhover.natural_voice.NaturalVoice", lambda *a: _Model("natural"))
    speaker = LocalSpeaker()
    speaker.here, speaker.missing = here, []
    speaker.on_missing = speaker.missing.append
    speaker.first = lambda lang: next(((m.name, v) for m, v, _s in speaker._models(lang)), None)
    return speaker


def test_each_language_has_its_own_voice(speaker):
    assert speaker.first("en") == ("warm en", "anna") and speaker.first("fr") == ("warm fr", "estelle")
    speaker.voice, speaker.voice_french = "M3", "windows"
    assert speaker.first("en") == ("natural", "M3") and speaker.first("fr") is None


def test_until_it_is_downloaded_another_voice_speaks(speaker):
    speaker.here["warm"] = {"en"}
    assert speaker.first("fr") == ("natural", "F1") and speaker.missing == ["fr"]
    speaker.here["natural"] = False
    assert speaker.first("fr") is None, "then the Windows voice"


def test_normal_speed_is_the_voices_own_pace(speaker):
    speaker.speed = 1.05
    speeds = [round(s, 2) for _m, _v, s in speaker._models("en")]
    assert speeds == [1.0, 1.05]
    model = speaker._warm["en"]
    speaker._drop_warm()
    assert model.closed and speaker._warm == {}


@pytest.mark.parametrize("speed", [0.7, 0.85, 1.25, 1.6])
def test_speed_changes_the_length_and_not_the_pitch(speed):
    tone = (np.sin(2 * np.pi * 220 * np.arange(RATE * 2) / RATE) * 9000).astype(np.int16)
    out = stretch(tone, speed)
    assert abs(len(out) / RATE - 2 / speed) < 0.1
    middle = out[RATE // 4 : -RATE // 4].astype(float)
    rises = np.sum((middle[:-1] < 0) & (middle[1:] >= 0)) / (len(middle) / RATE)
    assert abs(rises - 220) < 6 and np.abs(np.diff(middle)).max() < 1500, "no clicks"
    assert stretch(tone, 1.0) is tone and len(stretch(tone[:100], 2.0)) == 100


def test_the_old_choice_is_kept_or_becomes_the_warm_one(tmp_path):
    def _load(**saved):
        (tmp_path / "s.json").write_text(json.dumps(saved))
        s = SkyHoverSettings.load(tmp_path / "s.json")
        return s.voice_name, s.voice_french

    assert _load(voice_name="F1") == ("anna", "estelle") and _load(voice_name="M2") == ("M2", "M2")
    assert _load(voice_name="F1", voice_french="F4") == ("F1", "F4") and _load() == ("anna", "estelle")


def test_downloads_are_checked(tmp_path, monkeypatch):
    good = b"voice"
    monkeypatch.setattr(warm, "FILES", {"english/anna.safetensors": (len(good), hashlib.sha256(good).hexdigest())})
    monkeypatch.setattr(warm, "EXE_SIZE", 3)
    (tmp_path / warm.EXE).write_bytes(b"exe")
    asked = []

    def _open(url, timeout):
        import io

        asked.append(url)
        return io.BytesIO(good if len(asked) > 1 else b"vXice")

    monkeypatch.setattr(warm.urllib.request, "urlopen", _open)
    with pytest.raises(OSError, match="damaged"):
        warm.install("en", folder=tmp_path)
    assert not warm.installed("en", tmp_path) and list(tmp_path.rglob("*.part")) == []
    warm.install("en", folder=tmp_path)
    assert warm.installed("en", tmp_path) and asked[0].endswith("/english/embeddings/anna.safetensors")


def test_every_voice_has_its_files_and_settings():
    folder = Path(warm.__file__).parent / "warm"
    for voice, lang in VOICES.items():
        model = {"en": "english", "fr": "french"}[lang]
        assert f"{model}/{voice}.safetensors" in FILES and (folder / f"{model}.yaml").read_text("utf-8").count("@FOLDER@") == 3


def test_choosing_in_settings(app, ui):  # noqa: F811
    w = ui.window
    assert w.voice_combo.currentData() == "anna" and w.french_combo.currentData() == "estelle"
    w.voice_combo.pick("vera")
    w.french_combo.pick("F2")
    assert (ui.speaker.voice, ui.speaker.voice_french) == ("vera", "F2") == (ui.settings.voice_name, ui.settings.voice_french)
    w.hear_french_btn.click()
    assert ui.speaker.last_text.startswith("Bonjour")
