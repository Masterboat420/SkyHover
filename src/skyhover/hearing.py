"""Helping the model with names in a spoken request.

Ordinary words are recognised right nearly every time; names are not: "Discord" is heard as
"disk cord". What was heard is never changed. Names that sound like it, from this person's own PC,
are pointed out to the model, which sees the screen and can judge or ask.
"""

from __future__ import annotations

import re
import unicodedata
from collections import deque
from collections.abc import Iterable
from difflib import SequenceMatcher

from . import languages

# Words of everyday requests: they are what they are
_PLAIN = frozenset(
    """a about after again all also an and any app are as at back be before between bottom but button by can change check click close code copy
    could create cube cut dark delete do document does done down draw each email file find first folder for from full get give go good has
    have help here how i image in inside into is it its keep large last left like line link list little look lower make me menu message
    middle more move music my name new next no not now number of off on one only open or other out over page part paste pause photo picture
    play please press print put read rename right run save say screen scroll search second see select send set settings share should show
    side small so some song sound start stop switch tab table take tell text than that the them then there these they thing this those
    three time to today tomorrow top turn two type undo up use video view volume want was watch web week what when where which while who
    why will window with word work write yes yesterday you your minimize maximize lower raise bigger smaller called close closed clear
    le la les un une des du de et ou sur dans avec pour ouvre ferme fais mets moi ma mon mes ce cette ça est qui que quoi où fenêtre
    fichier dossier écran page envoie cherche clique descends monte écris lis arrête continue peux tu va microphone youtube google gmail reddit netflix windows""".split()
)


def _plain_letters(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def sound(text: str) -> str:
    """Roughly how a name sounds: its consonants, with those that are easily mixed up made equal."""
    t = re.sub(r"[^a-z]", "", _plain_letters(text))
    for a, b in (("ph", "f"), ("gh", ""), ("ck", "k"), ("sch", "s"), ("sh", "s"), ("ch", "s"), ("qu", "k"), ("x", "ks")):
        t = t.replace(a, b)
    t = t.translate(str.maketrans("cqgdbvzjmy", "kkktpfssni"))
    first, rest = t[:1], re.sub(r"[aeiouhwy]", "", t[1:])
    return re.sub(r"(.)\1+", r"\1", ("a" if first in "aeiouhwy" else first) + rest)


def likeness(heard: str, name: str) -> float:
    """0 to 1: how easily `name` is heard as `heard`."""
    a, b = re.sub(r"\W", "", _plain_letters(heard)), re.sub(r"\W", "", _plain_letters(name))
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return 0.6 * SequenceMatcher(None, sound(heard), sound(name)).ratio() + 0.4 * SequenceMatcher(None, a, b).ratio()


def sound_alikes(text: str, names: Iterable[str], close: Iterable[str] = (), most: int = 4) -> list[tuple[str, str]]:
    """(words as heard, a name they may stand for), the likeliest first.

    `close`: names that are likelier to be meant, such as open windows, so they need less likeness.
    """
    words = re.findall(r"[^\W_]+(?:['’][^\W_]+)?", text)
    near = {n for n in close if len(re.sub(r"\W", "", n)) >= 4}
    names = [n for n in dict.fromkeys([*near, *names]) if len(re.sub(r"\W", "", n)) >= 4]
    low = _plain_letters(text)
    sure = {w for n in names for w in _plain_letters(n).split() if len(w) > 3}  # part of a name as it is
    found: dict[str, tuple[float, str]] = {}
    for name in names:
        if re.search(rf"\b{re.escape(_plain_letters(name))}\b", low):
            continue  # it was understood
        n = len(name.split())
        for size in {max(1, n - 1), n, n + 1, n + 2}:  # "disk cord", "spot if I"
            for i in range(len(words) - size + 1):
                part = words[i : i + size]
                heard = " ".join(part)
                plain = sum(w.lower() in _PLAIN or w.isdigit() for w in part)
                if plain == size or part[0].lower() in _PLAIN or plain > (size > n) or all(_plain_letters(w) in sure for w in part):
                    continue
                points = likeness(heard, name)
                enough = (0.72 if size <= n else 0.8) - (0.08 if name in near else 0.0)
                if points >= enough and points > found.get(heard, (0.0, ""))[0]:
                    found[heard] = (points, name)
    best = sorted(((p, h, n) for h, (p, n) in found.items()), key=lambda f: (-f[0], len(f[1])))
    out: list[tuple[str, str]] = []
    for _points, heard, name in best:
        if not any(set(heard.split()) & set(h.split()) for h, _n in out):
            out.append((heard, name))
    return out[:most]


_unsure: deque[tuple[str, tuple[str, ...]]] = deque(maxlen=16)  # what was heard lately, and its shaky words


def unsure_of(text: str, words: Iterable[str]) -> None:
    """Remember for a moment which words the speech model was not sure of."""
    if words := tuple(words):
        _unsure.append((text, words))


def unsure_in(text: str, most: int = 4) -> list[str]:
    """The shaky words of a request, which may be only a part of what was heard, or several parts."""
    whole = f" {' '.join(re.findall(r'\w+', text.lower()))} "
    found: list[str] = []
    for heard, words in list(_unsure):
        said = re.findall(r"\w+", heard.lower())
        # Its end is enough: "SkyHover, send it to Dana" became "send it to Dana"
        if f" {' '.join(said[-3:])} " in whole or whole in f" {' '.join(said)} ":
            found += [w for w in words if f" {' '.join(re.findall(r'\w+', w.lower()))} " in whole]
    return list(dict.fromkeys(found))[:most]


def note(text: str, names: Iterable[str], close: Iterable[str] = (), also: Iterable[str] = ()) -> str:
    """What the model is told about a spoken request."""
    close = list(close)
    alike = "; ".join(
        f'"{heard}" may be {name}' + (" (open now)" if name in close else "") for heard, name in sound_alikes(text, names, close)
    )
    other = " / ".join(f'"{a}"' for a in also)
    shaky = ", ".join(f'"{w}"' for w in unsure_in(text))
    return (
        "[HEARD BY VOICE] The request was recognised from speech. The words are as they were heard, so one can be wrong, names most of all."
        + (f" By sound: {alike}." if alike else "")
        + (f" It could also be heard as: {other}." if other else "")
        + (
            f" Heard badly, so perhaps wrong: {shaky}. If such a word decides what is opened, changed, sent or deleted, and nothing on the "
            "screen or in the request confirms it, ask about that word first."
            if shaky else ""
        )
        + languages.about()
        + " Go by what the user most likely means, given what is open and on screen. If a word makes no sense, think of what sounds like it and "
        "fits here; if that only shows, plays or switches something, do it. If it closes, renames, changes or sends something, ask first. If nothing explains it, or two readings would do different things that cannot be undone, do "
        "nothing yet and ask, quoting what you heard."
    )
