"""Hearing SkyHover's name in what the speech model on this PC wrote down.

The name is no ordinary word, so it comes out in different ways, and differently in each language
and voice. The usual ones are known here; people can add their own by saying it a few times.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher

# As heard in tests with English and French voices
KNOWN = ("skyhover", "skihover", "skyhoover", "skihoover", "scyhover", "skaihover", "skyhovers", "skyhovver", "skyhorror", "skiover", "skaiover", "skiovert")
# These are also ordinary words, so they only count with "hey" before or a pause after them
LOOSE = ("skyover", "skyovert", "skiauvert")
GREETINGS = frozenset("hey hi hello ok okay yo dis eh he salut allo bonjour".split())
MOST_WORDS = 5
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def flat(text: str) -> str:
    """Letters only, without accents: "Ski au vert," is "skiauvert"."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", plain)


def usable(heard: str) -> bool:
    """Whether what was heard when someone said the name can stand for it: long enough not to come up by chance."""
    return 6 <= len(flat(heard)) <= 28 and len(_WORD.findall(heard)) <= MOST_WORDS


def called(text: str, own: Iterable[str] = ()) -> str | None:
    """What was said after the name, "" if only the name, or None if SkyHover was not called."""
    words = list(_WORD.finditer(text))
    mine = {flat(o) for o in own if usable(o)}
    if not words:
        return None
    greeted = flat(words[0][0]) in GREETINGS and len(words) > 1
    for start in ({0, 1} if greeted else {0}):
        for count in range(min(MOST_WORDS, len(words) - start), 0, -1):
            last = words[start + count - 1]
            said = flat(text[words[start].start() : last.end()])
            rest = text[last.end() :]
            pause = not rest.strip() or rest.lstrip()[0] in ",.;:!?…-"
            if said in mine or said in KNOWN or (said in LOOSE and (start == 1 or pause)) or any(
                len(m) >= 8 and said[:2] == m[:2] and abs(len(said) - len(m)) <= 1 and SequenceMatcher(None, said, m).ratio() >= 0.88 for m in mine
            ):
                return rest.strip(" ,.;:!?…-\n")
    return None
