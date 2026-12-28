"""Fusion scripts: what may run, the add-in itself against a stand-in Fusion, and the engine's use of it."""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import sys
import threading
import time
import types
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover import fusion
from skyhover.engine import _normalize_chunk, is_hard
from test_job import _Model
from test_regressions import _Run

GOOD = "import adsk.core, math\nfor i in range(3):\n    print(i, mm(10), math.pi > 3)"


@pytest.mark.parametrize(
    "code",
    [
        "import os", "import adsk, subprocess", "from pathlib import Path", "open('x')", "eval('1')", "__import__('os')",
        "().__class__.__bases__", "math.sys.exit()", "getattr(app, 'x')", "app.executeTextCommand('x')", "ui.messageBox('hi')",
        "print(", "", "class A: pass", "from adsk import _core", "import random\nrandom._os.system('x')", "x = 1\n" * 9000,
        "from collections import sys", "ui.createFileDialog()", "type(1)", "print(__builtins__)", "app.scripts",
    ],
)  # fmt: skip
def test_unsafe_scripts_are_refused(code):
    assert fusion.problem(code)


def test_ordinary_scripts_pass_and_saving_needs_a_yes():
    assert fusion.problem(GOOD) == "" and fusion.risks(GOOD) == []
    assert fusion.problem("root.name = 'x'\nbody.deleteMe()") == "" and fusion.risks("body.deleteMe()") == []
    assert fusion.risks("app.activeDocument.close(False)\ndesign.exportManager.execute(o)") == ["close", "execute", "exportManager"]


@pytest.fixture
def inside_fusion(tmp_path, monkeypatch):
    """The real add-in, loaded as Fusion loads it, with a stand-in for Fusion's own modules."""
    main_queue = []

    class _Box:
        minPoint = types.SimpleNamespace(x=-1.0, y=-1.0, z=-1.0)
        maxPoint = types.SimpleNamespace(x=1.0, y=1.0, z=3.0)

    root = types.SimpleNamespace(bRepBodies=types.SimpleNamespace(count=2), boundingBox=_Box, name="Root")
    design = types.SimpleNamespace(rootComponent=root, allComponents=types.SimpleNamespace(count=1))

    class _App:
        activeProduct, userInterface = design, types.SimpleNamespace()
        activeViewport = types.SimpleNamespace(refresh=lambda: None)
        handlers: list = []

        def registerCustomEvent(self, name):
            return types.SimpleNamespace(add=self.handlers.append)

        def unregisterCustomEvent(self, name):
            return True

        def fireCustomEvent(self, name, info):
            main_queue.append(info)

        def log(self, text):
            raise AssertionError(text)

    app = _App()
    app.handlers = []
    core = types.ModuleType("adsk.core")
    core.Application = types.SimpleNamespace(get=lambda: app)
    core.CustomEventHandler = object
    core.Point3D = types.SimpleNamespace(create=lambda x, y, z: (x, y, z))
    fus = types.ModuleType("adsk.fusion")
    fus.Design = types.SimpleNamespace(cast=lambda product: product)
    adsk = types.ModuleType("adsk")
    adsk.core, adsk.fusion, adsk.__path__ = core, fus, []
    for name, module in (("adsk", adsk), ("adsk.core", core), ("adsk.fusion", fus)):
        monkeypatch.setitem(sys.modules, name, module)
    # Install exactly what a user gets, then import it from there
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    api = tmp_path / "roaming" / "Autodesk" / "Autodesk Fusion 360" / "API"
    api.mkdir(parents=True)
    fusion.install()
    monkeypatch.syspath_prepend(str(api / "AddIns"))
    for name in [n for n in sys.modules if n.split(".")[0] == "SkyHover"]:
        monkeypatch.delitem(sys.modules, name)
    addin = importlib.import_module("SkyHover.SkyHover")
    folder = tmp_path / "bridge"
    monkeypatch.setattr(addin, "FOLDER", folder)
    monkeypatch.setattr(fusion, "FOLDER", folder)
    running = threading.Event()

    def _main_thread():
        while not running.wait(0.01):
            while main_queue:
                for handler in app.handlers:
                    handler.notify(types.SimpleNamespace(additionalInfo=main_queue.pop(0)))

    addin.run(None)
    threading.Thread(target=_main_thread, daemon=True).start()
    deadline = time.monotonic() + 5
    while not fusion.connected() and time.monotonic() < deadline:
        time.sleep(0.02)
    yield types.SimpleNamespace(addin=addin, app=app, folder=folder, api=api)
    addin.stop(None)
    running.set()
    sys.modules.pop("SkyHover", None)
    sys.modules.pop("SkyHover.SkyHover", None)
    sys.modules.pop("SkyHover.checker", None)


def test_a_script_runs_and_reports(inside_fusion):
    assert fusion.connected()
    result = asyncio.run(fusion.run(GOOD + "\nroot.name = 'Cube'"))
    assert result.ok and result.output.splitlines()[0] == "0 1.0 True"
    assert "2 bodies in the root" in result.summary and "20.00 x 20.00 x 40.00 mm" in result.summary
    assert inside_fusion.app.activeProduct.rootComponent.name == "Cube"
    assert "It ran." in result.for_model()


def test_what_the_model_is_promised_is_there(inside_fusion):
    """The model is told these are ready to use, also inside its own functions."""
    promised = re.search(r"Ready to use: (.+?) to convert", fusion.INSTRUCTIONS, re.S)[1]
    names = [re.match(r"\w+", part)[0] for part in re.sub(r"\([^)]*\)", "", promised.replace(" and ", ", ")).split(", ")]
    assert "math" in names and len(names) >= 8
    code = "def look():\n    return [" + ", ".join(names) + "]\nprint(len(look()), round(math.pi, 2))"
    result = asyncio.run(fusion.run(code))
    assert result.ok, result.error
    assert result.output.split() == [str(len(names)), "3.14"]
    assert all(asyncio.run(fusion.run(f"print({name})")).ok for name in ("random", "itertools", "functools", "collections"))


def test_errors_name_the_line(inside_fusion):
    result = asyncio.run(fusion.run("a = 1\nprint(a)\nroot.nothing.here()"))
    assert not result.ok and "line 3: root.nothing.here()" in result.error and result.output == "1"


def test_the_add_in_checks_scripts_itself(inside_fusion):
    """Even a request that did not come through SkyHover's own check."""
    assert "not allowed" in inside_fusion.addin.run_script("import os")["error"]
    assert "not allowed" in inside_fusion.addin.run_script("[c for c in ().__class__.__base__.__subclasses__()]")["error"]


def test_old_requests_are_not_run(inside_fusion):
    (inside_fusion.folder / "in" / "old.json").write_text(
        json.dumps({"id": "old", "at": time.time() - 999, "code": "root.name = 'late'"}), encoding="utf-8"
    )
    time.sleep(0.4)
    assert inside_fusion.app.activeProduct.rootComponent.name != "late"


def test_a_stopped_task_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(fusion, "FOLDER", tmp_path)
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "alive.json").write_text("{}")

    async def _go():
        task = asyncio.create_task(fusion.run("print(1)"))
        await asyncio.sleep(0.1)
        assert list((tmp_path / "in").iterdir())
        task.cancel()
        await asyncio.wait({task})

    asyncio.run(_go())
    assert list((tmp_path / "in").iterdir()) == []


def test_disconnecting_removes_only_our_files(inside_fusion):
    mine = inside_fusion.api / "AddIns" / "SkyHover"
    other = mine / "notes.txt"
    other.write_text("keep")
    fusion.uninstall()
    assert not fusion.installed() and other.exists()
    other.unlink()
    fusion.install()
    fusion.uninstall()
    assert not mine.exists() and (inside_fusion.api / "AddIns").exists()


# The engine


@pytest.fixture
def ask(tmp_path, monkeypatch):
    ran = []

    async def _run(code, timeout=0):
        ran.append(code)
        return fusion.Result("fail" not in code, output="3 bodies", error="ValueError: no" if "fail" in code else "")

    monkeypatch.setattr(fusion, "connected", lambda: True)
    monkeypatch.setattr(fusion, "run", _run)
    with _Run(tmp_path, safety_mode="yolo") as run:

        def _ask(task, *replies, answer=None, **settings):
            for name, value in settings.items():
                setattr(run.engine.settings, name, value)
            asked = []

            async def _approve(text, reason):
                asked.append((text, reason))
                return answer

            run.engine.cb.on_approval = _approve
            run.finished.clear()
            model = _Model(*replies)
            used = []
            ran.clear()
            with patch.object(engine_mod, "resolve_provider", side_effect=lambda spec, s: used.append(spec) or model):
                run.submit(task)
                ok, commands = run.wait()
            return types.SimpleNamespace(ok=ok, commands=commands, model=model, ran=list(ran), asked=asked, used=used, run=run)

        yield _ask


SCRIPT = 'script fusion\nfor i in range(3):\n    move(1, 2)\n    print("click 1 2")\nend script\n'


def test_a_script_is_run_exactly_as_written(ask):
    r = ask("add a core in fusion", SCRIPT + "click 5 5\n", "done\n")
    assert r.ok and r.ran == ['for i in range(3):\n    move(1, 2)\n    print("click 1 2")']
    assert r.commands == ["done"] and r.run.posted == [], "nothing after a script runs before its result is known"
    assert "[FUSION SCRIPTS]" in r.model.prompts[0] and "[SCRIPT RESULT] It ran.\nPrinted:\n3 bodies" in r.model.prompts[1]
    assert "move(1, 2)" not in r.run.log_file.read_text(encoding="utf-8")


def test_a_failing_script_is_explained_to_the_model(ask):
    r = ask("add a core in fusion", "script fusion\nfail()\nend script\n", "script fusion\nimport os\nend script\n", "done\n")
    assert "It failed: ValueError: no" in r.model.prompts[1]
    assert "importing os is not allowed" in r.model.prompts[2] and r.ran == ["fail()"]


def test_a_script_without_its_last_line_still_runs(ask):
    assert ask("add a core in fusion", "script fusion\nprint(1)", "done\n").ran == ["print(1)"]


@pytest.mark.parametrize("safety, code, asks", [("yolo", "print(1)", 0), ("safety", "print(1)", 1), ("yolo", "app.x.save('a')", 1)])
def test_who_confirms_scripts(ask, safety, code, asks):
    r = ask("add a core in fusion", f"script fusion\n{code}\nend script\n", "done\n", answer=False, safety_mode=safety)
    assert len(r.asked) == asks and len(r.ran) == 1 - asks
    if asks:
        assert code in r.asked[0][0] and "did not allow" in r.model.prompts[1]


def test_scripts_only_for_fusion(ask, monkeypatch):
    assert "[FUSION SCRIPTS]" not in ask("click export", "done\n").model.prompts[0]
    monkeypatch.setattr(fusion, "connected", lambda: False)
    r = ask("add a core in fusion", SCRIPT, "done\n")
    assert r.ran == [] and "[FUSION SCRIPTS]" not in r.model.prompts[0]


def test_script_lines_are_not_tidied():
    inside = [False]
    out = []
    for line in _normalize_chunk([""], "click(1, 2)\nSCRIPT\nclick(1, 2)\n", verbatim=lambda: inside[0]):
        out.append(line)
        inside[0] = line.startswith("SCRIPT")
    assert out == ["click 1 2\n", "SCRIPT\n", "click(1, 2)\n"]


# The stronger model


def test_hard_jobs_start_with_the_stronger_model(ask):
    r = ask("now build a mechanism in fusion so every layer can turn", "done\n", provider="claude-code:sonnet")
    assert r.used == ["claude-code:opus"] and "write only: stronger" not in r.model.prompts[0]
    r = ask("click export", "done\n")
    assert r.used == ["claude-code:sonnet"] and "write only: stronger" in r.model.prompts[0]


def test_the_model_can_hand_over(ask):
    r = ask("sort this out please", 'task add "Core"\nmove 1 1\n', "stronger\n", "move 2 2\ntask done 1\ndone\n", provider="claude-code:sonnet")
    assert r.ok and r.used == ["claude-code:sonnet", "claude-code:opus"]
    assert "taking over this job" in r.model.prompts[2] and "1. Core" in r.model.prompts[2] and "move 1 1" in r.model.prompts[2]
    r = ask("yep keep going", "done\n")
    assert r.used == ["claude-code:opus"], "the job stays with the model that is doing it"


def test_a_stuck_model_is_replaced(ask):
    r = ask("press it please", *["move 1 1\n"] * 4, "move 2 2\ndone\n", provider="claude-code:sonnet")
    assert r.ok and r.used == ["claude-code:sonnet", "claude-code:opus"]
    r = ask("press the other one", *["move 1 1\n"] * 3, "move 2 2\ndone\n")
    assert set(r.used) == {"claude-code:sonnet"}, "it reacted to the warning"


def test_the_stronger_model_can_be_turned_off(ask):
    r = ask("now build a mechanism in fusion so every layer can turn", "stronger\n", "done\n", hard_model="", provider="claude-code:sonnet")
    assert set(r.used) == {"claude-code:sonnet"}


def test_what_counts_as_hard():
    for text in ("Okay, now we need to design a mechanism so all of them can move", "make a parametric box with a hinge joint please"):
        assert is_hard(text), text
    for text in ("open fusion three sixty", "zoom out in fusion so I can see it", "click export", "what is a gear"):
        assert not is_hard(text), text


def test_an_aside_leaves_the_job_with_its_model(ask):
    ask("now build a mechanism in fusion so every layer can turn", 'task add "Core"\nmove 1 1\ndone "Which size?"\n', 'done "Which size?"\n',
        provider="claude-code:sonnet")  # fmt: skip
    assert ask("stop the video", "done\n").used == ["claude-code:sonnet"]
    assert ask("I would like this shape to work like a puzzle", "done\n").used == ["claude-code:opus"]


def test_hard_words_or_a_design_program():
    text = "I'd like it if this shape would move like the real thing"
    assert not is_hard(text) and is_hard(text, "Fusion360.exe") and not is_hard("zoom out", "Fusion360.exe")


def test_dropping_the_timeline_needs_a_yes():
    assert fusion.risks("design.designType = 0") == ["designType"] and fusion.risks("print(design.designType)") == []


def test_without_scripts_the_model_is_told_so(ask, monkeypatch):
    monkeypatch.setattr(fusion, "connected", lambda: False)
    prompt = ask("add a core in fusion", "done\n").model.prompts[0]
    assert "Never paste or type code" in prompt and "[FUSION SCRIPTS]" not in prompt


def test_a_long_think_is_shown(ask, monkeypatch):
    monkeypatch.setattr(engine_mod, "THINKING_SHOWN_AFTER_S", 0.05)

    class _Slow(_Model):
        async def stream(self, messages, **kwargs):
            await asyncio.sleep(0.2)
            yield "script fusion\na = 1\nb = 2\n"
            await asyncio.sleep(1.2)
            yield "end script\n" if len(self.prompts) == 0 and not self.prompts.append(1) else "done\n"

    seen = []
    r = ask("click export", "done\n")
    r.run.engine.cb.on_activity = lambda kind, data: seen.append(data["text"]) if kind == "thinking" else None
    r.run.finished.clear()
    model = _Slow()

    async def _second(messages, **kwargs):
        yield "done\n"

    with patch.object(engine_mod, "resolve_provider", return_value=model):
        r.run.submit("add a core in fusion")
        time.sleep(1.8)
        model.stream = _second
        r.run.wait(8)
    assert seen[0].startswith("Planning, 0 s") and any(t.startswith("Writing a Fusion script, 2 lines") for t in seen)
    count = len(seen)
    time.sleep(1.2)
    assert len(seen) == count, "it stops with the reply"
