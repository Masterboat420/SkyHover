"""Quick answers for finding one's way: where am I, what can I do here, what changed.

They read the controls Windows knows about, so they are instant, need no model and never click.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_WHERE_RE = re.compile(r"^\W*(?:where am i|where is (?:the )?(?:focus|keyboard)|o[uù] (?:suis[- ]je|je suis)|je suis o[uù])(?:\W+(?:now|right now|here|maintenant|l[aà]))?\W*$", re.I)
_DO_RE = re.compile(
    r"^\W*(?:what (?:can i (?:do|press|click)|are my (?:options|choices))(?:\W+(?:here|now|in this window))?|"
    r"(?:qu'?est[- ]ce que je peux faire|que puis[- ]je faire|quels sont mes choix)(?:\W+(?:ici|maintenant))?)\W*$", re.I)  # fmt: skip
_CHANGED_RE = re.compile(r"^\W*(?:what(?:'s| has| is)?\s+(?:just )?(?:changed|different|new)(?:\W+(?:here|now|on (?:the|my) screen))?|qu'?est[- ]ce qui a changé|quoi de neuf)\W*$", re.I)
_USABLE = frozenset({"Button", "MenuItem", "TabItem", "Hyperlink", "CheckBox", "RadioButton", "ComboBox", "Edit", "ListItem", "SplitButton", "TreeItem"})


def asks(text: str) -> str:
    """"where", "do", "changed" or ""."""
    for kind, pattern in (("where", _WHERE_RE), ("do", _DO_RE), ("changed", _CHANGED_RE)):
        if pattern.match(text):
            return kind
    return ""


def names(elements: Sequence) -> list[str]:
    """The names of what can be used, in reading order, each once."""
    usable = [e for e in elements if e.role in _USABLE and e.name.strip()]
    return list(dict.fromkeys(" ".join(e.name.split())[:60] for e in sorted(usable, key=lambda e: (e.cy // 24, e.cx))))


def _list(items: Sequence[str], fr: bool, most: int = 8) -> str:
    rest = len(items) - most
    text = ", ".join(items[:most])
    return text + ((f", et {rest} autres" if fr else f", and {rest} more") if rest > 0 else "")


class Whereabouts:
    def __init__(self) -> None:
        self._last: tuple[str, str, list[str]] | None = None

    def answer(self, kind: str, app: str, title: str, elements: Sequence, focus: tuple[str, str, str], lang: str = "en") -> str:
        fr = lang == "fr"
        app = re.sub(r"\.exe$", "", app, flags=re.I) or ("un programme inconnu" if fr else "an unknown program")
        found = names(elements)
        before, self._last = self._last, (app, title, found)
        if kind == "where":
            role, name, value = focus
            on = ""
            if role or name:
                what = " ".join(filter(None, (name or ("sans nom" if fr else "unnamed"), role)))
                on = f" Le clavier est sur : {what}." if fr else f" The keyboard is on: {what}."
                if value and value != name:
                    on += f" Il contient : {value}." if fr else f" It contains: {value}."
            return (f"Tu es dans {app}, fenêtre « {title} »." if fr else f"You are in {app}, in the window \u201c{title}\u201d.") + on
        if kind == "do":
            if not found:
                return "Cette fenêtre ne dit pas à Windows ce qu'elle contient. Demande-moi ce qu'il y a à l'écran." if fr else (
                    "This window doesn't tell Windows what is in it. Ask me what is on the screen instead.")  # fmt: skip
            return (f"Dans {app}, tu peux utiliser : {_list(found, fr)}." if fr else f"In {app} you can use: {_list(found, fr)}.")
        if before is None:
            return "C'est la première fois que je regarde. Redemande-moi plus tard." if fr else "This is my first look. Ask me again later."
        if before[0] != app or before[1] != title:
            return (f"Tu étais dans {before[0]}, « {before[1]} ». Maintenant tu es dans {app}, « {title} »." if fr
                    else f"You were in {before[0]}, \u201c{before[1]}\u201d. Now you are in {app}, \u201c{title}\u201d.")  # fmt: skip
        new, gone = [n for n in found if n not in before[2]], [n for n in before[2] if n not in found]
        if not new and not gone:
            return "Rien n'a changé, autant que je puisse voir." if fr else "Nothing changed, as far as I can tell."
        parts = []
        if new:
            parts.append(f"Nouveau : {_list(new, fr, 6)}." if fr else f"New: {_list(new, fr, 6)}.")
        if gone:
            parts.append(f"Disparu : {_list(gone, fr, 4)}." if fr else f"Gone: {_list(gone, fr, 4)}.")
        return " ".join(parts)
