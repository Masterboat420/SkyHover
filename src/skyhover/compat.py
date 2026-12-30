"""Runtime fixes for the pinned Freefall release (v0.3.0).

SkyHover must behave the same with the published Freefall as with a patched
local checkout, so the fixes it relies on live here. Each function is
idempotent and leaves a Freefall that already has the fix unchanged.
"""

from __future__ import annotations

import dataclasses
import importlib.metadata
import importlib.util
import sys
import time

from . import languages

LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01

_DEAD_PARAKEET_REVISION = "36f28a2de19134f6ff12d6fe9da639041b92ae7f"
_PARAKEET_REVISION = "2b137ccbd5ba5421c1e1391a227af0ab94a9beb5"


ECHO_S = 0.25  # how soon after our own event another program may repeat it

_ours_at: dict[str, float] = {}


def _is_ours(what: str, tagged: bool, injected: bool, escape: bool = False) -> bool:
    """Whether an input event comes from the agent rather than from a person.

    Input from other software is a person too: that is how remote-control apps click. The
    exception is a key remapper or mouse tool that repeats the agent's own event without its
    mark, right after it. Esc always counts as a person, because it stops the agent.
    """
    if tagged:
        _ours_at[what] = time.monotonic()
        return True
    return injected and not escape and time.monotonic() - _ours_at.get(what, float("-inf")) < ECHO_S


def patch_input_hooks() -> None:
    """Tell the agent's own input from a person's, also when that person is on another device."""
    if sys.platform != "win32":
        return
    from freefall._win32 import OUR_TAG
    from freefall.act import interrupt_win

    if getattr(interrupt_win, "_skyhover_patched", False):
        return
    base_key_event = interrupt_win.key_event
    base_mouse_event = interrupt_win.mouse_event

    def key_event(wparam, info):
        parsed = base_key_event(wparam, info)
        if parsed is None:
            return None
        kind, keycode, _tagged = parsed  # some versions of Freefall count all software input as ours
        tagged = int(info.dwExtraInfo) == OUR_TAG
        return kind, keycode, _is_ours("key", tagged, bool(int(info.flags) & LLKHF_INJECTED), keycode == 0x1B)

    def mouse_event(wparam, info):
        parsed = base_mouse_event(wparam, info)
        if parsed is None:
            return None
        kind, _tagged = parsed
        tagged = int(info.dwExtraInfo) == OUR_TAG
        return kind, _is_ours("mouse", tagged, bool(int(info.flags) & LLMHF_INJECTED))

    interrupt_win.key_event = key_event
    interrupt_win.mouse_event = mouse_event
    interrupt_win._skyhover_patched = True


def _speech_runtime_available() -> bool:
    """Whether the speech packages are completely installed.

    Replaces Freefall's check, which fails in PyInstaller bundles (no INSTALLER files) and
    raises in some patched checkouts.
    """
    if getattr(sys, "frozen", False):
        return all(importlib.util.find_spec(m) is not None for m in ("onnx_asr", "onnxruntime", "numpy"))
    try:
        # Written last by pip and uv, so an interrupted install does not count.
        return all(importlib.metadata.distribution(d).read_text("INSTALLER") for d in ("onnx-asr", "onnxruntime", "numpy"))
    except importlib.metadata.PackageNotFoundError:
        return False


def local_speech():
    """Return `freefall.audio.local_speech` with a downloadable Parakeet V3 model.

    The revision pinned by Freefall v0.3.0 was removed from Hugging Face (404), so a first-time download could
    never succeed. Later versions pin other files; these stay, so that nobody has to download the model again.
    """
    from freefall.audio import local_speech as mod

    model = mod.MODELS.get("parakeet:v3")
    if model is not None and model.revision != _PARAKEET_REVISION:
        mod.MODELS["parakeet:v3"] = dataclasses.replace(
            model,
            revision=_PARAKEET_REVISION,
            **({"older": ()} if hasattr(model, "older") else {}),
            files={
                "config.json": (
                    "config.json",
                    221,
                    "eaab520009b972fb278a2ecdadb80661031aac7d14cda8b23b6a89eefe1ddd1c",
                ),
                "vocab.txt": (
                    "vocab.txt",
                    93939,
                    "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
                ),
                "decoder_joint-model.int8.onnx": (
                    "decoder_joint-model.int8.onnx",
                    23543873,
                    "d72f8bc415771d70a03ce0bc5cb4d585ea1affb38d6c8177b44552915e5863b6",
                ),
                "encoder-model.int8.onnx": (
                    "encoder-model.int8.onnx",
                    636386400,
                    "e8d4ad9e39f32d3fa75d7b688bd125fb9e4e471f84ef633254d8407982c80642",
                ),
            },
        )
    mod.MODELS.setdefault(ULTRA, _ultra(mod.LocalModel))
    mod.runtime_available = _speech_runtime_available
    if importlib.util.find_spec("onnx_asr") is not None:
        languages.patch_speech()
    return mod


# Parakeet Ultra is Parakeet v3 trained further by Moondream. In our tests both heard clean speech equally
# well, and Ultra made about 30% fewer mistakes with noise or other people talking.
V3, ULTRA = "parakeet:v3", "parakeet:ultra"
_unusable: set[str] = set()


def _ultra(model_type):
    return model_type(
        "parakeet-tdt-0.6b-v3-ultra-int8",
        "Olicorne/parakeet-tdt-0.6b-v3-ultra-onnx",
        "1024c48eabd5238be40858ec784ddd2c67ab0a5a",
        {
            "config.json": ("config.json", 97, "666903c76b9798caf2c210afd4f6cd60b08a8dbf9800ec8d7a3bc0d2148ac466"),
            "vocab.txt": ("vocab.txt", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
            "decoder_joint-model.int8.onnx": (
                "int8/decoder_joint-model.int8.onnx",
                18203490,
                "667ffde2242a560923cba6bc7f69ef03d736f8a36ca9588f2e6f9fa818cf2fc1",
            ),
            "encoder-model.int8.onnx": (
                "int8/encoder-model.int8.onnx",
                649431593,
                "714047d70be4b612dce02e0ab2f9e0d6552f78adc421f408d154070796bc2dcf",
            ),
        },
        "nemo-conformer-tdt",
        "int8",
    )


def speech_model() -> str:
    """The speech model to use now: Ultra, or v3 for as long as only that one is on this PC."""
    mod = local_speech()
    if ULTRA not in _unusable and (mod.installed(ULTRA) or not mod.installed(V3)):
        return ULTRA
    return V3


def give_up_on(spec: str) -> bool:
    """`spec` does not load here. True if there is another one to go on with."""
    _unusable.add(spec)
    return speech_model() != spec and local_speech().installed(speech_model())
