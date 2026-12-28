"""\u201cTell me when the export is done.\u201d The PC waits for one exact thing, without any model.

It looks every few seconds at one window: a progress bar or percentage in it, words that appear, or
the window closing; or at the Downloads folder. When it cannot see the window it waits, because not
seeing something is not the same as it being finished. It only tells; it never does anything.
"""

from __future__ import annotations

import contextlib
import ctypes
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EVERY_S = 3.0
GIVE_UP_S = 12 * 3600.0
MOST = 6
GONE_LOOKS = 2  # this many looks in a row without the progress mean it is over

# What people say -------------------------------------------------------------------------------

_TELL = re.compile(
    r"^\W*(?:(?:hey|ok|okay|and|please|skyhover|can you|could you|will you|s'il te pla[iî]t|peux-tu|tu peux)\W+)*"
    r"(?:(?:tell|notify|alert|warn|ping) me|let me know|give me a (?:shout|sign)|(?:dis|pr[ée]viens|avertis|alerte)[- ]moi|fais[- ]moi signe|me (?:dire|prévenir|avertir))\s+"
    r"(?:when|once|as soon as|quand|d[èe]s que?|lorsque?)\s+(?P<what>.+?)[\s.,!?]*$",
    re.I | re.S,
)
_YOU = re.compile(r"^(?:you(?:'re| are|'ve| have)?|tu (?:as|es)|t'as|vous avez)\s+(?:all )?(?:done|finished|ready|through|fini|termin[ée]|pr[êe]te?)\b", re.I)
_ENDS = (
    r"(?:(?:is|are|has|have|gets?|'s|'re|est|sont|a|ont)\s+)?(?:been\s+|all\s+|completely\s+|enti[èe]rement\s+)?"
    r"(?:done|finished|complete[ds]?|ready|over|through|finish(?:es)?|ends?|stops?|fini(?:e|es|s|t)?|termin[ée](?:e|es|s)?|se termine|pr[êe]te?s?|complet)"
)
_DOWNLOAD = re.compile(rf"^(?:(?:the|my|this|that|le|la|les|mon|mes|ce)\s+)?(?:downloads?|downloading|t[ée]l[ée]chargements?)\s+{_ENDS}$", re.I)
_QUOTED = r"[\"\u201c\u00ab']\s*(?P<{0}>[^\"\u201d\u00bb]+?)\s*[\"\u201d\u00bb']"
_SAYS = re.compile(
    r"^(?:it|this|that|(?:the|this|le|la|l'|cette|cet)\s*(?:screen|window|page|program|app|[ée]cran|fen[êe]tre|programme)|[çc]a|il|elle)\s+(?:says?|shows?|reads?|displays?|dit|affiche|montre)\s+"
    rf"(?:{_QUOTED.format('a')}|(?P<b>.+))$", re.I)  # fmt: skip
_APPEARS = re.compile(
    rf"^(?:the (?:words?|text|message)\s+|le (?:mot|texte|message)\s+)?{_QUOTED.format('a')}\s+(?:(?P<up>appears?|shows? up|comes? up|pops? up|is (?:there|shown|on (?:the )?screen)|appara[iî]t|s'affiche)|"
    r"(?:disappears?|goes away|is gone|dispara[iî]t|s'en va))$", re.I)  # fmt: skip
_REACHES = re.compile(r"^.{2,60}?\s+(?:reaches|hits|gets to|is at|is|atteint|est [àa])\s+(?P<n>\d{1,3})\s*(?:%|percent|per cent|pour ?cent)$", re.I)
_CLOSES = re.compile(r"^(?P<name>.{2,40}?)\s+(?:closes|is closed|has closed|quits|has quit|exits|shuts|se ferme|est ferm[ée]e?|s'est ferm[ée]e?)$", re.I)
_FINISHES = re.compile(rf"^(?P<name>.{{2,60}}?)\s*{_ENDS}$", re.I)
# Things a PC works on. Of other things, such as a meeting, it cannot see the end
_WORK = re.compile(
    r"\b(?:it|this|that|everything|exports?|exporting|renders?|rendering|uploads?|uploading|install\w*|setup|updates?|updating|conver\w+|cop(?:y|ies|ying)|transfers?|builds?|building|"
    r"compil\w+|slic\w+|prints?|printing|scans?|scanning|backups?|sync\w*|process(?:ing)?|calculat\w+|simulation|video|encoding|loading|saving|progress|bar|"
    r"[çc]a|c'|tout|l'export\w*|rendu|envoi|mise [àa] jour|conversion|copie|transfert|compilation|d[ée]coupe|impression|sauvegarde|synchronisation|traitement|calcul|chargement|barre)\b", re.I)  # fmt: skip
_CANCEL = re.compile(
    r"^\W*(?:please )?(?:(?:stop|cancel|forget)\s+(?:waiting|watching|looking)\s+(?:for|out for)\s+.+|you (?:don't|do not) (?:have|need) to tell me (?:when|any ?more).*|don't tell me when .+|"
    r"(?:arr[êe]te) d'attendre\s+.+|(?:ne )?me (?:pr[ée]viens|dis) (?:pas|plus) quand .+)$", re.I)  # fmt: skip


@dataclass(frozen=True)
class Wish:
    kind: str  # "you" | "download" | "text" | "gone" | "percent" | "closes" | "done"
    what: str = ""  # as they said it
    words: str = ""  # to look for on the screen, or the program's name
    percent: int = 0
    sure: bool = True  # False: only if there really is something like it in the window


def parse(text: str) -> Wish | None:
    """What to wait for, or None if the PC cannot see that by itself, or nothing was asked."""
    m = _TELL.match(" ".join(text.replace("\u2019", "'").split()))
    if m is None:
        return None
    what = m["what"].strip(" .,!?")
    if _YOU.match(what):
        return Wish("you", what)
    if _DOWNLOAD.match(what):
        return Wish("download", what)
    if a := _APPEARS.match(what):
        return Wish("text" if a["up"] else "gone", what, a["a"])
    if s := _SAYS.match(what):
        return Wish("text", what, (s["a"] or s["b"]).strip(" .'\"\u201c\u201d\u00ab\u00bb"))
    if r := _REACHES.match(what):
        return Wish("percent", what, percent=min(100, int(r["n"])))
    if c := _CLOSES.match(what):
        return Wish("closes", what, re.sub(r"^(?:the|this|le|la|l')\s*", "", c["name"], flags=re.I))
    if f := _FINISHES.match(what):
        return Wish("done", what, sure=bool(_WORK.search(f["name"])))
    return None


def cancels(text: str) -> bool:
    return bool(_CANCEL.match(text.replace("\u2019", "'")))


# What can be seen ------------------------------------------------------------------------------

_PERCENT = re.compile(r"(?<![\d.,])(\d{1,3})(?:[.,]\d+)?\s?%")
_BUSY = re.compile(
    r"\b(?:(?:export|render|sav|copy|mov|download|upload|load|process|install|convert|slic|prepar|extract|compress|updat|generat|calculat|build|encod|synchroni[sz]|import|scann|writ)ing\b|"
    r"please wait|time (?:left|remaining)|remaining|(?:exportation|enregistrement|copie|installation|chargement|traitement|conversion|t[ée]l[ée]chargement|calcul|rendu) en cours|"
    r"veuillez patienter|temps restant)", re.I)  # fmt: skip


@dataclass(frozen=True)
class Look:
    """One look at a window."""

    there: bool = True  # the window still exists
    seen: bool = True  # and could be read
    title: str = ""
    bars: tuple[float, ...] = ()  # progress bars, in percent
    percents: tuple[float, ...] = ()  # percentages in its texts, which can also be a zoom level
    lines: tuple[str, ...] = ()
    picture: bool = False  # read from the picture, so it has to stay visible

    def has(self, words: str) -> bool:
        want = _flat(words)
        return bool(want) and any(want in _flat(line) for line in (self.title, *self.lines))

    @property
    def working(self) -> bool:
        """Whether it says that it is busy, percentages aside."""
        return any(b < 100 for b in self.bars) or any(_BUSY.search(line) for line in (self.title, *self.lines) if len(line) < 90)

    @property
    def busy(self) -> bool:
        return self.working or any(p < 100 for p in self.percents)


def _flat(text: str) -> str:
    return f" {' '.join(re.findall(r'[^\W_]+', text.lower()))} " if text.strip() else ""


def percents(*texts: str) -> tuple[float, ...]:
    return tuple(float(m[1]) for text in texts if len(text) < 90 for m in _PERCENT.finditer(text) if float(m[1]) <= 100)


@dataclass
class Item:
    """One thing that is waited for."""

    id: int
    wish: Wish
    place: str = ""  # the program, as people call it
    hwnd: int = 0
    began: float = 0.0
    remote: bool = False
    first: Look | None = None  # what it looked like when the user asked
    still: frozenset[float] | None = None  # percentages that never moved, so they are something else
    busy_seen: bool = False
    high: float = 0.0  # the furthest it got
    missing: int = 0
    files: frozenset[str] = field(default_factory=frozenset)

    def about(self) -> str:
        return f"When {self.wish.what}" + (f", in {self.place}" if self.place and self.wish.kind != "closes" else "")

    def judge(self, look: Look) -> str:
        """What to tell the user after this look, or "" to go on waiting."""
        kind, where = self.wish.kind, self.place or "that window"
        if not look.there:
            if kind == "closes":
                return f"{self.place or 'The program'} has closed."
            if kind in ("done", "percent") and self.busy_seen:
                return f"The window in {where} has closed, so it is probably finished." + (f" The last I saw was {self.high:.0f}%." if self.high else "")
            return f"The window in {where} was closed before I saw that."
        if not look.seen or kind == "closes":
            return ""
        if kind in ("text", "gone"):
            found = look.has(self.wish.words)
            if kind == "text":
                return f"{where} now shows \u201c{self.wish.words}\u201d." if found else ""
            self.busy_seen = self.busy_seen or found
            self.missing = 0 if found else self.missing + 1
            return f"\u201c{self.wish.words}\u201d is gone from {where}." if self.busy_seen and self.missing >= GONE_LOOKS else ""
        if kind == "change":
            return f"Something has changed in {where}." if self._changed(look) else ""
        shown = frozenset((*look.percents, *look.bars))
        if self.still is None:
            self.still = frozenset(look.percents) | {b for b in look.bars if b >= 100}
        self.still &= shown
        moving = [p for p in shown if p not in self.still]
        now = max(moving, default=None)
        if now is not None:
            self.busy_seen, self.high = True, max(self.high, now)
        if kind == "percent":
            return f"It is at {now:.0f}% in {where}." if now is not None and now >= self.wish.percent else ""
        if (now is not None and min(moving) >= 100) or (self.busy_seen and look.bars and min(look.bars) >= 100):
            return f"Finished in {where}: it says 100%."
        if now is not None or look.working:
            self.busy_seen, self.missing = True, 0
            return ""
        self.missing += 1
        return f"It looks finished in {where}: the progress is gone." if self.busy_seen and self.missing >= GONE_LOOKS else ""


    def _changed(self, look: Look) -> bool:
        if self.first is None:
            self.first = look
            return False
        before, after = ({_flat(line) for line in (one.title, *one.lines)} for one in (self.first, look))
        return len(before ^ after) > max(2, 0.2 * len(before | after)) or self.first.title != look.title


# Files on their way ----------------------------------------------------------------------------

_PARTIAL = (".crdownload", ".part", ".partial", ".download", ".opdownload")


def downloads_folder() -> Path:
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            wanted = (ctypes.c_byte * 16).from_buffer_copy(bytes.fromhex("90e24d37 3f12 6545 9164 39c4925e467b".replace(" ", "")))
            found = ctypes.c_wchar_p()
            if ctypes.WinDLL("shell32").SHGetKnownFolderPath(ctypes.byref(wanted), 0, None, ctypes.byref(found)) == 0 and found.value:
                path = Path(found.value)
                ctypes.WinDLL("ole32").CoTaskMemFree(found)
                return path
    return Path.home() / "Downloads"


class Downloads:
    """The names in the Downloads folder. Files are never opened."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or downloads_folder()
        self._sizes: dict[str, int] = {}

    def names(self) -> frozenset[str]:
        try:
            return frozenset(p.name for p in self.folder.iterdir() if p.is_file() and not p.name.startswith("~"))
        except OSError:
            return frozenset()

    @staticmethod
    def partial(names: Iterable[str]) -> frozenset[str]:
        return frozenset(n for n in names if n.lower().endswith(_PARTIAL))

    def judge(self, item: Item) -> str:
        names = self.names()
        coming = self.partial(names)
        if coming:
            item.busy_seen = True
            return ""
        fresh = sorted(n for n in names - item.files if not n.lower().endswith((".tmp", ".ini")))
        for name in fresh:
            try:
                size = (self.folder / name).stat().st_size
            except OSError:
                continue
            if size and self._sizes.get(name) == size:  # it has stopped growing
                return f"The download is finished: {name}"
            self._sizes[name] = size
        if fresh:
            return ""
        item.missing += 1
        return "The download has stopped, but I don't see a finished file. It may have been cancelled." if item.busy_seen and item.missing > GONE_LOOKS else ""


# Looking at Windows ----------------------------------------------------------------------------


class Windows:
    """Reads one window: its title, its progress bars and texts, and else the picture of it."""

    def __init__(self, blocked: Callable[[], Iterable[str]] = lambda: ()) -> None:
        from .screen_cache import WindowsReader

        self._reader, self._blocked = WindowsReader(), blocked
        self._reader.prepare()

    def init_thread(self) -> None:
        self._reader.init_thread()

    def find(self, name: str, exclude: Iterable[int] = ()) -> tuple[int, str]:
        """(window, what people call it) of an open program, or (0, "")."""
        from .uia import open_windows

        want = _flat(name)
        for hwnd, title, program in open_windows(exclude):
            if want.strip() and (want in _flat(program) or want in _flat(title)):
                return hwnd, program or title
        return 0, ""

    def look(self, hwnd: int, *, read: bool = True) -> Look:
        from .controls import shared
        from .screen_cache import is_blocked
        from .uia import _process_name_for_pid

        user32 = ctypes.WinDLL("user32")
        if not user32.IsWindow(wintypes.HWND(hwnd)) or not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return Look(there=False)
        title, pid = ctypes.create_unicode_buffer(300), wintypes.DWORD()
        user32.GetWindowTextW(wintypes.HWND(hwnd), title, 300)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not read:
            return Look(title=title.value)
        if is_blocked(_process_name_for_pid(pid.value), title.value, self._blocked()):
            return Look(seen=False)
        bars, texts = shared.progress(hwnd)
        found = percents(title.value, *texts)
        if bars or found or len(texts) >= 8:  # Windows knows what is in there, even when something covers it
            return Look(title=title.value, bars=tuple(bars), percents=found, lines=tuple(texts))
        if user32.IsIconic(wintypes.HWND(hwnd)):
            return Look(seen=False, title=title.value)
        lines = self._picture(hwnd)
        if lines is None:
            return Look(seen=False, title=title.value)
        return Look(title=title.value, percents=percents(title.value, *lines), lines=(*texts, *lines), picture=True)

    def _picture(self, hwnd: int) -> list[str] | None:
        """The words in its picture, read on this PC. None if something covers it."""
        if self._reader.has_password_field(hwnd):
            return None
        got = self._reader.grab(hwnd)
        if got is None:
            return None
        image, left, top = got
        w, h = image.size
        points = [(left + w * x / 8, top + h * y / 8) for x in (1, 4, 7) for y in (1, 4, 7)]
        if sum(self._reader.belongs_to(hwnd, x, y) for x, y in points) < len(points):
            return None
        return [" ".join(text.split()) for text, _x, _y in self._reader.read_lines(image) if text.strip()]


class Teller:
    """Waits in the background. `tell(item, text)` is called on its own thread, once for each item."""

    def __init__(self, tell: Callable[[Item, str], None], *, eyes: Any = None, downloads: Downloads | None = None, every: float = EVERY_S, now: Callable[[], float] = time.monotonic) -> None:
        self._tell, self._eyes, self._downloads, self._every, self._now = tell, eyes, downloads, every, now
        self.items: list[Item] = []
        self._lock = threading.Lock()
        self._last = 0
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False

    def add(self, wish: Wish, *, hwnd: int = 0, place: str = "", remote: bool = False, first: Look | None = None) -> Item | None:
        """None if there are too many already."""
        with self._lock:
            if len(self.items) >= MOST or self._closed:
                return None
            self._last += 1
            item = Item(self._last, wish, place, hwnd, self._now(), remote)
            if first is not None:
                item.judge(first)
            if wish.kind == "download":
                self._downloads = self._downloads or Downloads()
                names = self._downloads.names()
                item.files, item.busy_seen = names, bool(Downloads.partial(names))
            self.items = [*self.items, item]
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="skyhover-tell-me", daemon=True)
                self._thread.start()
            return item

    def remove(self, id: int) -> None:
        with self._lock:
            self.items = [i for i in self.items if i.id != id]

    def clear(self) -> int:
        with self._lock:
            count, self.items = len(self.items), []
            return count

    def close(self) -> None:
        self._closed = True
        self.clear()
        self._wake.set()

    def _run(self) -> None:
        with contextlib.suppress(Exception):
            if self._eyes is not None and hasattr(self._eyes, "init_thread"):
                self._eyes.init_thread()
        while not self._wake.wait(self._every):
            with self._lock:
                if not self.items:
                    self._thread = None
                    return
                items = list(self.items)
            for item in items:
                try:
                    text = self._look(item)
                except Exception:
                    continue  # the next look may work
                if text and any(i.id == item.id for i in self.items):
                    self.remove(item.id)
                    self._tell(item, text)

    def _look(self, item: Item) -> str:
        if self._now() - item.began > GIVE_UP_S:
            return f"I've waited 12 hours and didn't see it, so I stopped looking: {item.wish.what}"
        if item.wish.kind == "download":
            assert self._downloads is not None
            return self._downloads.judge(item)
        return item.judge(self._eyes.look(item.hwnd, read=item.wish.kind != "closes"))
