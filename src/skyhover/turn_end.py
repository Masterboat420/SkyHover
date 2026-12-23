"""Has the user finished, or are they only thinking? From how it sounds, not from the words.

Uses Smart Turn v3 by Daily (BSD licence), a model of 9 MB that runs on the processor in a few
hundredths of a second. It hears the last 8 seconds. See voice.py for how it is weighed with the words.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from .config import resource_path

RATE = 16_000
LONGEST = 8 * RATE
MODEL = resource_path("assets", "smart-turn", "smart-turn-v3.2-cpu.onnx")


def _filters(count: int = 80, size: int = 400) -> np.ndarray:
    """The mel scale of Whisper, on which the model was trained (Slaney's form)."""

    def to_mel(hz: np.ndarray) -> np.ndarray:
        return np.where(hz < 1000, hz * 3 / 200, 15 + np.log(np.maximum(hz, 1e-9) / 1000) * 27 / np.log(6.4))

    def to_hz(mel: np.ndarray) -> np.ndarray:
        return np.where(mel < 15, mel * 200 / 3, 1000 * np.exp(np.log(6.4) / 27 * (mel - 15)))

    edges = to_hz(np.linspace(to_mel(np.array(0.0)), to_mel(np.array(RATE / 2)), count + 2))
    ramps = edges[:, None] - np.linspace(0, RATE / 2, size // 2 + 1)[None]
    steps = np.diff(edges)
    bank = np.maximum(0, np.minimum(-ramps[:-2] / steps[:-1, None], ramps[2:] / steps[1:, None]))
    return (bank * (2 / (edges[2:] - edges[:-2]))[:, None]).astype(np.float32)


_BANK = _filters()
_WINDOW = np.hanning(401)[:-1].astype(np.float32)


def features(wave: np.ndarray) -> np.ndarray:
    """What the model looks at: the last 8 seconds as 80 bands by 800 steps."""
    x = wave[-LONGEST:].astype(np.float32)
    x = np.pad(x, (LONGEST - len(x), 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    x = np.pad(x, 200, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, 400)[::160][:800] * _WINDOW
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    mel = np.log10(np.maximum(_BANK @ power.T, 1e-10))
    return ((np.maximum(mel, mel.max() - 8.0) + 4.0) / 4.0).astype(np.float32)[None]


class TurnEnd:
    """Safe to share between threads. Without its model file it knows nothing, and the words decide alone."""

    def __init__(self, path: Path = MODEL) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._session = None
        self._broken = False

    def sure(self, pcm: bytes, rate: int = RATE) -> float | None:
        """How sure it is that the speaker has finished, from 0 to 1. None if it cannot tell."""
        with self._lock:
            if self._broken:
                return None
            try:
                if self._session is None:
                    import onnxruntime as ort

                    options = ort.SessionOptions()
                    options.intra_op_num_threads = 2
                    options.log_severity_level = 3
                    self._session = ort.InferenceSession(str(self._path), options, providers=["CPUExecutionProvider"])
                wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
                if rate != RATE and len(wave):
                    at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
                    wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
                if len(wave) < RATE // 5:
                    return None
                return float(self._session.run(None, {"input_features": features(wave)})[0].reshape(-1)[0])
            except Exception:
                self._broken = True
                return None


shared = TurnEnd()
