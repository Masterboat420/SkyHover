import pytest

import skyhover.engine as engine_mod
from skyhover.apps import InstalledApps


@pytest.fixture(autouse=True)
def _keep_out_of_the_real_log(tmp_path, monkeypatch):
    """Tests must never write to the user's own ~/.skyhover/skyhover.log."""
    monkeypatch.setattr(engine_mod, "LOG_PATH", tmp_path / "default.log")


@pytest.fixture(autouse=True)
def _no_real_apps(monkeypatch):
    """What is installed on this PC must not change a result."""
    monkeypatch.setattr(engine_mod, "installed", InstalledApps())
    monkeypatch.setattr(InstalledApps, "_read", staticmethod(lambda: []))
