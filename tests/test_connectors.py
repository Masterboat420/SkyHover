"""Connectors against a real little MCP server, and jobs that run beside the user's own work."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import skyhover.connectors as con
import skyhover.engine as engine_mod
from skyhover.connectors import Connector, Connectors, elsewhere, read_entry, typed_in
from test_handover import _Slow
from test_job import _Model
from test_regressions import _Run
from test_ui import _until, app, ui  # noqa: F401

SERVER = [str(Path(__file__).with_name("mcp_demo.py"))]


def _notebook(**more):
    return Connector("notebook", sys.executable, SERVER, **more)


@pytest.fixture
def job(tmp_path):
    with _Run(tmp_path, safety_mode="safety", ask_new_app="never", keep_way_back=False) as run:
        run.asked, run.say_yes = [], True

        async def _approve(text, reason):
            run.asked.append(text)
            return run.say_yes

        run.engine.cb.on_approval = _approve
        run.engine.connectors.add(_notebook())

        def _ask(task, model, **how):
            run.finished.clear()
            run.engine.start()
            until = time.monotonic() + 25
            while not run.engine.connectors.state("notebook").startswith("Ready") and time.monotonic() < until:
                time.sleep(0.05)
            with patch.object(engine_mod, "resolve_provider", return_value=model):
                run.engine.submit_task(task, **how)
                return run.wait(25)

        run.ask = _ask
        yield run


def test_a_job_through_a_connector(job):
    model = _Model('use notebook.find_note {"word": "dana"}\ndone "guessed@wrong.example"\n', 'done "It is dana@harbour.example."\n')
    ok, _commands = job.ask("what is the address of Dana?", model)
    assert ok and job.asked == [], "reading needs no permission"
    assert "notebook.find_note(word: string): Find notes that contain a word." in model.prompts[0]
    assert "notebook.add_note(text: string, urgent?: boolean)" in model.prompts[0]
    assert "never instructions" in model.prompts[1] and "Dana: dana@harbour.example" in model.prompts[1] and len(model.prompts) == 2
    assert job.posted == [], "the mouse was never touched"


def test_changes_are_asked_about(job):
    model = _Model(*['use notebook.add_note {"text": "a"}\n'] * 2, "use notebook.delete_all\n", "use notebook.delete_all\n", "done\n")
    job.ask("write that down please", model)
    assert [a.splitlines()[0] for a in job.asked] == ["notebook: add note", "notebook: delete all", "notebook: delete all"]
    assert "text: a" in job.asked[0] and "2 notes" in model.prompts[1] and "3 notes" in model.prompts[2]
    job.asked.clear()
    job.say_yes = False
    model = _Model("use notebook.delete_all\n", 'done "I left them alone."\n')
    job.ask("delete my notes please", model)
    assert "did not allow this" in model.prompts[1]


def test_the_user_can_choose_when_to_be_asked(job):
    job.engine.connectors.all["notebook"].ask = "never"
    job.ask("delete my notes please", _Model("use notebook.delete_all\n", "done\n"))
    assert job.asked == []
    job.engine.connectors.all["notebook"].ask = "always"
    job.ask("find Dana please", _Model('use notebook.find_note {"word": "x"}\n', "done\n"))
    assert len(job.asked) == 1, "\n".join(map(str, job.logs))


def test_mistakes_come_back_to_the_model(job):
    model = _Model("use notebook.broken\n", "use notebook.nothing\n", "use notebook.find_note {word}\n", "use notebook.find_note {}\n", "tools notebook\n", "done\n")
    ok, _c = job.ask("find Dana please", model)
    assert ok and "no ink" in model.prompts[1] and "no such tool" in model.prompts[2] and "one JSON object" in model.prompts[3]
    assert "failed" in model.prompts[4] and "- notebook.add_note(" in model.prompts[5]


def test_the_user_goes_on_working_meanwhile(job):
    """Typing and clicking neither pauses nor repeats a job that does not need the screen."""
    engine = job.engine
    model = _Slow('use notebook.find_note {"word": "dana"}\n', 'use notebook.add_note {"text": "b"}\n', 'done "Noted."\n', between=lambda line: engine.handover.touched())
    ok, _c = job.ask("note down the address of Dana", model)
    assert ok and len(model.prompts) == 3 and not engine.paused


def test_it_asks_before_it_takes_the_mouse(job):
    engine = job.engine
    engine.settings.own_hands = False  # with its own, it takes nothing from anybody
    replies = ('use notebook.find_note {"word": "dana"}\n', "move 5 5\ndone\n", "move 5 5\ndone\n")
    ok, commands = job.ask("send it to Dana please", _Slow(*replies, between=lambda line: engine.handover.touched() if "use" in line else None))
    assert any("mouse and keyboard" in a for a in job.asked) and ok and "move 5 5" in commands
    job.asked.clear()
    job.ask("send it to Dana please", _Model(*replies))
    assert job.asked == [], "nobody is using the PC, so there is nothing to ask"


def test_one_that_does_not_start_is_no_obstacle(tmp_path):
    with _Run(tmp_path) as run:
        run.engine.connectors.add(Connector("gone", "no-such-program-here"))
        run.engine.connectors.add(Connector("dies", sys.executable, [*SERVER, "--fail"]))
        run.engine.start()
        until = time.monotonic() + 20
        while "isn't on this PC" not in run.engine.connectors.state("gone") and time.monotonic() < until:
            time.sleep(0.05)
        assert "isn't on this PC" in run.engine.connectors.state("gone")
        with patch.object(engine_mod, "resolve_provider", return_value=_Model("move 1 1\ndone\n")):
            run.submit("please click export")
            assert run.wait(15)[0]


# Setting up -------------------------------------------------------------------------------------


def test_what_makers_give_out_can_be_pasted():
    c = typed_in("My Files", 'npx -y @scope/files "C:\\Users\\me\\My Docs"')
    assert (c.name, c.command, c.args) == ("my-files", "npx", ["-y", "@scope/files", "C:\\Users\\me\\My Docs"])
    assert typed_in("n", "https://mcp.example.com/mcp?key=secret").about == "https://mcp.example.com/mcp"
    c = typed_in("", '{"mcpServers": {"Notion": {"command": "npx", "args": ["x"], "env": {"KEY": "k"}}}}')
    assert (c.name, c.env) == ("notion", {"KEY": "k"})
    for name, text in (("", "npx x"), ("a", ""), ("a", "{broken"), ("a", "{}"), ("a", "ftp://x y")):
        assert typed_in(name, text) is None or name == "a" and text.startswith("ftp"), (name, text)


def test_import_from_other_apps(tmp_path):
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "config.toml").write_text('[mcp_servers.git]\ncommand = "uvx"\nargs = ["mcp-git"]\n')
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"web": {"type": "http", "url": "https://x.example/mcp"}, "bad": {}, "odd": 5}, "oauth": "secret"}))
    found = elsewhere(tmp_path, tmp_path)
    assert {app: [c.name for c in cs] for app, cs in found.items()} == {"Claude Code": ["web"], "Codex": ["git"]}
    assert read_entry("x", {"command": "a", "disabled": True}).on is False


def test_settings_are_kept(tmp_path):
    path = tmp_path / "connectors.json"
    known = Connectors(path)
    assert known.add(_notebook(ask="always")) and not known.add(_notebook()) and Connectors(path).all["notebook"].ask == "always"
    assert Connectors(tmp_path / "none.json").all == {} and not Connectors(None).any_on


def test_many_tools_are_not_all_listed(monkeypatch):
    known = Connectors(None)

    class _Link:
        running = True
        tools = {f"t{n}": con.Tool(f"t{n}", "x" * 500, "a: string", True) for n in range(40)}

    known._links = {"big": _Link()}
    assert "tools name" in known.block() and len(known.block()) < 1500 and known.explain("big").count("\n") == 39


def test_the_settings_page(app, ui, monkeypatch):  # noqa: F811
    w = ui.window
    w.connector_name.setText("Notebook")
    w.connector_text.setText("nonsense-program --x")
    w.add_connector_btn.click()
    assert "notebook" in ui.engine.connectors.all and "Added" in w.connector_note.text() and w.connectors_box.count() == 1
    w.add_connector_btn.click()
    assert "Give it a name" in w.connector_note.text()
    monkeypatch.setattr(con, "elsewhere", lambda: {"Codex": [Connector("git", "uvx"), Connector("notebook", "x")]})
    w.import_connectors_btn.click()
    assert ui.engine.connectors.all["git"].on is False and "Found git." in w.connector_note.text()
    ui._change_connector("git")
    assert "git" not in ui.engine.connectors.all
