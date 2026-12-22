"""Opening apps by the name people say, and what happens when there is no such app."""

from __future__ import annotations

from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.apps import App, InstalledApps, words
from skyhover.ui import _OWN_SETTINGS_RE
from test_regressions import _Run

APPS = [
    App("Autodesk Fusion", "AutodeskInc.Fusion360"),
    App("Autodesk Fusion Help", "C:\\x\\help.lnk"),
    App("Visual Studio Code", "Microsoft.VisualStudioCode"),
    App("Visual Studio 2022", "VisualStudio.abc"),
    App("Settings", "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"),
    App("WSL Settings", "{6D80}\\WSL\\wslsettings.exe"),
    App("Blender 5.3", "BlenderFoundation.Blender"),
    App("Microsoft 365", "Microsoft.Office365"),
    App("OBS Studio", "obs"),
    App("Uninstall OBS Studio", "{6D80}\\obs\\uninstall.exe"),
]


@pytest.fixture
def apps(monkeypatch):
    found = InstalledApps()
    monkeypatch.setattr(InstalledApps, "_read", staticmethod(lambda: list(APPS)))
    monkeypatch.setattr(engine_mod, "installed", found)
    return found


def test_spoken_numbers():
    assert words("Fusion three sixty") == ["fusion", "360"]
    assert words("three sixty five") == ["365"]
    assert words("studio twenty twenty two") == ["studio", "2022"]
    assert words("one two") == ["12"] and words("Blender 5.3") == ["blender", "5", "3"]


@pytest.mark.parametrize(
    "said, name",
    [
        ("fusion three sixty", "Autodesk Fusion"),
        ("Fusion 360", "Autodesk Fusion"),
        ("fusion", "Autodesk Fusion"),
        ("vs code", None),
        ("visual studio code", "Visual Studio Code"),
        ("visual studio twenty twenty two", "Visual Studio 2022"),
        ("settings", "Settings"),
        ("blender", "Blender 5.3"),
        ("blendr", "Blender 5.3"),
        ("microsoft three sixty five", "Microsoft 365"),
        ("obs", "OBS Studio"),
        ("sky over settings", None),
        ("my bank", None),
        ("x", None),
    ],
)
def test_names_people_say(apps, said, name):
    found = apps.find(said)
    assert (found.name if found else None) == name


def test_a_new_app_is_found_without_restarting(apps):
    apps.load()
    APPS.append(App("Krita", "krita"))
    try:
        assert apps.find("krita").name == "Krita"
    finally:
        APPS.pop()


class _Model:
    name, vendor, coordinate_space, keep_warm = "mock:m", "mock", "pixels", False

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        yield self.replies.pop(0)


def _ask(tmp_path, monkeypatch, task, *replies, **cfg):
    opened, model, ends = [], _Model(*replies), []

    def _start(target):
        if not target.startswith("shell:") and target not in ("chrome.exe",):
            raise FileNotFoundError(target)
        opened.append(target)

    monkeypatch.setattr(engine_mod.os, "startfile", _start, raising=False)
    monkeypatch.setattr(engine_mod, "_focus_window_windows", lambda *a: None)
    with _Run(tmp_path, **cfg) as run, patch.object(engine_mod, "resolve_provider", return_value=model):
        run.engine.cb.on_activity = lambda kind, data: ends.append(data["text"]) if kind == "end" else None
        run.submit(task)
        ok, _commands = run.wait()
    return ok, opened, model, ends[-1]


def test_a_spoken_app_opens_at_once(apps, tmp_path, monkeypatch):
    ok, opened, model, _end = _ask(tmp_path, monkeypatch, "Open Fusion three sixty.")
    assert ok and opened == ["shell:AppsFolder\\AutodeskInc.Fusion360"] and model.prompts == []


def test_an_unknown_name_goes_to_the_model(apps, tmp_path, monkeypatch):
    ok, opened, model, _end = _ask(tmp_path, monkeypatch, "open vision studio coat", 'open "visual studio code"\ndone\n')
    assert ok and opened == ["shell:AppsFolder\\Microsoft.VisualStudioCode"]
    assert "can't find an app called" in model.prompts[0]


def test_the_model_can_recover_from_a_failed_open(apps, tmp_path, monkeypatch):
    ok, opened, model, _end = _ask(
        tmp_path, monkeypatch, "please get the drawing program ready", 'open "drawwer"\n', 'open "blender"\ndone\n'
    )
    assert ok and opened == ["shell:AppsFolder\\BlenderFoundation.Blender"] and "drawwer" in model.prompts[1]


@pytest.mark.parametrize(
    "replies, cfg, expected",
    [
        (['open "drawwer"\n'], {"max_turns": 1}, 'I can\'t find an app called "drawwer".'),
        (["???\n"], {"max_turns": 1}, "didn't work out how"),
        (["move 1 1\n"], {"max_turns": 1}, "ran out of steps"),
        (["press ctrl+w\n"], {"max_turns": 1}, "wasn't allowed"),
    ],
)
def test_failures_say_why(apps, tmp_path, monkeypatch, replies, cfg, expected):
    ok, _opened, _model, end = _ask(tmp_path, monkeypatch, "please get the drawing program ready", *replies, **cfg)
    assert not ok and expected in end


def test_its_own_settings():
    for text in ("Open SkyHover settings.", "sky over settings", "open sky hover's settings", "Can you open your settings?"):
        assert _OWN_SETTINGS_RE.match(text), text
    for text in ("open settings", "open chrome settings", "change your settings to dark", "open my settings"):
        assert not _OWN_SETTINGS_RE.match(text), text


def test_a_shortcut_that_cannot_work_goes_to_the_model(apps, tmp_path, monkeypatch):
    monkeypatch.setattr("freefall.capture.displays_win.cursor_position", lambda: (-9999, -9999))
    ok, _opened, model, _end = _ask(tmp_path, monkeypatch, "click there", "move 1 1\ndone\n")
    assert ok and len(model.prompts) == 1
