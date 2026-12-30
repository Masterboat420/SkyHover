"""A new user's first start. No real installer, sign-in or browser is ever used here."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from skyhover import accounts
from skyhover.config import SkyHoverSettings
from skyhover.providers.antigravity import find_agy
from skyhover.ui import end_message
from test_ui import _until, app, ui  # noqa: F401


class _World:
    """What is installed and signed in, and which commands were run."""

    def __init__(self, monkeypatch):
        self.agy, self.claude, self.google_in, self.claude_in = None, None, False, False
        self.ran, self.install_works, self.needs_console, self.signs_in = [], True, False, True
        monkeypatch.setattr(accounts, "find_agy", lambda: self.agy)
        monkeypatch.setattr(accounts, "find_claude", lambda: self.claude)
        monkeypatch.setattr(accounts, "_run", self.run)

    def run(self, command, timeout, *, console=False):
        self.ran.append(" ".join(command[-2:]) + (" (window)" if console else ""))
        code, out = 0, ""
        if command[0] == "powershell":
            assert command[-1] == "irm https://antigravity.google/cli/install.ps1 | iex"
            if self.install_works:
                self.agy = "agy"
            else:
                out = "Access denied\n"
        elif command[-1] == "--status":
            code = 0 if self.google_in else 1
        elif command[:2] == ["agy", "login"]:
            if self.signs_in and (console or not self.needs_console):
                self.google_in = True
        elif command[-2:] == ["auth", "status"]:
            out = '{"loggedIn": %s}' % str(self.claude_in).lower()
        return subprocess.CompletedProcess(command, code, out, "")


@pytest.fixture
def world(monkeypatch):
    return _World(monkeypatch)


def test_google_from_nothing(world):
    said = []
    accounts.connect_google(said.append)
    assert accounts.google_state() == "ready" and len(said) == 2 and "Downloading" in said[0] and "browser" in said[1]


def test_google_when_already_there(world):
    world.agy, world.google_in = "agy", True
    accounts.connect_google(lambda t: pytest.fail(t))
    assert not any("login" == r.split()[-1] or "iex" in r for r in world.ran)


def test_google_sign_in_that_needs_its_own_window(world):
    world.agy, world.needs_console = "agy", True
    accounts.connect_google(lambda t: None)
    assert "agy login (window)" in world.ran and accounts.google_state() == "ready"


def test_google_problems_are_explained(world):
    world.install_works = False
    with pytest.raises(accounts.SetupError, match="Access denied"):
        accounts.connect_google(lambda t: None)
    world.agy, world.signs_in = "agy", False
    with pytest.raises(accounts.SetupError, match="not signed in yet"):
        accounts.connect_google(lambda t: None)


def test_claude_is_only_noticed_never_signed_in(world):
    assert accounts.claude_state() == "missing"
    world.claude = "claude"
    assert accounts.claude_state() == "signed_out"
    world.claude_in = True
    assert accounts.claude_state() == "ready"
    source = Path(accounts.__file__).read_text(encoding="utf-8") + Path(sys.modules["skyhover.ui"].__file__).read_text(encoding="utf-8")
    assert '"auth", "login"' not in source, "Anthropic does not allow other programs to offer Claude account sign-in"


def test_googles_app_is_found_where_its_installer_puts_it(tmp_path):
    home, local = tmp_path / "home", tmp_path / "local"
    path = local / "agy" / "bin" / "agy.exe"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert find_agy({"LOCALAPPDATA": str(local), "PATH": ""}, home) == str(path)
    assert find_agy({"PATH": ""}, home) is None


@pytest.fixture
def new_user(ui, world, monkeypatch):  # noqa: F811
    ui.settings.setup_done = False
    opened = []
    monkeypatch.setattr("skyhover.setup_window.QDesktopServices.openUrl", lambda url: opened.append(url.toString()))
    warmed = []
    monkeypatch.setattr(ui.engine, "warm_up_provider", lambda *a: warmed.append(ui.settings.provider))
    ui.open_setup()
    ui.opened, ui.warmed = opened, warmed
    for var in accounts.KEY_MODELS:
        monkeypatch.delenv(var, raising=False)
    return ui


def test_the_whole_way_with_google(app, new_user, tmp_path):  # noqa: F811
    window = new_user.setup
    window.google_btn.click()
    assert not window.google_btn.isEnabled()
    _until(app, lambda: window.pages.currentIndex() == 1)
    assert not new_user.settings.setup_done, "not before the last step"
    window.control_btn.click()
    saved = SkyHoverSettings.load(tmp_path / "s.json")
    assert saved.setup_done and (saved.mode, saved.safety_mode) == ("drive", "safety")
    assert saved.provider.startswith("antigravity:") and saved.hard_model.startswith("antigravity:")
    assert saved.subagent_provider.startswith("antigravity:") and new_user.warmed == [saved.provider]
    assert not window.isVisible() and new_user.tour.isVisible()
    new_user.tour.close()
    assert new_user.island.state == "ask"


def test_a_failed_attempt_can_be_repeated(app, new_user, world):  # noqa: F811
    world.signs_in = False
    window = new_user.setup
    window.google_btn.click()
    _until(app, lambda: window.google_btn.text() == "Try again")
    assert "not signed in yet" in window.google.status.text() and window.pages.currentIndex() == 0
    world.signs_in = True
    window.google_btn.click()
    _until(app, lambda: window.pages.currentIndex() == 1)


def test_claude_code_set_up_by_the_user(app, new_user, world):  # noqa: F811
    window = new_user.setup
    window.claude_btn.click()
    assert new_user.opened == [accounts.CLAUDE_CODE_PAGE] and window.pages.currentIndex() == 0
    world.claude, world.claude_in = "claude", True
    window.check()
    _until(app, lambda: window.claude_btn.text() == "Use Claude Code")
    window.claude_btn.click()
    window.practice_btn.click()
    assert new_user.settings.provider == "claude-code:sonnet" and new_user.settings.mode == "dry-run"


def test_with_an_api_key(app, new_user, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    new_user.setup.key_btn.click()
    assert new_user.window.isVisible()
    new_user.window.key_edits["ANTHROPIC_API_KEY"].setText("k-test")
    new_user.window.save_keys_btn.click()
    assert new_user.setup.pages.currentIndex() == 1 and new_user.settings.provider == "anthropic:claude-sonnet-5-6"


def test_asking_before_setup_opens_it(new_user, monkeypatch):
    monkeypatch.setattr(new_user.engine, "submit_task", lambda t: pytest.fail("started without an account"))
    new_user.setup.close()
    new_user.submit("open notepad")
    assert new_user.setup.isVisible()


def test_existing_users_are_not_asked(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"mode": "drive"}', encoding="utf-8")
    assert SkyHoverSettings.load(path).setup_done
    assert not SkyHoverSettings.load(tmp_path / "none.json").setup_done


def test_speaking_before_speech_is_ready(ui):  # noqa: F811
    ui.speech_ready = False
    ui._on_stt_progress("Downloading voice model (parakeet:v3)… 40%")
    ui.toggle_voice()
    assert "40% downloaded" in ui.island.result[1] and not ui._mic_opening


def test_account_problems_in_plain_words():
    assert "Claude Code has run out" in end_message("claude-code error: Failed to authenticate: this login reached its time limit")
    assert "isn't on this PC" in end_message("Antigravity CLI (agy) not found. Install it or set SKYHOVER_AGY_BIN.")
    assert end_message("Which login page do you mean?") == "Which login page do you mean?"
    assert time.time() > 0
