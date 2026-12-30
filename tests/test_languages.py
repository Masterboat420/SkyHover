"""Hearing speech only as the languages the user speaks."""

from __future__ import annotations

import json

import numpy as np
import pytest

from skyhover import hearing, languages
from skyhover.config import SkyHoverSettings
from test_ui import app, ui  # noqa: F401


@pytest.fixture(autouse=True)
def any_language():
    languages.choose([])
    yield
    languages.choose([])


@pytest.mark.parametrize("piece, codes, wants", [
    ("▁the", ["en"], True), ("привет", ["en", "fr"], False), ("привет", ["en", "ru"], True), ("λό", ["en"], False), ("λό", ["el"], True),
    ("▁été", ["fr"], True), ("▁café", ["en"], True), ("ł", ["en", "fr"], False), ("Ł", ["pl"], True), ("ї", ["ru"], False), ("ї", ["uk"], True),
    ("Chrome", ["ru"], True), ("26", ["ru"], True), (".", ["fr"], True), ("€", ["en"], True), ("▁¿", ["fr"], False), ("¿", ["es"], True),
    ("łß", ["pl", "de"], False), ("<|en|>", ["fr"], True),
])  # fmt: skip
def test_pieces_of_words(piece, codes, wants):
    assert languages.fits(piece, codes) is wants


def test_every_language_can_write_itself():
    assert len(languages.KNOWN) == 25
    for code, (name, letters) in languages.KNOWN.items():
        assert name and letters == letters.lower() and len(set(letters)) == len(letters), code


def test_the_best_of_what_is_left_wins_and_stays_unsure():
    scores = np.array([1.0, 5.0, 3.0, 0.5], dtype=np.float32)
    assert languages.without(scores, np.array([1])).argmax() == 2
    share = lambda s: np.exp(s - s.max()) / np.exp(s - s.max()).sum()  # noqa: E731
    many = np.concatenate([[3.0, 1.0], np.full(400, -2.0), [5.0]]).astype(np.float32)
    kept = languages.without(many, np.arange(2, 403))
    assert kept.argmax() == 0 and abs(share(kept)[0] - share(many)[0]) < 1e-3, "it is as sure of the word as it was before"
    assert languages.without(scores, np.array([], dtype=np.int64)) is scores and scores[1] == 5.0


def test_the_model_keeps_to_them(monkeypatch):
    nemo = pytest.importorskip("onnx_asr.models.nemo")
    from skyhover.compat import local_speech

    local_speech()
    model = object.__new__(nemo.NemoConformerTdt)
    model.__dict__["_vocab"] = {0: "▁the", 1: "при", 2: "<blk>"}
    raw = np.array([2.0, 4.0, 1.0, 0.0, 9.0], dtype=np.float32)
    monkeypatch.setattr(nemo.NemoConformerRnnt, "_decode", lambda self, *_a: (raw, -1, "state"))
    monkeypatch.setattr(nemo.NemoConformerTdt, "_vocab_size", 3, raising=False)
    best = lambda: int(model._decode([], None, None)[0].argmax())  # noqa: E731
    assert best() == 1
    languages.choose(["en", "fr"])
    assert best() == 0 and model._decode([], None, None)[1:] == (1, "state")
    languages.choose(["ru"])
    assert best() == 1, "a new choice counts at once"


def test_the_choice_is_kept_and_checked(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"spoken_languages": ["fr", "xx", "fr", "en", "de", "es"]}), encoding="utf-8")
    assert SkyHoverSettings.load(path).spoken_languages == ["fr", "en", "de"]
    path.write_text(json.dumps({"spoken_languages": "en"}), encoding="utf-8")
    assert SkyHoverSettings.load(path).spoken_languages == []
    assert SkyHoverSettings().spoken_languages == [], "any language, until somebody chooses"


def test_choosing_them_in_settings(app, ui):  # noqa: F811
    first, second, third = ui.window.language_combos
    assert first.currentText() == "Any language" and ui.window.more_languages_row.isHidden() and not languages.chosen
    first.pick("en")
    assert languages.chosen == ("en",) and second.isEnabled() and not third.isEnabled() and not ui.window.more_languages_row.isHidden()
    second.pick("fr")
    assert languages.chosen == ("en", "fr") and ui.settings.spoken_languages == ["en", "fr"]
    second.pick("en")
    assert languages.chosen == ("en",) and second.currentData() == "", "the same one twice is one"
    first.pick("fr")
    assert ui.engine.speaker_language == "fr"
    first.pick("")
    assert not languages.chosen and ui.settings.spoken_languages == [] and ui.window.more_languages_row.isHidden()


def test_what_the_model_is_told_and_the_language_of_the_answers():
    assert "speaks" not in hearing.note("open it", [])
    languages.choose(["en", "fr", "de"])
    assert "The user speaks English and sometimes French or German." in hearing.note("open it", [])
    assert languages.spoken("fr", "en") == "fr" and languages.main() == "en"
    languages.choose(["fr"])
    assert languages.spoken("en", "en") == "fr"
    languages.choose(["de"])
    assert languages.spoken("en", "en") == "en" and languages.main() == ""
