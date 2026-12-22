"""Connectors (MCP servers): doing things in a program directly instead of by mouse and keyboard.

They are set up once in SkyHover and work with every model, because SkyHover makes the calls. That
also lets it ask before anything is changed. What a connector answers is information for the
model, never an instruction.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

START_S, CALL_S = 40.0, 120.0
LONGEST_ANSWER = 7000
LIST_ALL_TOOLS = 24  # with more than this the model first asks what a connector can do
USE_RE = re.compile(r"^\s*use\s+([\w-]+)\.([\w./-]+)\s*(\{.*\})?\s*$", re.S)
TOOLS_RE = re.compile(r"^\s*tools\s+([\w-]+)\s*$", re.I)


@dataclass
class Connector:
    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    on: bool = True
    ask: str = "changes"  # "changes" (before anything that may change something) | "always" | "never"

    @property
    def about(self) -> str:
        """Where it leads, without keys that may stand among its settings."""
        return self.url.split("?")[0] if self.url else " ".join([Path(self.command).name, *(a for a in self.args[:3] if len(a) < 60)])


def _short(name: str) -> str:
    return re.sub(r"[^\w-]+", "-", name.strip().lower()).strip("-")[:32]


def read_entry(name: str, raw: dict) -> Connector | None:
    """One connector as Claude, Codex, Gemini, Cursor and others write it down."""
    url = str(raw.get("url") or raw.get("serverUrl") or raw.get("httpUrl") or "")
    command = str(raw.get("command") or "")
    if not _short(name) or not (command or re.match(r"https?://", url)):
        return None
    pairs = lambda key: {str(k): str(v) for k, v in (raw.get(key) or {}).items()}  # noqa: E731
    return Connector(_short(name), command, [str(a) for a in raw.get("args") or []], pairs("env"), url, pairs("headers") or pairs("http_headers"),
                     on=raw.get("disabled") is not True and raw.get("enabled") is not False)  # fmt: skip


def typed_in(name: str, text: str) -> Connector | None:
    """From what the user pasted: an address, a command line, or a piece of another app's settings."""
    text = text.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        for key in ("mcpServers", "mcp_servers", "servers"):
            data = data.get(key, data)
        if isinstance(data, dict) and not ({"command", "url"} & data.keys()) and data:
            name, data = next(iter(data.items()))
        return read_entry(name, data) if isinstance(data, dict) else None
    if re.match(r"https?://\S+$", text):
        return read_entry(name, {"url": text})
    import shlex

    try:
        parts = [p.strip('"') for p in shlex.split(text, posix=False)]
    except ValueError:
        return None
    return read_entry(name, {"command": parts[0], "args": parts[1:]}) if parts else None


def elsewhere(home: Path | None = None, roaming: Path | None = None) -> dict[str, list[Connector]]:
    """Connectors set up in other apps on this PC, by app."""
    home, roaming = home or Path.home(), roaming or Path(os.environ.get("APPDATA", str(Path.home())))
    places = {
        "Claude Code": (home / ".claude.json", "mcpServers"),
        "Claude": (roaming / "Claude" / "claude_desktop_config.json", "mcpServers"),
        "Codex": (home / ".codex" / "config.toml", "mcp_servers"),
        "Gemini CLI": (home / ".gemini" / "settings.json", "mcpServers"),
        "Antigravity": (home / ".gemini" / "antigravity" / "mcp_config.json", "mcpServers"),
        "Cursor": (home / ".cursor" / "mcp.json", "mcpServers"),
    }
    found = {}
    for app, (path, key) in places.items():
        try:
            text = path.read_text(encoding="utf-8-sig")
            data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text or "{}")
            entries = [read_entry(n, raw) for n, raw in (data.get(key) or {}).items() if isinstance(raw, dict)]
        except (OSError, ValueError, AttributeError):
            continue
        if entries := [e for e in entries if e]:
            found[app] = entries
    return found


@dataclass
class Tool:
    name: str
    about: str
    needs: str  # its arguments, in short
    only_reads: bool
    harmless: bool = False  # it says that it only adds, so one yes is enough for a job


def _arguments(schema: dict) -> str:
    must = set(schema.get("required") or [])
    rows = []
    for key, what in list((schema.get("properties") or {}).items())[:12]:
        kind = what.get("type") if isinstance(what, dict) else ""
        choices = what.get("enum") if isinstance(what, dict) else None
        rows.append(f"{key}{'' if key in must else '?'}: {'|'.join(map(str, choices[:6])) if choices else kind or 'any'}")
    return ", ".join(rows)


class _Link:
    """One running connector. It lives in a task of its own, which is where MCP needs its calls to be made."""

    def __init__(self, connector: Connector) -> None:
        self.connector = connector
        self.tools: dict[str, Tool] = {}
        self.problem = ""
        self.ready = asyncio.Event()
        self._calls: asyncio.Queue = asyncio.Queue()
        self._task = asyncio.create_task(self._live())

    async def _live(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamablehttp_client

        c = self.connector
        try:
            if c.url:
                way = streamablehttp_client(c.url, headers=c.headers or None)
            else:
                # npx, uvx and the like are scripts on Windows, which have to be found first
                command = shutil.which(c.command) or c.command
                way = stdio_client(StdioServerParameters(command=command, args=c.args, env={**os.environ, **c.env}), errlog=open(os.devnull, "w"))  # noqa: SIM115
            async with way as streams, ClientSession(streams[0], streams[1]) as session:
                await asyncio.wait_for(session.initialize(), START_S)
                for tool in (await asyncio.wait_for(session.list_tools(), START_S)).tools:
                    hints = tool.annotations
                    about = " ".join((tool.description or "").split())
                    self.tools[tool.name] = Tool(tool.name, about, _arguments(tool.inputSchema or {}), bool(hints and hints.readOnlyHint), bool(hints and hints.destructiveHint is False))
                self.ready.set()
                while (call := await self._calls.get()) is not None:
                    name, arguments, answer = call
                    try:
                        result = await asyncio.wait_for(session.call_tool(name, arguments), CALL_S)
                        if not answer.done():
                            answer.set_result(result)
                    except Exception as exc:
                        if not answer.done():
                            answer.set_exception(exc)
                        if not isinstance(exc, asyncio.TimeoutError) and "closed" in str(exc).lower():
                            raise
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            self.problem = _plain_problem(exc, c)
        finally:
            if not self.problem:
                self.problem = "It has stopped."
            self.ready.set()
            while not self._calls.empty():
                if (call := self._calls.get_nowait()) is not None and not call[2].done():
                    call[2].set_exception(RuntimeError(self.problem))

    @property
    def running(self) -> bool:
        return self.ready.is_set() and not self._task.done()

    async def call(self, name: str, arguments: dict) -> Any:
        if self._task.done():
            raise RuntimeError(self.problem or "It has stopped.")
        answer = asyncio.get_running_loop().create_future()
        await self._calls.put((name, arguments, answer))
        return await answer

    async def close(self) -> None:
        await self._calls.put(None)
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(self._task), 3)
        if not self._task.done():
            self._task.cancel()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await self._task


def _plain_problem(exc: BaseException, c: Connector) -> str:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, FileNotFoundError):
        return f"\u201c{Path(c.command).name}\u201d isn't on this PC. Install it first."
    if isinstance(exc, asyncio.TimeoutError):
        return "It didn't answer in time."
    text = str(exc)
    if "401" in text or "403" in text:
        return "It wants a sign-in or a key."
    return (text.splitlines() or [type(exc).__name__])[0][:160] or type(exc).__name__


def _said(result: Any) -> str:
    """A tool's answer as text."""
    parts = []
    for item in getattr(result, "content", None) or []:
        if text := getattr(item, "text", None):
            parts.append(text)
        elif resource := getattr(item, "resource", None):
            parts.append(str(getattr(resource, "text", "") or getattr(resource, "uri", "")))
        else:
            parts.append(f"({getattr(item, 'type', 'something')} that cannot be shown as text)")
    if not parts and getattr(result, "structuredContent", None):
        parts.append(json.dumps(result.structuredContent, ensure_ascii=False))
    text = "\n".join(parts).strip() or "(no answer text)"
    return text if len(text) <= LONGEST_ANSWER else text[:LONGEST_ANSWER] + f"\n… ({len(text) - LONGEST_ANSWER} more characters)"


class Connectors:
    """All of the user's connectors. Settings may be changed from any thread; the rest belongs to the engine's loop."""

    def __init__(self, path: Path | None, on_change: Callable[[], None] = lambda: None) -> None:
        self._path = path
        self.on_change = on_change
        self.all: dict[str, Connector] = {}
        self._links: dict[str, _Link] = {}
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        with contextlib.suppress(OSError, ValueError, TypeError):
            known = set(Connector.__dataclass_fields__)
            for raw in json.loads(self._path.read_text(encoding="utf-8")):
                c = Connector(**{k: v for k, v in raw.items() if k in known})
                self.all[c.name] = c

    def save(self) -> None:
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(c) for c in self.all.values()], indent=2), encoding="utf-8")
            tmp.replace(self._path)

    def add(self, connector: Connector) -> bool:
        new = connector.name not in self.all
        if new:
            self.all[connector.name] = connector
            self.save()
        return new

    @property
    def any_on(self) -> bool:
        return any(c.on for c in self.all.values())

    @property
    def busy(self) -> bool:
        return bool(self._links)

    def state(self, name: str) -> str:
        link = self._links.get(name)
        if not self.all[name].on:
            return "Off"
        if link is None or not link.ready.is_set():
            return "Starts when it is needed" if link is None else "Starting\u2026"
        return f"Ready, {len(link.tools)} things it can do" if link.running else link.problem

    # On the engine's loop --------------------------------------------------------------------------

    async def start(self, wait_s: float = 0.0) -> None:
        """Start what is switched on, stop what is not."""
        for name, link in list(self._links.items()):
            if name not in self.all or not self.all[name].on or self.all[name] != link.connector:
                await self.stop(name)
        for name, c in self.all.items():
            if c.on and (name not in self._links or (not self._links[name].running and self._links[name].ready.is_set())):
                self._links[name] = _Link(Connector(**asdict(c)))
        self.on_change()
        waiting = [asyncio.ensure_future(link.ready.wait()) for link in self._links.values() if not link.ready.is_set()]
        if wait_s and waiting:
            _done, late = await asyncio.wait(waiting, timeout=wait_s)
            for one in late:
                one.cancel()
            self.on_change()

    async def stop(self, name: str) -> None:
        if link := self._links.pop(name, None):
            await link.close()
            self.on_change()

    async def stop_all(self) -> None:
        for name in list(self._links):
            await self.stop(name)

    def _running(self) -> dict[str, _Link]:
        return {n: link for n, link in self._links.items() if link.running}

    def block(self) -> str:
        """What the model is told it can use."""
        running = self._running()
        if not running:
            return ""
        whole = sum(len(link.tools) for link in running.values()) <= LIST_ALL_TOOLS
        rows = []
        for name, link in running.items():
            if whole:
                rows += self._rows(name, link)
            else:
                rows.append(f"- {name}: {', '.join(list(link.tools)[:10])}{' and more' if len(link.tools) > 10 else ''}")
        return (
            "[CONNECTORS] These do things in programs directly, without the mouse, the keyboard or the screen, so the user can go on working. "
            "Prefer one when it covers the request; use the screen for the rest.\n" + "\n".join(rows) + "\n"
            'To use one, write a line on its own: use name.tool {"argument": "value"}\nThen end your reply; the answer comes next turn. '
            + ("" if whole else "To see how a connector's tools are used, write: tools name\n")
            + "Never make up an argument that only the user can know; ask instead."
        )  # fmt: skip

    @staticmethod
    def _rows(name: str, link: _Link) -> list[str]:
        return [f"- {name}.{t.name}({t.needs}): {t.about[:160]}" for t in link.tools.values()]

    def explain(self, name: str) -> str:
        link = self._running().get(name)
        return "\n".join(self._rows(name, link)) if link else f"There is no connector called {name}."

    def find(self, name: str, tool: str) -> Tool | None:
        link = self._running().get(name)
        return link.tools.get(tool) if link else None

    def must_ask(self, name: str, tool: Tool) -> bool:
        how = self.all[name].ask if name in self.all else "always"
        return how == "always" or (how == "changes" and not tool.only_reads)

    async def call(self, name: str, tool: str, arguments: dict) -> tuple[bool, str]:
        """(worked, its answer)."""
        try:
            result = await self._links[name].call(tool, arguments)
        except Exception as exc:
            return False, _plain_problem(exc, self.all.get(name) or Connector(name))
        return not getattr(result, "isError", False), _said(result)
