"""Models that point on a scale of 0 to 1000, whatever the size of the picture."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest
from freefall.commands import NORM1000, PIXELS
from freefall.providers.base import Message
from freefall.types import Frame

import skyhover.engine as engine_mod
from skyhover.marks import Answer, Wanted
from skyhover.providers.antigravity import AntigravityProvider, _format_prompt
from skyhover.providers.claude_code import ClaudeCodeProvider
from skyhover.uia import format_elements
from test_ask_on_screen import ask  # noqa: F401
from test_job import _Model
from test_watch import watching  # noqa: F401

LIST = format_elements(process_name="a.exe", window_title="t", window_rect=(0, 0, 1, 1), raw_items=[("Button", "OK", 640, 180, False)])


@pytest.mark.parametrize("model, space", [
    ("gemini-4-hydrogen-low", NORM1000), ("gemini-helium-low", PIXELS), ("gemini-4-carbon-low", PIXELS), ("gemini-4-neon-low", PIXELS), ("gemini-pro-orchestrator", PIXELS),
])  # fmt: skip
def test_which_models_do(model, space):
    assert AntigravityProvider(model, agy_bin="x").coordinate_space == space
    assert ClaudeCodeProvider("haiku", claude_bin="x").coordinate_space == PIXELS


def test_lists_use_the_same_scale():
    assert '"OK" (640, 180)' in LIST.format_prompt_block() and "(screenshot px)" in LIST.format_prompt_block()
    on_grid = LIST.format_prompt_block(grid=(1280, 720))
    assert '"OK" (500, 250)' in on_grid and "(0-1000 grid)" in on_grid and "screenshot px" not in on_grid


def test_the_prompt_never_mixes_scales(tmp_path):
    frame = Frame(b"", 1280, 720, 0.0)
    for text in ("click the pond", LIST.format_prompt_block(grid=(1280, 720))):
        prompt = _format_prompt([Message("user", text)], tmp_path / "s.jpg", frame, include_system=True, grid=True)
        assert "0 to 1000" in prompt and "0..1279" not in prompt
    assert "FAST PATH" in prompt, "a list on the grid still saves the picture"
    assert "0..1279 x 0..719" in _format_prompt([Message("user", "x")], tmp_path / "s.jpg", frame, include_system=True)


def test_clicks_and_rings_land_in_the_right_place(ask):  # noqa: F811
    run = ask.run
    replies = ['mark 250 100 100 100 "A"\nmark 500 100 100 100 "B"\nask "Which?"\n', "click 500 500\ndone\n"]

    class _Grid(_Model):
        coordinate_space = NORM1000

    async def _choice(_question, _labels):
        return Answer(pick=0)

    run.engine.cb.on_choice = _choice
    model = _Grid(*replies)
    with patch.object(engine_mod, "resolve_provider", return_value=model):
        run.engine.start()
        run.engine.submit_task("click the pond")
        ok, commands = run.wait()
    ring = run.rings[0][0]
    assert ok and (ring.x, ring.y, ring.w, ring.h) == (100, 20, 40, 20), "the picture is 400 by 200"
    assert commands[0].startswith("click") and "0 to 1000" not in commands[0]
    assert Wanted(box=(500, 500, 100, 100)).scaled((400, 200)).box == (200, 100, 40, 20)


def test_a_remark_from_such_a_model(watching):  # noqa: F811
    b = watching
    b.watch._grid = lambda: True
    b.change(json.dumps({"tell": True, "sure": 90, "what": "The total is off", "box": [500, 500, 100, 100]}))
    place = b.told[0].place
    assert (place.x, place.y, place.w, place.h) == (100 + 1600, 50 + 900, 320, 180)
    assert asyncio.iscoroutinefunction(b.watch._ask)
