"""A way back from the last jobs: files that were moved or renamed, and documents that were changed.

Before a job acts, the user's own folders are listed (names only) and the document in front is
copied. Going back never destroys anything: files return only to a free place, and the present
version of a document is kept before the earlier one is put back.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

MOST_FILES = 20000
MOST_SECONDS = 2.5
DEPTH = 4
BIGGEST_COPY = 100 * 1024 * 1024
KEEP_JOBS, KEEP_DAYS, KEEP_BYTES = 6, 7, 500 * 1024 * 1024
_SKIP = frozenset({"node_modules", ".git", ".venv", "venv", "__pycache__", "$recycle.bin", "appdata"})
_NOT_HERE = 0x00400000 | 0x00001000 | 0x00040000  # kept online only: reading it would download it

_WANTS_RE = re.compile(
    r"^\W*(?:(?:please|ok|okay|no|hey|can you|could you|now|non|peux[- ]tu)\W+)*"
    r"(?:undo(?:\W+(?:that|it|this|all of (?:it|that)|everything|the last (?:job|one|task|thing)|what you (?:just )?did))?"
    r"|put (?:it|them|that|everything|the files|those) back(?:\W+(?:where (?:it|they) (?:was|were)|how (?:it|they) (?:was|were)))?"
    r"|annule(?:\W+(?:ça|ca|cela|tout|le dernier))?|remets(?:\W+(?:tout|ça|ca|les fichiers))?(?:\W+(?:en place|comme avant))?)"
    r"(?:\W+(?:please|s'il te pla[iî]t))?\W*$",
    re.I,
)


def wants_undo(text: str) -> bool:
    return bool(_WANTS_RE.match(text))


def user_folders() -> list[Path]:
    """Desktop, Documents, Downloads, Pictures, Music and Videos, wherever they really are."""
    if sys.platform != "win32":
        return []
    ids = (
        "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "374DE290-123F-4565-9164-39C4925E467B",
        "33E28130-4E1E-4676-835A-98395C3BC3BB", "4BD8D571-6D19-48D3-BE97-422220080E43", "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    )  # fmt: skip
    import uuid

    shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    found = []
    for text in ids:
        guid, out = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le), ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0 and out.value:
            found.append(Path(out.value))
            ole32.CoTaskMemFree(out)
    return [f for f in dict.fromkeys(found) if f.is_dir()]


@dataclass(frozen=True)
class Entry:
    path: str
    folder: bool
    size: int
    changed: int


def listing(folders: Iterable[Path], most_s: float = MOST_SECONDS) -> dict[tuple[int, int], Entry] | None:
    """Everything in `folders` by its number on the disk, which stays the same when it is moved. None if that is too much."""
    out: dict[tuple[int, int], Entry] = {}
    until = time.monotonic() + most_s
    todo = [(str(f), 1) for f in folders]
    while todo:
        folder, depth = todo.pop()
        try:
            with os.scandir(folder) as inside:
                for item in inside:
                    if item.name.lower() in _SKIP or item.is_symlink():
                        continue
                    info = os.stat(item.path, follow_symlinks=False)
                    is_folder = item.is_dir(follow_symlinks=False)
                    out[info.st_dev, info.st_ino] = Entry(item.path, is_folder, 0 if is_folder else info.st_size, info.st_mtime_ns)
                    if is_folder and depth < DEPTH:
                        todo.append((item.path, depth + 1))
        except OSError:
            continue
        if len(out) > MOST_FILES or time.monotonic() > until:
            return None
    return out


@dataclass
class Changes:
    moved: list[list[str]] = field(default_factory=list)  # [before, after]
    made: list[str] = field(default_factory=list)  # new folders
    gone: list[str] = field(default_factory=list)
    copies: list[list[str]] = field(default_factory=list)  # [document, copy of it as it was]
    what: str = ""  # the request
    at: float = 0.0
    undone: bool = False


def compare(before: dict, after: dict) -> Changes:
    out = Changes()
    lost = {k: e for k, e in before.items() if k not in after}
    new = {k: e for k, e in after.items() if k not in before}
    pairs = [(before[k], after[k]) for k in before.keys() & after.keys() if before[k].path != after[k].path]
    for key, old in list(lost.items()):  # moved to another disk: a new number, but the same file
        twin = next(
            (k for k, e in new.items() if not e.folder and not old.folder and (e.size, e.changed) == (old.size, old.changed)
             and os.path.basename(e.path) == os.path.basename(old.path)), None,
        )  # fmt: skip
        if twin is not None:
            pairs.append((old, new.pop(twin)))
            del lost[key]
    folders = {o.path: n.path for o, n in pairs if o.folder}
    for old, now in pairs:
        parent = os.path.dirname(old.path)
        while parent not in folders and len(parent) > 3:
            parent = os.path.dirname(parent)
        if parent in folders and now.path == folders[parent] + old.path[len(parent):]:
            continue  # it only went along with its folder
        out.moved.append([old.path, now.path])
    out.moved.sort()
    out.made = sorted((e.path for e in new.values() if e.folder), key=len, reverse=True)
    out.gone = sorted(e.path for e in lost.values())
    return out


def _recent_documents() -> list[Path]:
    """What Windows lists as recently opened, the newest first."""
    folder = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"
    try:
        links = sorted(folder.glob("*.lnk"), key=lambda p: p.stat().st_mtime, reverse=True)[:80]
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            shell = win32com.client.Dispatch("WScript.Shell")
            found = [Path(shell.CreateShortcut(str(link)).TargetPath) for link in links]
            shell = None
            return [p for p in found if p.suffix]
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return []


def document_in(title: str, documents: Iterable[Path]) -> Path | None:
    """The document a window title names, such as "Budget.xlsx - Excel"."""
    low = title.lower()
    for full in (True, False):
        for path in documents:
            name = path.name.lower() if full else path.stem.lower()
            if len(name) >= 4 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", low):
                return path
    return None


class SafetyNet:
    """One per app. `begin`, `protect` and `finish` belong to the engine; `last` and `undo` to the user."""

    def __init__(self, folder: Path, *, folders: Callable[[], list[Path]] = user_folders, documents: Callable[[], list[Path]] = _recent_documents) -> None:
        self._folder, self._folders, self._documents = folder, folders, documents
        self._lock = threading.Lock()
        self._before: dict | None = None
        self._ready = threading.Event()
        self._now: Changes | None = None
        self._here: Path | None = None
        self._titles: set[str] = set()
        self._known: list[Path] = []

    # During a job ------------------------------------------------------------------------------

    def begin(self, what: str) -> None:
        """Start listing in the background. The job may look and think meanwhile."""
        self._ready.clear()
        self._before, self._titles = None, set()
        self._now = Changes(what=what[:200], at=time.time())
        self._here = self._folder / time.strftime("%Y%m%d-%H%M%S")

        def _work() -> None:
            try:
                self._known = self._documents()
                self._before = listing(self._folders())
            finally:
                self._ready.set()

        threading.Thread(target=_work, name="skyhover-undo", daemon=True).start()

    def protect(self, title: str) -> None:
        """Called before something is done in a window: waits for the list and copies the document in it."""
        if self._now is None:
            return
        self._ready.wait(MOST_SECONDS + 0.5)
        if title in self._titles:
            return
        self._titles.add(title)
        document = document_in(title, self._known)
        if document is None or any(c[0] == str(document) for c in self._now.copies):
            return
        try:
            info = document.stat()
            if info.st_size > BIGGEST_COPY or getattr(info, "st_file_attributes", 0) & _NOT_HERE:
                return
            self._here.mkdir(parents=True, exist_ok=True)
            copy = self._here / f"{len(self._now.copies)}-{document.name}"
            shutil.copy2(document, copy)
            self._now.copies.append([str(document), str(copy)])
        except OSError:
            pass

    def finish(self) -> Changes | None:
        """What the job did to files, or None."""
        now, self._now = self._now, None
        if now is None:
            return None
        if self._before is not None and self._ready.is_set():
            after = listing(self._folders())
            if after is not None:
                seen = compare(self._before, after)
                now.moved, now.made, now.gone = seen.moved, seen.made, seen.gone
        self._before = None
        now.copies = [c for c in now.copies if self._differs(*c)] or now.copies  # a program may save only later
        if not (now.moved or now.copies):
            return None
        self._here.mkdir(parents=True, exist_ok=True)
        self._write(self._here, now)
        self._clean()
        return now

    @staticmethod
    def _differs(document: str, copy: str) -> bool:
        try:
            a, b = os.stat(document), os.stat(copy)
            return (a.st_size, a.st_mtime_ns) != (b.st_size, b.st_mtime_ns)
        except OSError:
            return True

    # Going back ----------------------------------------------------------------------------------

    @staticmethod
    def _write(folder: Path, changes: Changes) -> None:
        (folder / "job.json").write_text(json.dumps(asdict(changes), indent=1), encoding="utf-8")

    def _jobs(self) -> list[Path]:
        try:
            return sorted((p for p in self._folder.iterdir() if (p / "job.json").is_file()), reverse=True)
        except OSError:
            return []

    def last(self) -> tuple[Path, Changes] | None:
        """The newest job that can still be undone."""
        with self._lock:
            for folder in self._jobs():
                try:
                    changes = Changes(**json.loads((folder / "job.json").read_text(encoding="utf-8")))
                except (OSError, ValueError, TypeError):
                    continue
                if changes.undone:
                    continue
                changes.copies = [c for c in changes.copies if self._differs(*c)]
                if changes.moved or changes.copies:
                    return folder, changes
        return None

    @staticmethod
    def describe(changes: Changes) -> str:
        parts = []
        if n := len(changes.moved):
            one = f"\u201c{os.path.basename(changes.moved[0][0])}\u201d"
            parts.append(f"put {one} back where it was" if n == 1 else f"put {n} files and folders back where they were")
        for document, _copy in changes.copies[:2]:
            parts.append(f"bring back the earlier version of \u201c{os.path.basename(document)}\u201d")
        return " and ".join(parts)

    def undo(self) -> tuple[bool, str]:
        """(all of it worked, what to tell the user)."""
        found = self.last()
        if found is None:
            return False, "There is nothing I can undo."
        folder, changes = found
        back, stuck = 0, []
        for old, now in sorted(changes.moved, key=lambda m: -len(m[1])):  # what is deepest first
            try:
                if not os.path.exists(now) or os.path.exists(old):
                    raise OSError("not there any more, or its old place is taken")
                os.makedirs(os.path.dirname(old), exist_ok=True)
                shutil.move(now, old)
                back += 1
            except OSError:
                stuck.append(os.path.basename(now))
        for made in changes.made:  # folders the job made, if nothing is left in them
            try:
                os.rmdir(made)
            except OSError:
                pass
        documents = []
        for n, (document, copy) in enumerate(changes.copies):
            try:
                if os.path.exists(document):
                    shutil.copy2(document, folder / f"present-{n}-{os.path.basename(document)}")
                shutil.copy2(copy, document)
                documents.append(os.path.basename(document))
            except OSError:
                stuck.append(os.path.basename(document))
        changes.undone = True
        self._write(folder, changes)
        said = []
        if back:
            said.append("It is back where it was." if back == 1 else f"{back} files and folders are back where they were.")
        if documents:
            names = " and ".join(f"\u201c{d}\u201d" for d in documents)
            said.append(f"The earlier version of {names} is back. If it is open, close it without saving and open it again.")
        if stuck:
            said.append(f"I couldn't undo this: {', '.join(stuck[:4])}{' and more' if len(stuck) > 4 else ''}. It may be open, or its old place is taken.")
        return not stuck, " ".join(said) or "There was nothing left to undo."

    def _clean(self) -> None:
        """Old jobs go, and anything beyond the space allowed."""
        total = 0
        for n, folder in enumerate(self._jobs()):
            size = sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
            total += size
            old = time.time() - folder.stat().st_mtime > KEEP_DAYS * 86400
            if n >= KEEP_JOBS or old or (total > KEEP_BYTES and n):
                shutil.rmtree(folder, ignore_errors=True)

    def clear(self) -> None:
        for folder in self._jobs():
            shutil.rmtree(folder, ignore_errors=True)
