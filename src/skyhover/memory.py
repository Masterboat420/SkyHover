"""Optional persistent cross-task / cross-restart memory stored in ~/.skyhover/memory.json."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import DATA_DIR

MEMORY_PATH = DATA_DIR / "memory.json"
MAX_TASK_ENTRIES = 30
MAX_PINNED_NOTES = 25


@dataclass
class MemoryEntry:
    timestamp: str
    kind: str  # "task" | "note"
    app: str
    task: str
    summary: str
    pinned: bool = False


class MemoryStore:
    """Bounded persistent memory store (pinned notes + latest 30 task summaries)."""

    def __init__(self, path: Path = MEMORY_PATH) -> None:
        self.path = Path(path)

    def _read_raw(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _write_raw(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_entries(self) -> list[MemoryEntry]:
        out: list[MemoryEntry] = []
        for item in self._read_raw():
            if not isinstance(item, dict):
                continue
            out.append(
                MemoryEntry(
                    timestamp=str(item.get("timestamp") or ""),
                    kind=str(item.get("kind") or "task"),
                    app=str(item.get("app") or ""),
                    task=str(item.get("task") or ""),
                    summary=str(item.get("summary") or ""),
                    pinned=bool(item.get("pinned", False)),
                )
            )
        return out

    def _save_entries(self, entries: list[MemoryEntry]) -> None:
        pinned = [e for e in entries if e.pinned or e.kind == "note"][-MAX_PINNED_NOTES:]
        tasks = [e for e in entries if not (e.pinned or e.kind == "note")][-MAX_TASK_ENTRIES:]
        self._write_raw([asdict(e) for e in pinned + tasks])

    def record_task(self, task: str, summary: str, app: str = "") -> MemoryEntry:
        clean_task = " ".join(task.strip().split())[:260]
        clean_sum = " ".join(summary.strip().split())[:360]
        entry = MemoryEntry(
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            kind="task",
            app=app.strip(),
            task=clean_task,
            summary=clean_sum,
            pinned=False,
        )
        entries = self.list_entries()
        entries.append(entry)
        self._save_entries(entries)
        return entry

    def add_note(self, text: str, app: str = "") -> MemoryEntry:
        clean = " ".join(text.strip().split())[:300]
        if not clean:
            raise ValueError("Note cannot be empty")
        entry = MemoryEntry(
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            kind="note",
            app=app.strip(),
            task="",
            summary=clean,
            pinned=True,
        )
        entries = self.list_entries()
        # Avoid exact duplicates
        if not any(e.pinned and e.summary.lower() == clean.lower() for e in entries):
            entries.append(entry)
            self._save_entries(entries)
        return entry

    def clear(self, *, include_pinned: bool = True) -> None:
        if include_pinned:
            self._write_raw([])
        else:
            pinned = [asdict(e) for e in self.list_entries() if e.pinned or e.kind == "note"]
            self._write_raw(pinned)

    def format_prompt_block(self, max_chars: int = 2400) -> str:
        """Render pinned notes first, then recent task outcomes (newest last)."""
        entries = self.list_entries()
        if not entries:
            return ""
        pinned = [e for e in entries if e.pinned or e.kind == "note"]
        tasks = [e for e in entries if not (e.pinned or e.kind == "note")]

        header = "[PERSISTENT MEMORY — context from prior tasks]"
        lines: list[str] = []
        for e in pinned:
            app_tag = f"[{e.app}] " if e.app else ""
            lines.append(f"- Note {app_tag}{e.summary}")

        task_lines: list[str] = []
        for e in tasks:
            app_tag = f" ({e.app})" if e.app else ""
            task_lines.append(f"- Prior task{app_tag}: {e.task} -> {e.summary}")

        # Keep pinned notes + as many newest task lines as fit in max_chars
        used = len(header) + sum(len(l) + 1 for l in lines)
        kept_tasks: list[str] = []
        for tl in reversed(task_lines):
            if used + len(tl) + 1 > max_chars:
                break
            kept_tasks.append(tl)
            used += len(tl) + 1
        kept_tasks.reverse()

        all_lines = lines + kept_tasks
        if not all_lines:
            return ""
        return header + "\n" + "\n".join(all_lines)
