"""Warmer voices, made on this PC by Kyutai's Pocket TTS in a small helper program.

Program: MIT licence. Models: CC BY 4.0, Kyutai. Voices: Anna and Vera are speakers p228 and p229
of the VCTK corpus (CC BY 4.0), Estelle is Kyutai's own recording (CC0).
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import io
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np

FOLDER = Path.home() / ".skyhover" / "voices" / "pocket-tts"
MODELS = "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/0fc18535ef60b43603130f82832a2b6dbbe6b04b/languages/"
PROGRAM = "https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.1/pocket-tts-3.3.0-x86_64-pc-windows-msvc.zip"
PROGRAM_SIZE, PROGRAM_SHA = 7914990, "98753041f2e65744b989776f87bccb93f1f574a08afe1890c5427ec94cd6309c"
EXE, EXE_SIZE = "pocket-tts.exe", 22080000
# name: (bytes, SHA-256)
FILES: dict[str, tuple[int, str]] = {
    "english/anna.safetensors": (7620408, "626a19a37e3cbf5cac1e6893748c3f0dd2081b26b1ce787ae0deb42cb1ddb7f6"),
    "english/model.safetensors": (219029196, "4c56cbd171c63e8a26ea61f5d48b8a0cd8f3c51f4652c0ab9a19bfcced8c931d"),
    "english/tokenizer.json": (245020, "f498428e1eafee50492f7be13dc9bfafcfc12e508cd0eb1b01c92ecd5d8c6687"),
    "english/vera.safetensors": (6686520, "fe136ebb9c88b65803e73ab8fc04fcc7faaa5aa790559bdab3d2382826eea44a"),
    "french/estelle.safetensors": (7571256, "d9efd55657f74ba9483caec23f9fd1d155e121b058feef86af3760d54ea8aa15"),
    "french/model.safetensors": (219029196, "56366cfed6c25bfcd3bf4c61e66e06efaf52e78a5d06e1dcade1c588495bc699"),
    "french/tokenizer.json": (246403, "6211acffe9cb95172f71f0051f18e26ea305b2b32ea00b331ee976551c70887f"),
}
VOICES = {"anna": "en", "vera": "en", "estelle": "fr"}
RATE = 24000
_MODEL = {"en": "english", "fr": "french"}


def _needed(lang: str) -> dict[str, tuple[int, str]]:
    return {name: what for name, what in FILES.items() if name.startswith(_MODEL[lang] + "/")}


def size_mb(lang: str) -> int:
    return round((sum(size for size, _sha in _needed(lang).values()) + PROGRAM_SIZE) / 1e6)


def installed(lang: str, folder: Path | None = None) -> bool:
    """Sizes only: the contents were checked when they were written."""
    folder = folder or FOLDER
    try:
        return (folder / EXE).stat().st_size == EXE_SIZE and all((folder / n).stat().st_size == size for n, (size, _s) in _needed(lang).items())
    except (OSError, KeyError):
        return False


def _fetch(url: str, path: Path, size: int, sha: str, more: Callable[[int], None]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part, digest = path.with_name(path.name + ".part"), hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as reply, part.open("wb") as out:
            while block := reply.read(1 << 20):
                out.write(block)
                digest.update(block)
                more(len(block))
        if part.stat().st_size != size or digest.hexdigest() != sha:
            raise OSError(f"{path.name} arrived damaged, try again")
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def install(lang: str, progress: Callable[[float], None] = lambda share: None, folder: Path | None = None) -> None:
    """Download the program and one language's voices, and check every file."""
    folder = folder or FOLDER
    files, done = _needed(lang), 0
    total = sum(size for size, _sha in files.values()) + PROGRAM_SIZE

    def _more(count: int) -> None:
        nonlocal done
        done += count
        progress(min(1.0, done / total))

    exe = folder / EXE
    if not exe.is_file() or exe.stat().st_size != EXE_SIZE:
        packed = folder / "program.zip"
        _fetch(PROGRAM, packed, PROGRAM_SIZE, PROGRAM_SHA, _more)
        with zipfile.ZipFile(packed) as inside:
            for name in inside.namelist():  # only the two files wanted, under names of our own
                if name.endswith("/" + EXE):
                    exe.write_bytes(inside.read(name))
                elif name.endswith("/LICENSE"):
                    (folder / "LICENSE").write_bytes(inside.read(name))
        packed.unlink(missing_ok=True)
    else:
        _more(PROGRAM_SIZE)
    for name, (size, sha) in files.items():
        path = folder / name
        if path.is_file() and path.stat().st_size == size:
            _more(size)
        else:
            _fetch(MODELS + (name if name.count("/") == 1 and name.endswith(("model.safetensors", "tokenizer.json")) else name.replace("/", "/embeddings/")), path, size, sha, _more)
    progress(1.0)


def stretch(samples: np.ndarray, speed: float, rate: int = RATE) -> np.ndarray:
    """Faster or slower at the same pitch: short overlapping pieces, each placed where it fits best."""
    if abs(speed - 1.0) < 0.02 or len(samples) < rate // 5:
        return samples
    size, look = int(rate * 0.040), int(rate * 0.012)
    half = size // 2
    window = np.hanning(size).astype(np.float32)
    source = np.concatenate([np.zeros(look, np.float32), samples.astype(np.float32), np.zeros(size + 2 * look, np.float32)])
    steps = int(len(samples) / speed / half)
    out, weight = np.zeros(steps * half + size, np.float32), np.zeros(steps * half + size, np.float32)
    follow = None
    for n in range(steps):
        at = look + int(n * half * speed)
        if follow is not None:
            near = source[at - look : at + look + half]
            if len(near) < half + 2 * look:
                break
            at += int(np.argmax(np.correlate(near, follow, "valid"))) - look
        piece = source[at : at + size]
        if len(piece) < size:
            break
        out[n * half : n * half + size] += piece * window
        weight[n * half : n * half + size] += window
        follow = source[at + half : at + size]
    return np.clip(out / np.maximum(weight, 0.1), -32768, 32767).astype(np.int16)[: int(len(samples) / speed)]


def _tie_to_us(process: subprocess.Popen) -> None:
    """Windows ends the helper with SkyHover, even if SkyHover is ended by force."""
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import win32job

        global _JOB
        if _JOB is None:
            _JOB = win32job.CreateJobObject(None, "")
            limits = win32job.QueryInformationJobObject(_JOB, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(_JOB, win32job.JobObjectExtendedLimitInformation, limits)
        win32job.AssignProcessToJobObject(_JOB, int(process._handle))  # type: ignore[attr-defined]


_JOB = None


class WarmVoice:
    """One language's helper, started when first needed. `speak` returns samples, as NaturalVoice does."""

    rate = RATE

    def __init__(self, lang: str, folder: Path | None = None) -> None:
        self._lang, self._folder = lang, folder or FOLDER
        self._process: subprocess.Popen | None = None
        self._port, self._voice = 0, ""
        self._lock = threading.Lock()
        atexit.register(self.close)

    def _start(self, voice: str) -> None:
        """The helper speaks with the voice it was started with."""
        if voice == self._voice and self._process is not None and self._process.poll() is None:
            return
        self.close()
        self._voice = voice
        template = (Path(__file__).resolve().parent / "warm" / f"{_MODEL[self._lang]}.yaml").read_text(encoding="utf-8")
        config = self._folder / f"{_MODEL[self._lang]}.yaml"
        config.write_text(template.replace("@FOLDER@", self._folder.as_posix()), encoding="utf-8")
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self._port = free.getsockname()[1]
        self._process = subprocess.Popen(
            [str(self._folder / EXE), "serve", "--host", "127.0.0.1", "--port", str(self._port), "--config", str(config),
             "--quantize",  # half the memory, and faster
             "--default-voice", str(self._folder / _MODEL[self._lang] / f"{voice}.safetensors")],
            cwd=self._folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "HF_HUB_OFFLINE": "1"}, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )  # fmt: skip
        _tie_to_us(self._process)
        until = time.monotonic() + 20
        while time.monotonic() < until:
            if self._process.poll() is not None:
                raise OSError("the voice program stopped")
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", self._port), 0.2):
                return
            time.sleep(0.05)
        self.close()
        raise OSError("the voice program did not start")

    def speak(self, text: str, voice: str, *, speed: float = 1.0, lang: str = "") -> np.ndarray:
        """16-bit mono samples at `self.rate`."""
        if not any(c.isalnum() for c in text):
            return np.zeros(0, dtype=np.int16)
        body = urllib.parse.urlencode({"text": text}).encode()
        with self._lock:
            self._start(voice)
            request = urllib.request.Request(f"http://127.0.0.1:{self._port}/tts", data=body)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
            with opener.open(request, timeout=60) as reply:
                sound = reply.read()
        with wave.open(io.BytesIO(sound)) as wav:
            samples = np.frombuffer(wav.readframes(10**9), np.int16)
        return stretch(samples, speed)

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.kill()
