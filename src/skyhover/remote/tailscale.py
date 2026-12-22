"""Making the phone page reachable through the user's own Tailscale network.

Only `tailscale serve` is used, which is private to that network. `tailscale funnel`, which is
open to the internet, never is.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DOWNLOAD_PAGE = "https://tailscale.com/download"
PORTS = (443, 8443, 10443)  # the first one that nothing else of the user's is on

State = Literal["missing", "off", "signed_out", "needs_https", "ready"]


@dataclass
class Status:
    state: State
    name: str = ""  # this PC on the user's network, such as pc.tail1234.ts.net


class TailscaleError(RuntimeError):
    """What went wrong, for the user. `link` is a page that fixes it, or ""."""

    def __init__(self, text: str, link: str = "") -> None:
        super().__init__(text)
        self.link = link


def find() -> str | None:
    if found := shutil.which("tailscale"):
        return found
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if root and (exe := Path(root) / "Tailscale" / "tailscale.exe").is_file():
            return str(exe)
    return None


def _run(*args: str, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    exe = find()
    if exe is None:
        raise TailscaleError("Tailscale isn't on this PC.", DOWNLOAD_PAGE)
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        return subprocess.run(
            [exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            stdin=subprocess.DEVNULL, creationflags=flags,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise TailscaleError("Tailscale didn't answer. Open it and check that it's connected.", _link(exc.stdout, exc.stderr)) from exc
    except OSError as exc:
        raise TailscaleError("Tailscale couldn't be started.") from exc


def _link(*texts: object) -> str:
    """The page Tailscale asks the user to open, if any."""
    for text in texts:
        said = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text or "")
        if found := re.search(r"https://login\.tailscale\.com/\S+", said):
            return found[0].rstrip(".,)")
    return ""


def status() -> Status:
    if find() is None:
        return Status("missing")
    try:
        data = json.loads(_run("status", "--json").stdout or "{}")
    except (TailscaleError, ValueError):
        return Status("off")
    state = data.get("BackendState")
    if state in ("NeedsLogin", "NeedsMachineAuth"):
        return Status("signed_out")
    if state != "Running":
        return Status("off")
    name = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
    return Status("ready" if data.get("CertDomains") and name else "needs_https", name)


def _in_use() -> dict[int, str]:
    """Which ports the user's Tailscale already serves, and where each leads."""
    try:
        web = (json.loads(_run("serve", "status", "--json").stdout or "{}") or {}).get("Web") or {}
    except ValueError:
        return {}
    used = {}
    for host, what in web.items():
        port = str(host).rpartition(":")[2]
        if port.isdigit():
            used[int(port)] = str(((what.get("Handlers") or {}).get("/") or {}).get("Proxy") or "?")
    return used


def serve(local_port: int) -> tuple[str, int]:
    """Make the page reachable on the user's network. (address, port), leaving their other pages alone."""
    now = status()
    if now.state == "missing":
        raise TailscaleError("Tailscale isn't on this PC yet.", DOWNLOAD_PAGE)
    if now.state in ("off", "signed_out"):
        raise TailscaleError("Tailscale isn't connected. Open it from the taskbar, sign in, then try again.")
    ours, used = f"http://127.0.0.1:{local_port}", _in_use()
    port = next((p for p, to in used.items() if to == ours and p in PORTS), None)
    if port is None:
        port = next((p for p in PORTS if p not in used), None)
        if port is None:
            raise TailscaleError("Tailscale is already sharing other pages on all the ports SkyHover can use.")
        done = _run("serve", "--bg", f"--https={port}", ours, timeout=25)
        if done.returncode != 0 or _link(done.stdout, done.stderr):
            link = _link(done.stdout, done.stderr)
            if link:
                raise TailscaleError("Tailscale needs your OK once to use secure addresses. Open the page, allow it, then try again.", link)
            last = next((line for line in reversed((done.stderr or done.stdout).splitlines()) if line.strip()), "")
            raise TailscaleError(f"Tailscale couldn't share the page. {last.strip()[:160]}".strip())
        now = status()
    return f"https://{now.name}" + (f":{port}" if port != 443 else ""), port


def stop(local_port: int) -> None:
    """Take our page off the user's network. Pages of other programs stay."""
    try:
        for port, to in _in_use().items():
            if to == f"http://127.0.0.1:{local_port}":
                _run("serve", f"--https={port}", "off")
    except TailscaleError:
        pass
