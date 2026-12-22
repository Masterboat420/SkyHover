"""Finds installed apps by the name a person says: "fusion three sixty" is Autodesk Fusion.

Names come from the list behind the Windows Start menu, so only installed apps can match.
"""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass
from difflib import SequenceMatcher

_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBERS = {w: n for n, w in enumerate(_UNITS)} | {w: 20 + 10 * n for n, w in enumerate(_TENS)}
_NOT_THE_APP = re.compile(r"\b(uninstall|help|readme|documentation|manual|website|release notes)\b", re.I)
GOOD_ENOUGH = 0.8


@dataclass(frozen=True)
class App:
    name: str
    id: str  # its AppUserModelID or path, as the Start menu knows it

    @property
    def target(self) -> str:
        return f"shell:AppsFolder\\{self.id}"


def words(text: str) -> list[str]:
    """Lower-case words with spoken numbers as digits: "three sixty" -> 360, "twenty twenty four" -> 2024."""
    out: list[str] = []
    ten = False  # the last word was a bare "sixty", so a following "five" makes 65
    was_number = False
    for word in re.findall(r"[a-z]+|\d+", text.lower()):
        number = _NUMBERS.get(word)
        if number is None:
            out.append(word)
            ten, was_number = False, word.isdigit()
        elif ten and 0 < number < 10:
            out[-1] = out[-1][:-1] + str(number)
            ten = False
        else:
            if was_number:
                out[-1] += str(number)
            else:
                out.append(str(number))
            ten, was_number = number >= 20, True
    return out


def score(query: str, app: App) -> float:
    asked = words(query)
    joined = "".join(asked)
    if len(joined) < 2:
        return 0.0
    named = words(app.name)
    # The ID often has what people say but the name lacks: AutodeskInc.Fusion360
    tail = "".join(words(re.split(r"[\\.!]", app.id.removesuffix(".exe").removesuffix(".lnk"))[-1])) if "{" not in app.id else ""
    best = 0.0
    for key in filter(None, ("".join(named), tail)):
        if key == joined:
            best = 1.0
        elif len(joined) >= 4:
            best = max(best, SequenceMatcher(None, joined, key).ratio())
    if best < 1 and set(asked) <= set(named):
        best = max(best, 0.97 - 0.02 * (len(named) - len(asked)))
    if _NOT_THE_APP.search(app.name) and not _NOT_THE_APP.search(query):
        best -= 0.4
    return best


class InstalledApps:
    def __init__(self) -> None:
        self._apps: list[App] | None = None
        self._lock = threading.Lock()

    def load(self, *, again: bool = False) -> list[App]:
        """The Start menu's apps. Read once (about half a second), or again on request."""
        with self._lock:
            if self._apps is None or again:
                self._apps = self._read()
            return self._apps

    @staticmethod
    def _read() -> list[App]:
        if sys.platform != "win32":
            return []
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            try:
                items = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items()
                found = [App(str(i.Name), str(i.Path)) for i in items]
                items = None  # release before CoUninitialize
                return found
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            return []

    def preload(self) -> None:
        threading.Thread(target=self.load, name="skyhover-apps", daemon=True).start()

    def find(self, query: str) -> App | None:
        for again in (False, True):  # it may have been installed a moment ago
            ranked = self._ranked(query, again)
            if ranked and ranked[0][0] >= GOOD_ENOUGH:
                return ranked[0][1]
        return None

    def similar(self, query: str) -> list[str]:
        return [app.name for points, app in self._ranked(query, False)[:3] if points >= 0.45]

    def _ranked(self, query: str, again: bool) -> list[tuple[float, App]]:
        scored = [(score(query, app), app) for app in self.load(again=again)]
        return sorted(scored, key=lambda s: (-s[0], len(s[1].name)))


installed = InstalledApps()
