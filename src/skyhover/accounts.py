"""Which AI accounts are ready on this PC, and getting Google's ready for a new user.

Signing in always happens in the provider's own program and on its own web page. SkyHover
never sees a password or a sign-in token.

Google allows its unmodified Antigravity app to be run by other programs, so SkyHover can
install it and start its sign-in. Anthropic does not allow other programs to offer Claude
account sign-in, so for Claude there is only: use Claude Code if the user has set it up, or
an API key.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Callable, Literal

from .providers.antigravity import find_agy
from .providers.claude_code import find_claude

State = Literal["missing", "signed_out", "ready"]

GOOGLE_INSTALL = "irm https://antigravity.google/cli/install.ps1 | iex"
CLAUDE_CODE_PAGE = "https://code.claude.com/docs/en/quickstart"

# main, demanding jobs, helpers
MODELS = {
    "google": ("antigravity:gemini-4-hydrogen-low", "antigravity:gemini-4-neon-low", "antigravity:gemini-helium-low"),
    "claude": ("claude-code:sonnet", "claude-code:opus", "claude-code:sonnet"),
}
KEY_MODELS = {
    "ANTHROPIC_API_KEY": "anthropic:claude-sonnet-5-6",
    "GEMINI_API_KEY": "gemini:gemini-2.5-flash",
    "OPENAI_API_KEY": "openai:gpt-4.1",
}


class SetupError(RuntimeError):
    """What went wrong, for the user."""


def _run(command: list[str], timeout: float, *, console: bool = False) -> subprocess.CompletedProcess:
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_CONSOLE if console else subprocess.CREATE_NO_WINDOW
    else:
        flags = 0
    if console:
        return subprocess.run(command, timeout=timeout, creationflags=flags)
    return subprocess.run(
        command, timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )  # fmt: skip


def google_state() -> State:
    agy = find_agy()
    if agy is None:
        return "missing"
    try:
        return "ready" if _run([agy, "login", "--status"], 25).returncode == 0 else "signed_out"
    except (OSError, subprocess.SubprocessError):
        return "signed_out"


def claude_state() -> State:
    claude = find_claude()
    if claude is None:
        return "missing"
    try:
        return "ready" if json.loads(_run([claude, "auth", "status"], 25).stdout).get("loggedIn") is True else "signed_out"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return "signed_out"


def connect_google(say: Callable[[str], None]) -> None:
    """Install Google's app if needed, then sign in on Google's page. Blocks until done."""
    state = google_state()
    if state == "missing":
        say("Downloading Antigravity from Google…")
        try:
            done = _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", GOOGLE_INSTALL], 900)
        except (OSError, subprocess.SubprocessError) as exc:
            raise SetupError("The download from Google didn't finish. Check your internet connection and try again.") from exc
        if find_agy() is None:
            last = next((line for line in reversed((done.stderr or done.stdout).splitlines()) if line.strip()), "")
            raise SetupError(f"Google's installer didn't finish. {last.strip()[:160]}".strip())
        state = google_state()
    if state != "ready":
        agy = find_agy()
        assert agy is not None
        say("Sign in on the Google page that opens in your browser…")
        try:
            _run([agy, "login"], 420)
            if google_state() != "ready":  # it may need a window of its own, to paste a code into
                say("Finish signing in, in the window that just opened…")
                _run([agy, "login"], 420, console=True)
        except subprocess.TimeoutExpired as exc:
            raise SetupError("Signing in took too long. Try again when you're ready.") from exc
        except OSError as exc:
            raise SetupError("Google's app couldn't start. Try again.") from exc
        if google_state() != "ready":
            raise SetupError("You're not signed in yet. Try again. Google needs you to be 18 or over, in a supported country.")


def key_choice() -> str | None:
    """The model to use for the first API key that is set."""
    return next((model for name, model in KEY_MODELS.items() if os.environ.get(name, "").strip()), None)
