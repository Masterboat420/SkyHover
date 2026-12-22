import pytest

import skyhover.engine as engine_mod
from skyhover.apps import InstalledApps
from skyhover.voice import LocalSpeaker


@pytest.fixture(autouse=True)
def _keep_out_of_the_real_log(tmp_path, monkeypatch):
    """Tests must never write to the user's own ~/.skyhover/skyhover.log."""
    monkeypatch.setattr(engine_mod, "LOG_PATH", tmp_path / "default.log")


@pytest.fixture(autouse=True)
def _stay_silent(monkeypatch):
    """Tests never make a sound. What would be heard is kept in LocalSpeaker.heard."""
    heard = []
    monkeypatch.setattr(LocalSpeaker, "heard", heard, raising=False)
    monkeypatch.setattr("skyhover.screenreader._kinds", lambda: [])
    monkeypatch.setattr(LocalSpeaker, "_say", lambda self, text, lang, turn: heard.append(text))
    monkeypatch.setattr(LocalSpeaker, "_tone", staticmethod(lambda kind: heard.append(f"<{kind}>")))


@pytest.fixture(autouse=True)
def _no_real_apps(monkeypatch):
    """What is installed or open on this PC must not change a result."""
    monkeypatch.setattr(engine_mod, "_front_app", lambda exclude: ("", ""))
    monkeypatch.setattr(engine_mod, "open_names", lambda exclude: [])
    monkeypatch.setattr(engine_mod, "installed", InstalledApps())
    monkeypatch.setattr(InstalledApps, "_read", staticmethod(lambda: []))


@pytest.fixture(autouse=True)
def _leave_the_users_files_alone(monkeypatch):
    """No test lists or copies what is in the user's own folders."""
    import skyhover.undo as undo

    monkeypatch.setattr(undo.SafetyNet.__init__, "__kwdefaults__", {"folders": lambda: [], "documents": lambda: []})
