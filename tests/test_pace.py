"""Estimates come from finished steps, and never pretend to know more."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.pace import Pace, clock_text, left_text
from test_regressions import _Run


@pytest.fixture
def pace():
    now = [0.0]
    p = Pace(lambda: now[0])
    p.later = lambda s: now.__setitem__(0, now[0] + s)
    return p


def test_no_estimate_without_a_basis(pace):
    assert pace.left() is None and pace.share() is None
    pace.plan(0, 5)
    pace.later(30)
    assert pace.left() is None and pace.share() == 0 and pace.text() == "0:30  ·  time left after this step"


def test_estimate_follows_real_steps(pace):
    pace.later(40)  # planning does not count as a step
    pace.plan(0, 5)
    pace.later(60)
    pace.plan(1, 5)
    assert pace.step_seconds() == 60 and pace.left() == 240
    pace.later(30)
    assert pace.left() == 210
    pace.later(90)  # twice as long as usual: still expect some more
    assert pace.left() == pytest.approx(0.35 * 120 + 180)
    pace.plan(2, 5)
    assert pace.step_seconds() == 90 and pace.left() == 270
    pace.plan(5, 5)
    assert pace.left() is None and pace.share() == 1


def test_earlier_jobs_give_a_first_guess(pace):
    pace.start(usual=20)
    pace.plan(0, 3)
    assert pace.left() == 60 and pace.learned() == 20
    pace.later(100)
    pace.plan(1, 3)
    assert 20 < pace.step_seconds() < 100


def test_carrying_on_does_not_count_old_steps(pace):
    pace.plan(3, 6)
    assert pace.left() is None
    pace.later(30)
    pace.plan(4, 6)
    assert pace.step_seconds() == 30 and pace.left() == 60


def test_steps_added_later_make_it_longer(pace):
    pace.plan(0, 2)
    pace.later(10)
    pace.plan(1, 2)
    before = pace.left()
    pace.plan(1, 8)
    assert pace.left() == before + 60


def test_wording():
    assert [clock_text(s) for s in (5, 75, 3725)] == ["0:05", "1:15", "1:02:05"]
    assert left_text(20) == "under a minute left" and left_text(70) == "about 1 min left"
    assert left_text(17 * 60) == "about 15 min left" and left_text(90 * 60) == "about 1.5 hours left"
    assert left_text(60 * 60) == "about 1 hour left"


@pytest.mark.parametrize("alive, expected", [(True, "Planning"), (False, "No sign from Opus")])
def test_thinking_is_told_apart_from_stalling(tmp_path, monkeypatch, alive, expected):
    monkeypatch.setattr(engine_mod, "THINKING_SHOWN_AFTER_S", 0.05)
    monkeypatch.setattr(engine_mod, "QUIET_AFTER_S", 1)

    class _Model:
        name, vendor, coordinate_space, keep_warm, last_sign = "m", "mock", "pixels", False, 0.0

        async def stream(self, messages, **kwargs):
            for _ in range(24):
                await asyncio.sleep(0.1)
                if alive:
                    self.last_sign = time.monotonic()
            yield "done\n"

    seen = []
    with _Run(tmp_path, hard_model="claude-code:opus") as run, patch.object(engine_mod, "resolve_provider", return_value=_Model()):
        run.engine.cb.on_activity = lambda kind, data: seen.append(data) if kind == "thinking" else None
        run.submit("build a mechanism in fusion so every layer can turn")
        run.wait()
    assert seen[-1]["text"].startswith(expected) and seen[-1]["stalled"] is not alive
