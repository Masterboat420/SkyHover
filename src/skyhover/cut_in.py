"""Cutting in while SkyHover speaks.

The microphone hears SkyHover's own voice too. Its words are known, so what is heard is compared with
them, in their order, and only words it is not saying itself can stop it. They only ever silence it or
change the job: a yes to a question never counts while it is still speaking.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

# Said to interrupt someone. One of them is enough, unless SkyHover is saying it itself
_BREAKS = re.compile(
    r"\b(?:stop|wait|hold on|hang on|shut up|be quiet|never mind|skyhover|sky hover|attends|attendez|arr[êe]tes?|stoppe|tais toi|laisse tomber)\b", re.I
)
ENOUGH = 3  # other words in a row, without one of those


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def others(heard: str, saying: str) -> list[str]:
    """What was heard and is not SkyHover's own, in pieces."""
    a, own = _words(heard), _words(saying)
    pieces: list[str] = []
    at, there = 0, None  # how far both have been compared
    for m in SequenceMatcher(None, a, own, autojunk=False).get_matching_blocks():
        near = there is not None and m.b - there <= m.a - at + 2
        if 0 < m.size < 3 and not near and (there is not None or m.size == 1):
            continue  # a small word such as "it" that both happen to use
        piece = a[at : m.a]
        if piece:
            begin = there if there is not None else max(0, m.b - len(piece))
            skipped = own[begin : m.b if m.size else begin + len(piece) + 1]
            # Its own words, heard a little differently: "Mark" for "Marc". The first ones are often cut in half
            if SequenceMatcher(None, "".join(piece), "".join(skipped)).ratio() < (0.5 if at == 0 else 0.7):
                pieces.append(" ".join(piece))
        at, there = m.a + m.size, m.b + m.size
    return pieces


def cuts_in(heard: str, saying: str) -> str:
    """What someone else says over SkyHover's voice, if it is enough to stop for. "" otherwise."""
    said = " ".join(_words(saying))
    for piece in others(heard, saying):
        breaks = _BREAKS.search(piece)
        if (breaks and breaks[0] not in said) or len(piece.split()) >= ENOUGH:
            return piece
    return ""


def begins(piece: str, heard: list[str]) -> int:
    """Which of the words heard the piece starts with."""
    flat = [" ".join(_words(w)) for w in heard]
    want = piece.split()
    for start in range(len(flat)):
        if " ".join(filter(None, flat[start:])).startswith(" ".join(want[:3])):
            return start
    return max(0, len(heard) - len(want))
