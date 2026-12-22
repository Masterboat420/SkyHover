"""Saved reusable workflows stored in ~/.skyhover/workflows.json (0-token replay, params + hotkeys)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from freefall.commands import quote

from .config import DATA_DIR

WORKFLOWS_PATH = DATA_DIR / "workflows.json"

_TRIGGER_RE = re.compile(
    r"^\s*(?:please\s+)?(?:run\s+workflow|replay\s+workflow|replay|run)\s+['\"]?(.+?)['\"]?\s*[.!]?\s*$",
    re.I,
)
_PARAM_KV_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s]+)")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclass
class Workflow:
    name: str
    commands: list[str]
    description: str = ""
    mode: str = "drive"
    app: str = ""
    hotkey: str = ""
    created_at: str = ""
    taught: bool = False  # shown by the user: a model may finish it when a step no longer fits


def missing_params(wf: Workflow, params: dict[str, str] | None = None) -> list[str]:
    """Placeholders in `wf` that `params` does not fill, in order of appearance."""
    given = {k.lower() for k in params or {}}
    found = (m.group(1).lower() for cmd in wf.commands for m in _PLACEHOLDER_RE.finditer(cmd))
    return [name for name in dict.fromkeys(found) if name not in given]


def render_commands(wf: Workflow, params: dict[str, str] | None = None) -> list[str]:
    """Substitute {{key}} placeholders in a workflow's commands (case-insensitive)."""
    if not params:
        return list(wf.commands)
    # Values land inside quoted command text, so escape them the way the parser reads them.
    lookup = {k.lower(): quote(v)[1:-1] for k, v in params.items()}

    def _sub(match: re.Match) -> str:
        key = match.group(1).lower()
        return lookup.get(key, match.group(0))

    return [_PLACEHOLDER_RE.sub(_sub, cmd) for cmd in wf.commands]


def _extract_params(text: str) -> tuple[str, dict[str, str]]:
    """Split trailing key=value pairs from a workflow invocation string."""
    params: dict[str, str] = {}
    first_start = len(text)
    for m in _PARAM_KV_RE.finditer(text):
        first_start = min(first_start, m.start())
        val = m.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        params[m.group(1)] = val
    base = text[:first_start].strip() if params else text.strip()
    return base, params


class WorkflowStore:
    def __init__(self, path: Path = WORKFLOWS_PATH) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, dict]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_workflows(self) -> list[Workflow]:
        raw = self._read()
        out: list[Workflow] = []
        for name, item in sorted(raw.items(), key=lambda kv: kv[0].lower()):
            if not isinstance(item, dict):
                continue
            out.append(
                Workflow(
                    name=name,
                    commands=[str(c) for c in (item.get("commands") or []) if str(c).strip()],
                    description=str(item.get("description") or ""),
                    mode=str(item.get("mode") or "drive"),
                    app=str(item.get("app") or ""),
                    hotkey=str(item.get("hotkey") or ""),
                    created_at=str(item.get("created_at") or ""),
                    taught=item.get("taught") is True,
                )
            )
        return out

    def get_workflow(self, name: str) -> Workflow | None:
        target = name.strip().lower()
        for wf in self.list_workflows():
            if wf.name.lower() == target:
                return wf
        return None

    def save_workflow(
        self,
        name: str,
        commands: list[str],
        *,
        description: str = "",
        mode: str = "drive",
        app: str = "",
        hotkey: str = "",
        taught: bool = False,
    ) -> Workflow:
        clean_name = " ".join(name.strip().split())
        if not clean_name:
            raise ValueError("Workflow name cannot be empty")
        clean_cmds = [c.strip() for c in commands if c and c.strip()]
        if not clean_cmds:
            raise ValueError("No commands to save")
        raw = self._read()
        existing_key = next((k for k in raw if k.lower() == clean_name.lower()), None)
        if existing_key and existing_key != clean_name:
            raw.pop(existing_key, None)
        wf = Workflow(
            name=clean_name,
            commands=clean_cmds,
            description=description.strip(),
            mode=mode,
            app=app.strip(),
            hotkey=hotkey.strip(),
            taught=taught,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        raw[clean_name] = {k: v for k, v in asdict(wf).items() if k != "name"}
        self._write(raw)
        return wf

    def delete_workflow(self, name: str) -> bool:
        raw = self._read()
        key = next((k for k in raw if k.lower() == name.strip().lower()), None)
        if key is None:
            return False
        raw.pop(key, None)
        self._write(raw)
        return True

    def match_voice_trigger(self, text: str) -> Workflow | None:
        """Match 'run workflow <name>', 'replay <name>', or exact saved workflow name."""
        res = self.match_voice_trigger_with_params(text)
        return res[0] if res is not None else None

    def match_voice_trigger_with_params(self, text: str) -> tuple[Workflow, dict[str, str]] | None:
        """Match workflow trigger with optional trailing key=value arguments."""
        # Split parameters off first: tidying the whole line would alter values such as "abc!".
        base, params = _extract_params(text.strip())
        base = " ".join(base.split()).rstrip(".!")
        if not base:
            return None
        wf = self.get_workflow(base)
        if wf is None and (m := _TRIGGER_RE.match(base)):
            wf = self.get_workflow(m.group(1))
        return (wf, params) if wf is not None else None
