"""Requests that wait their turn, one after another.

Kept in a file, so nothing is lost in a restart; SkyHover asks before it goes on after one.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

MOST = 30


@dataclass
class Waiting:
    id: int
    text: str
    remote: bool = False  # asked for on a phone, which gets the answers
    display: int = 0
    spoken: bool = False  # came from speech recognition
    also: tuple[str, ...] = ()  # other ways it could be heard
    careful: bool = False  # said into an open microphone, so risky steps always need a yes


class JobList:
    """Used from the app's own thread only."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.items: list[Waiting] = []
        self.on_change: Callable[[], None] = lambda: None
        self._last = 0
        with contextlib.suppress(OSError, ValueError, TypeError, AttributeError, KeyError):
            for row in json.loads(path.read_text(encoding="utf-8"))[:MOST]:
                if str(row["text"]).strip():
                    self._last += 1
                    also = tuple(str(a) for a in row.get("also") or ())
                    self.items.append(Waiting(self._last, str(row["text"]), bool(row.get("remote")), int(row.get("display") or 0), bool(row.get("spoken")), also, bool(row.get("careful"))))

    def _changed(self) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(w) for w in self.items]), encoding="utf-8")
            tmp.replace(self.path)
        self.on_change()

    def add(self, text: str, *, first: bool = False, remote: bool = False, display: int = 0, spoken: bool = False, also: Sequence[str] = (), careful: bool = False) -> Waiting | None:
        """None if the list is full."""
        if len(self.items) >= MOST:
            return None
        self._last += 1
        new = Waiting(self._last, text.strip(), remote, display, spoken, tuple(also), careful)
        self.items.insert(0 if first else len(self.items), new)
        self._changed()
        return new

    def next(self) -> Waiting | None:
        if not self.items:
            return None
        found = self.items.pop(0)
        self._changed()
        return found

    def remove(self, id: int) -> Waiting | None:
        found = next((w for w in self.items if w.id == id), None)
        if found is not None:
            self.items.remove(found)
            self._changed()
        return found

    def extend(self, id: int, more: str) -> Waiting | None:
        """The rest of a request that is still waiting."""
        found = next((w for w in self.items if w.id == id), None)
        if found is not None:
            found.text = f"{found.text.rstrip(' .')} {more.strip()}"
            self._changed()
        return found

    def move(self, id: int, by: int) -> None:
        at = next((n for n, w in enumerate(self.items) if w.id == id), None)
        if at is None:
            return
        to = max(0, min(len(self.items) - 1, at + by))
        if to != at:
            self.items.insert(to, self.items.pop(at))
            self._changed()

    def clear(self) -> None:
        self.items = []
        self._changed()


# What people say about the list ----------------------------------------------------------------

@dataclass(frozen=True)
class Wish:
    what: str  # "add" | "first" | "remove" | "clear" | "read" | "go"
    text: str = ""
    place: int = 0  # counts from 0; -1 is the last one


_FIRST_RE = re.compile(r"^\W*(?:do (?:this|that) first|put this first|fais (?:ça|ca|ceci) d'abord)\W+(?P<text>.{2,})$", re.I | re.S)
_AFTER_RE = re.compile(
    r"^\W*(?:after (?:that|this)|(?:and )?then|next(?=\s*[,:])|when (?:you'?re|you are) (?:done|finished)|(?:add|put) (?:this |it )?(?:to|on) the list|"
    r"après (?:ça|ca|cela)|(?:et )?(?:ensuite|puis)|quand tu as fini|ajoute (?:ça )?à la liste)\W+(?P<text>.{2,})$",
    re.I | re.S,
)
_PLACES = {
    0: "first|1st|1|one|premier|première|un", 1: "second|2nd|2|two|deuxième|deux", 2: "third|3rd|3|three|troisième|trois",
    3: "fourth|4th|4|four|quatrième|quatre", 4: "fifth|5th|5|five|cinquième|cinq", -1: "last|dernier|dernière",
}  # fmt: skip
_REMOVE_RE = re.compile(
    r"^\W*(?:please )?(?:cancel|remove|delete|drop|skip|take out|annule|enlève|supprime|retire)\s+(?:the |number |job |le |la |numéro )*"
    rf"(?P<place>{'|'.join(_PLACES.values())})(?: (?:one|job|request|task|tâche|demande))?(?: (?:from|on|in|de|dans|sur) (?:the|my|la|ma) (?:job )?(?:list|liste))?\W*$",
    re.I,
)
_CLEAR_RE = re.compile(
    r"^\W*(?:please )?(?:clear|empty|delete|cancel|vide|efface|annule)\s+(?:the |my |all (?:the )?|la |ma |toute la )?(?:whole |job )?(?:list|jobs|waiting jobs|liste)\W*$", re.I
)
_READ_RE = re.compile(
    r"^\W*(?:what(?:'s| is) (?:(?:on|in) (?:the|my) (?:job )?list|next|waiting)|(?:show|read)(?: me)? (?:the|my) (?:job )?list|"
    r"qu'est-ce qu'il y a (?:sur|dans) (?:la|ma) liste|lis (?:la|ma) liste|c'est quoi la suite)\W*$",
    re.I,
)
_GO_RE = re.compile(
    r"^\W*(?:go on with|continue|carry on with|start|resume|do|continue avec|continue|reprends|commence)\s+(?:the |my |la |ma )?(?:job )?(?:list|liste)\W*$", re.I
)


def wish(text: str) -> Wish | None:
    """What a sentence wants from the list, or None if it is an ordinary request."""
    if m := _FIRST_RE.match(text):
        return Wish("first", m["text"].strip())
    if m := _REMOVE_RE.match(text):
        said = m["place"].lower()
        return Wish("remove", place=next(n for n, names in _PLACES.items() if said in names.split("|")))
    for what, pattern in (("clear", _CLEAR_RE), ("read", _READ_RE), ("go", _GO_RE)):
        if pattern.match(text):
            return Wish(what)
    if m := _AFTER_RE.match(text):
        return Wish("add", m["text"].strip())
    return None
