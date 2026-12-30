"""Asking on the screen: what the model marks, and what the user answers.

The model writes one `mark` line for each thing it means and then `ask "question"`. One mark is
something to say yes or no to; several are a choice. A question that is not about a place on the screen, such as
a word that was heard badly, brings its choices along: `ask "question" "one" "another"`. Nothing here draws or clicks.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MOST = 4

INSTRUCTIONS = (
    "[ASK ON SCREEN]\n"
    "A question costs the user time, so it is the exception. If a wrong guess is easily put right, because the step only shows, opens, plays, "
    "pauses, scrolls, switches or resizes something, do the likeliest thing straight away: they see it, and can say \"no, the other one\". "
    "If the active window has nothing to do with the request but another open window fits, focus that one and do it there.\n"
    "Ask only when nothing likely fits what they said, or when you had to guess at a word or at which one they mean and a wrong guess would "
    "close, rename, change, send, buy or delete something.\n"
    "If two or more things on the screen then fit equally well, mark each one, best first, four at most, and ask:\n"
    'mark #12 "Mill Pond"\n'
    'mark X Y W H "Otter Pond"\n'
    'ask "Which pond do you mean?"\n'
    "#12 is a control from the list; X Y W H is a part of the picture, X Y its top left corner.\n"
    "Before a change that would be hard to put right and that the user did not clearly ask for, or when you are not sure this is the one "
    "they mean, mark only that one thing, with what will happen to it, and ask for a yes:\n"
    'mark #12 "Mill Pond becomes Miller Pond"\n'
    'ask "Rename this one to Miller Pond?"\n'
    "If it is about something you cannot mark, put the answers behind the question, best first:\n"
    "ask \"I heard 'open the male bond'. What should I open?\" \"Mill Pond.docx\" \"The Mailbox window\"\n"
    "Each answer is one exact thing you can do here now, in plain words without keys or codes, with the names as they are on the screen, and it "
    "has to fit what they said by its sound or its meaning. Two good answers are better than four. No opposites, no fillers, nothing vague and "
    "nothing far-fetched: if only one fits, give only that one, and if none does, give none. They can always reply in their own words.\n"
    "Write nothing after ask: the answer comes in the next turn. Ask in the user's language."
)

_MARK_RE = re.compile(
    r"""^\s*mark\s+(?:\#(?P<id>\d+)|(?P<x>-?\d+(?:\.\d+)?)[ ,]+(?P<y>-?\d+(?:\.\d+)?)[ ,]+(?P<w>\d+(?:\.\d+)?)[ ,]+(?P<h>\d+(?:\.\d+)?))
    (?:\s+"(?P<label>(?:[^"\\]|\\.)*)")?\s*$""",
    re.I | re.X,
)
_QUOTED = r'"(?:[^"\\]|\\.)+"'
_ASK_RE = re.compile(rf"^\s*ask\s+({_QUOTED})((?:[\s,|/]+{_QUOTED})*)\s*$", re.I)
_LOOSE_ASK_RE = re.compile(r'^\s*ask\s+"(.+)"\s*$', re.I)  # with quotes inside that should have been marked


@dataclass(frozen=True)
class Mark:
    """A ring on the desktop, in its pixels."""

    x: int
    y: int
    w: int
    h: int
    label: str = ""


@dataclass(frozen=True)
class Wanted:
    """A mark line as the model wrote it: a control, or a box in its picture."""

    id: int = 0
    box: tuple[float, float, float, float] = (0, 0, 0, 0)
    label: str = ""

    def scaled(self, size: tuple[int, int]) -> "Wanted":
        """From a scale of 0 to 1000 to a picture of this size."""
        x, y, w, h = self.box
        return Wanted(self.id, (x * size[0] / 1000, y * size[1] / 1000, w * size[0] / 1000, h * size[1] / 1000), self.label)


@dataclass(frozen=True)
class Answer:
    """`pick` counts from 0. Without a pick and without words, it was a no."""

    pick: int = -1
    words: str = ""


def _plain(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text).strip()


def parse_mark(line: str) -> Wanted | None:
    m = _MARK_RE.match(line)
    if m is None:
        return None
    label = _plain(m["label"] or "")[:80]
    if m["id"]:
        return Wanted(id=int(m["id"]), label=label)
    return Wanted(box=(float(m["x"]), float(m["y"]), float(m["w"]), float(m["h"])), label=label)


def parse_ask(line: str) -> tuple[str, list[str]]:
    """(the question, the answers to choose from). An empty question: this is no ask line."""
    if m := _ASK_RE.match(line):
        parts = [m[1][1:-1], *(q[1:-1] for q in re.findall(_QUOTED, m[2]))]
    elif m := _LOOSE_ASK_RE.match(line):
        parts = re.split(r'(?<=[.?!])"\s+"', m[1], maxsplit=1)
        parts = [parts[0], *(re.split(r'"\s+"', parts[1]) if len(parts) > 1 else [])]
    else:
        return "", []
    question, *answers = (_plain(p) for p in parts)
    return question[:240], list(dict.fromkeys(a[:80] for a in answers if a))[:MOST]


# Spoken answers -----------------------------------------------------------------------------

_NUMBERS = (
    frozenset("1 one first une un premier première premiere".split()),
    frozenset("2 two second deux deuxième deuxieme seconde to too".split()),
    frozenset("3 three third trois troisième troisieme".split()),
    frozenset("4 four fourth quatre quatrième quatrieme for".split()),
)
_AROUND = frozenset(
    "the number option choice please it's its it is that this i mean want le la les l' numéro numero c'est cest option choix "
    "s'il te plaît plait je veux celui celle ce ok okay yes oui one".split()
)
_SOUNDS_LIKE = frozenset("to too for".split())  # only a number when nothing else was said
_NONE_RE = re.compile(
    r"^\W*(?:no\W+|non\W+)?(?:none(?: of (?:these|them|those))?|neither|not (?:this|that|these|those|any)(?: one| ones)?|another one|something else|"
    r"aucun(?:e)?(?: des deux| de ceux-là| d'eux)?|ni l'un ni l'autre|pas (?:ça|celui-là|celle-là|ceux-là)|un autre|autre chose|no|nope|non)\W*$",
    re.I,
)
_LAST_RE = re.compile(r"^\W*(?:the |la |le )?(?:last|dernier|dernière|derniere)(?: one)?\W*$", re.I)


def _words(text: str) -> list[str]:
    flat = "".join(c for c in unicodedata.normalize("NFKD", text.lower().replace("’", "'")) if not unicodedata.combining(c))
    return re.findall(r"[\w']+", flat)


def picked(text: str, labels: list[str]) -> int | None:
    """Which choice the words mean: its place, -1 for none of them, or None if they say something else."""
    if _NONE_RE.match(text):
        return -1
    if _LAST_RE.match(text) and labels:
        return len(labels) - 1
    said = _words(text)
    if not said or len(said) > 12:
        return None
    around = {w for word in _AROUND for w in _words(word)}
    named = {n for n, words in enumerate(_NUMBERS) for w in said if w in {x for word in words for x in _words(word)} and (len(said) == 1 or w not in _SOUNDS_LIKE and w != "one")}
    if not named and "one" in said:
        named = {0}
    rest = [w for w in said if w not in around and not any(w in {x for word in words for x in _words(word)} for words in _NUMBERS)]
    if len(named) == 1 and not rest:
        n = named.pop()
        return n if n < len(labels) else None
    return by_name(text, labels)


def by_name(text: str, labels: list[str]) -> int | None:
    """The choice that has every word they said, if no other has them too."""
    said = _words(text)
    if not said or len(said) > 12:
        return None
    around = {w for word in _AROUND for w in _words(word)}
    exact = [n for n, label in enumerate(labels) if _words(label) == said]
    if len(exact) == 1:
        return exact[0]
    content = [w for w in said if w not in around] or said
    fits = [n for n, label in enumerate(labels) if content and all(w in _words(label) for w in content)]
    return fits[0] if len(fits) == 1 else None


def told(question: str, choices: list[str], answer: Answer) -> str:
    """What the model is told about the answer."""
    asked = f'You asked "{question}".'
    if answer.words:
        return f'{asked} The user answered: "{answer.words}". Go by that. Look at the screen as it is now.'
    if not choices:
        return f'{asked} The user did not want to answer. Do nothing more, and write done "...", in a few words.'
    if answer.pick < 0:
        return (
            f"{asked} The user said no{' to all of them' if len(choices) > 1 else ''}. Do not do it. If you can see what else they may mean, "
            'ask once more with other marks. Otherwise write done "..." with a short question about what they want.'
        )
    if len(choices) > 1 and choices[answer.pick]:
        return f'{asked} The user chose number {answer.pick + 1}: "{choices[answer.pick]}". Do it with that one now, without asking again.'
    if len(choices) > 1:
        return f"{asked} The user chose the one you marked as number {answer.pick + 1}. Do it with that one now, without asking again."
    return f"{asked} The user said yes{f' to {choices[0]!r}' if choices[0] else ''}. Do exactly that now, without asking again."
