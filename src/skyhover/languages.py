"""The languages the user speaks, so that speech is only heard as those.

The speech model knows 25 languages and decides for every piece of a word which one it hears. Short or
noisy speech can then come out as Russian or Greek. With one to three languages chosen, pieces with letters
those languages do not use are left out while it listens, so it writes down the best fit that is left.
Languages with the same letters, such as English and Dutch, cannot be told apart this way.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

import numpy as np

_AZ = "abcdefghijklmnopqrstuvwxyz"
# (name, the letters it uses besides a to z). English has some from borrowed words, such as "café".
KNOWN: dict[str, tuple[str, str]] = {
    "en": ("English", "éèêëïîçñôöâàûü"),
    "fr": ("French", "àâæçèéêëîïôœùûüÿ"),
    "bg": ("Bulgarian", "абвгдежзийклмнопрстуфхцчшщъьюяѝ"),
    "hr": ("Croatian", "čćđšž"),
    "cs": ("Czech", "áčďéěíňóřšťúůýž"),
    "da": ("Danish", "æøåéü"),
    "nl": ("Dutch", "áàäâéèëêíïóöôúüû"),
    "et": ("Estonian", "äöõüšž"),
    "fi": ("Finnish", "äöåšžé"),
    "de": ("German", "äöüßéèàê"),
    "el": ("Greek", "αβγδεζηθικλμνξοπρσςτυφχψωάέήίόύώϊϋΐΰ"),
    "hu": ("Hungarian", "áéíóöőúüű"),
    "it": ("Italian", "àèéìíîòóùú"),
    "lv": ("Latvian", "āčēģīķļņšūž"),
    "lt": ("Lithuanian", "ąčęėįšųūž"),
    "mt": ("Maltese", "ċġħżàèìîòù"),
    "pl": ("Polish", "ąćęłńóśźż"),
    "pt": ("Portuguese", "àáâãçéêíóôõúü"),
    "ro": ("Romanian", "ăâîșțşţ"),
    "ru": ("Russian", "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"),
    "sk": ("Slovak", "áäčďéíĺľňóôŕšťúýž"),
    "sl": ("Slovenian", "čšž"),
    "es": ("Spanish", "áéíñóúü"),
    "sv": ("Swedish", "åäöéàü"),
    "uk": ("Ukrainian", "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"),
}

chosen: tuple[str, ...] = ()  # in the order they matter to the user; none means any language


MOST = 3


def valid(codes: object) -> list[str]:
    """Known languages, each once, and not so many that choosing them is of no use."""
    return list(dict.fromkeys(c for c in codes if isinstance(c, str) and c in KNOWN))[:MOST] if isinstance(codes, (list, tuple)) else []


def choose(codes: Iterable[str]) -> None:
    global chosen
    chosen = tuple(valid(list(codes)))


def fits(piece: str, codes: Sequence[str]) -> bool:
    """Whether every letter of it is used in one of these languages. Programs and brands have a to z everywhere."""
    if ("¿" in piece or "¡" in piece) and "es" not in codes:
        return False
    if re.fullmatch(r"<.*>", piece):
        return True
    letters = {c for c in piece.lower() if c.isalpha()}
    return any(letters <= set(_AZ + KNOWN[code][1]) for code in codes)


def left_out(pieces: Mapping[int, str], codes: Sequence[str]) -> np.ndarray:
    """The numbers of the pieces to leave out."""
    return np.array([n for n, piece in pieces.items() if codes and not fits(piece, codes)], dtype=np.int64)


def without(scores: np.ndarray, out: np.ndarray) -> np.ndarray:
    """The scores with those pieces out of the running.

    What they would have got is spread over them instead of going to the others, so a word that only
    won because of this still counts as one the model was not sure of.
    """
    if not len(out):
        return scores
    theirs = scores[out]
    top = theirs.max()
    total = top + np.log(np.exp(theirs - top).sum()) - np.log(len(out))
    kept = scores.copy()
    kept[out] = -np.inf
    if total < kept.max():
        kept[out] = total
    return kept


def patch_speech() -> None:
    """Make the speech model keep to the chosen languages. Without a choice it works as before."""
    from onnx_asr.models.nemo import NemoConformerTdt

    if getattr(NemoConformerTdt, "_skyhover_languages", False):
        return
    plain = NemoConformerTdt._decode

    def _decode(self, prev_tokens, prev_state, encoder_out):
        scores, step, state = plain(self, prev_tokens, prev_state, encoder_out)
        codes = chosen
        if not codes:
            return scores, step, state
        known = getattr(self, "_skyhover_left_out", None)
        if known is None or known[0] != codes:
            known = self._skyhover_left_out = (codes, left_out(self._vocab, codes))
        return without(scores, known[1]), step, state

    NemoConformerTdt._decode = _decode
    NemoConformerTdt._skyhover_languages = True


def about() -> str:
    """What the model is told about them, or ""."""
    if not chosen:
        return ""
    first, *also = (KNOWN[c][0] for c in chosen)
    return f" The user speaks {first}{f' and sometimes {" or ".join(also)}' if also else ''}. What looks like another language is one of these, misheard."


def main() -> str:
    """The first of theirs that SkyHover has a voice for, or ""."""
    return next((c for c in chosen if c in ("en", "fr")), "")


def spoken(guess: str, default: str) -> str:
    """The language SkyHover answers in for a request that looks like `guess`: one the user speaks, if it has a voice for it."""
    mine = [c for c in chosen if c in ("en", "fr")]
    return guess if not mine or guess in mine else default if default in mine else main()
