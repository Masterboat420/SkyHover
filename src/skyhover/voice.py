"""On-device voice input (WASAPI-first, native sample rate + Parakeet) and local SAPI TTS."""

from __future__ import annotations

import collections
import os
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterator

import numpy as np

from . import hearing, sound
from .cut_in import begins, cuts_in
from .screenreader import ScreenReader
from .turn_end import shared as shared_turn_end

SAMPLE_RATE = 16_000


@dataclass(frozen=True)
class AudioDeviceInfo:
    index: int
    name: str
    hostapi: str
    sample_rate: int
    channels: int
    is_default: bool = False

    @property
    def label(self) -> str:
        tag = f" [{self.hostapi}]" if self.hostapi else ""
        return f"{self.name}{tag}"


def list_input_devices() -> list[AudioDeviceInfo]:
    """Enumerate Windows input devices, prioritizing WASAPI over DirectSound/MME."""
    try:
        sd = sound.library()
        apis = list(sd.query_hostapis())
        devices = list(sd.query_devices())
    except Exception:
        return []

    def _api_rank(api_name: str) -> int:
        n = api_name.lower()
        if "wasapi" in n:
            return 0
        if "directsound" in n:
            return 1
        if "mme" in n:
            return 2
        return 3

    candidates: list[AudioDeviceInfo] = []
    for idx, d in enumerate(devices):
        if int(d.get("max_input_channels") or 0) <= 0:
            continue
        api_idx = int(d.get("hostapi") or 0)
        api_info = apis[api_idx] if 0 <= api_idx < len(apis) else {}
        api_name = str(api_info.get("name") or "")
        name = str(d.get("name") or "").strip()
        # Skip generic virtual mappers and WDM-KS raw endpoints
        if "wdm-ks" in api_name.lower():
            continue
        if name.lower() in ("microsoft sound mapper - input", "primary sound capture driver"):
            continue
        is_def = idx == int(api_info.get("default_input_device", -1))
        short_api = "WASAPI" if "wasapi" in api_name.lower() else "DS" if "directsound" in api_name.lower() else "MME"
        candidates.append(
            AudioDeviceInfo(
                index=idx,
                name=name,
                hostapi=short_api,
                sample_rate=int(round(float(d.get("default_samplerate") or SAMPLE_RATE))),
                channels=int(d.get("max_input_channels") or 1),
                is_default=is_def,
            )
        )

    candidates.sort(key=lambda c: (_api_rank(c.hostapi), not c.is_default, c.name.lower()))
    # Deduplicate truncated MME names when a WASAPI device matches their prefix
    wasapi_names = [c.name.lower() for c in candidates if c.hostapi == "WASAPI"]
    filtered: list[AudioDeviceInfo] = []
    for c in candidates:
        if c.hostapi == "MME" and any(wn.startswith(c.name.lower()[:20]) for wn in wasapi_names):
            continue
        if c.hostapi == "DS" and c.name.lower() in wasapi_names:
            continue
        filtered.append(c)
    return filtered


def resolve_input_device(preferred_name: str = "") -> AudioDeviceInfo | None:
    """Resolve the requested mic name (or best WASAPI default)."""
    devices = list_input_devices()
    if not devices:
        return None
    if preferred_name.strip():
        target = preferred_name.strip().lower()
        for d in devices:
            if d.name.lower() == target or d.label.lower() == target:
                return d
        for d in devices:
            if target in d.name.lower():
                return d
    for d in devices:
        if d.hostapi == "WASAPI" and d.is_default:
            return d
    return devices[0]


def diagnose_recording(device_name: str, frames_received: int, peak_level: int) -> str | None:
    """Return an actionable diagnostic message if capture received no usable audio."""
    name = device_name or "selected microphone"
    if frames_received <= 0:
        is_bt = any(k in name.lower() for k in ("pixel buds", "headset", "hands-free", "airpods", "buds", "bluetooth"))
        if is_bt:
            return (
                f"Mic '{name}' returned 0 audio frames (Windows Bluetooth Hands-Free/HFP did not wake up). "
                "Try reconnecting the earbuds, disabling Multipoint/LE Audio temporarily, closing other apps "
                "holding the mic, or switching to another mic in the Mic menu."
            )
        return (
            f"Mic '{name}' returned 0 audio frames. Check that the mic is connected, unmuted, "
            "and allowed in Windows Privacy → Microphone."
        )
    if peak_level < 50:
        return (
            f"Mic '{name}' recorded silence (peak {peak_level}/32767). "
            "Check mute/input volume or try selecting a different mic."
        )
    return None


def _to_int16_bytes(chunks: list[np.ndarray], is_float: bool) -> tuple[bytes, int]:
    if not chunks:
        return b"", 0
    arr = np.concatenate(chunks, axis=0)
    if arr.ndim > 1:
        arr = arr[:, 0]
    if is_float:
        arr = np.clip(arr.astype(np.float32) * 32767.0, -32768.0, 32767.0).astype(np.int16)
    else:
        arr = arr.astype(np.int16)
    peak = int(np.max(np.abs(arr))) if arr.size else 0
    return arr.tobytes(), peak


class VoiceRecorder:
    """WASAPI-first recorder using each device's native sample rate + local Parakeet."""

    def __init__(self) -> None:
        self._stream = None
        self._use: object = None
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._recording = False
        self._is_float = False
        self.sample_rate = SAMPLE_RATE
        self.active_device_name = ""
        self.frames_received = 0
        self.peak_level = 0
        self._last_level_ts = 0.0

    @property
    def is_recording(self) -> bool:
        return self._recording

    def preload_async(
        self,
        on_ready: Callable[[bool, str], None] | None = None,
        on_progress: Callable[[str], None] | None = None,
        *,
        may_upgrade: bool = True,
    ) -> None:
        def _worker() -> None:
            try:
                import importlib.util
                import sys

                from .compat import ULTRA, V3, give_up_on, speech_model
                from .compat import local_speech as _load_local_speech

                local_speech = _load_local_speech()

                if not local_speech.python_supported():
                    if on_ready:
                        on_ready(False, local_speech.UNSUPPORTED)
                    return
                if getattr(sys, "frozen", False):
                    has_rt = all(importlib.util.find_spec(m) is not None for m in ("onnx_asr", "onnxruntime", "numpy"))
                else:
                    has_rt = local_speech.runtime_available()
                if not has_rt:
                    if on_ready:
                        on_ready(False, local_speech.NO_RUNTIME)
                    return
                def _get(spec: str) -> None:
                    last_pct = -5

                    def _prog(frac: float) -> None:
                        nonlocal last_pct
                        pct = int(round(max(0.0, min(1.0, frac)) * 100))
                        if pct >= last_pct + 5 or pct == 100:
                            last_pct = pct
                            if on_progress:
                                on_progress(f"Downloading the speech model… {pct}%")

                    if on_progress:
                        on_progress("Downloading the speech model…")
                    local_speech.install(spec, progress=_prog)

                spec = speech_model()
                if not local_speech.installed(spec):
                    _get(spec)
                if on_progress:
                    on_progress("Loading the speech model…")
                try:
                    local_speech._run(spec, None)
                except Exception:
                    if not give_up_on(spec):
                        raise
                    spec = speech_model()
                    local_speech._run(spec, None)
                if on_ready:
                    on_ready(True, f"{spec} ready")
                if spec == V3 and may_upgrade:  # listening works already; the better one comes in the background
                    try:
                        _get(ULTRA)
                        local_speech._run(ULTRA, None)
                    except Exception:
                        give_up_on(ULTRA)
                        local_speech._run(V3, None)
                    if on_ready:
                        on_ready(True, f"{speech_model()} ready")
            except Exception as exc:
                if on_ready:
                    on_ready(False, str(exc))

        threading.Thread(target=_worker, name="skyhover-stt-preload", daemon=True).start()

    def start(
        self,
        device_name: str = "",
        on_level: Callable[[float], None] | None = None,
    ) -> str:
        """Open input stream at native rate (int16 with float32 fallback). Returns device label."""
        with self._lock:
            if self._recording:
                return self.active_device_name
        return sound.opened(lambda sd, use: self._open(sd, use, device_name, on_level))

    def _open(self, sd, use: object, device_name: str, on_level: Callable[[float], None] | None) -> str:
        with self._lock:
            self._chunks = []
            self.frames_received = 0
            self.peak_level = 0
            self._last_level_ts = 0.0

        info = resolve_input_device(device_name)
        dev_idx = info.index if info is not None else None
        sr = info.sample_rate if info is not None else SAMPLE_RATE
        label = info.label if info is not None else "Default Microphone"

        def _make_cb(is_float: bool):
            def _cb(indata, frames, time_info, status):
                if not self._recording:
                    return
                self._chunks.append(indata.copy())
                self.frames_received += int(frames)
                if on_level is not None:
                    now = time.monotonic()
                    if now - self._last_level_ts >= 0.065:
                        self._last_level_ts = now
                        x = indata.astype(np.float32)
                        if not is_float:
                            x = x / 32768.0
                        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
                        level = min(1.0, rms * 6.0)
                        try:
                            on_level(level)
                        except Exception:
                            pass

            return _cb

        last_err: Exception | None = None
        for dtype, is_float in (("int16", False), ("float32", True)):
            stream = None
            try:
                stream = sd.InputStream(
                    device=dev_idx,
                    samplerate=sr,
                    channels=1,
                    dtype=dtype,
                    callback=_make_cb(is_float),
                )
                with self._lock:
                    self._stream, self._use = stream, use
                    self._is_float = is_float
                    self.sample_rate = sr
                    self.active_device_name = info.name if info is not None else label
                    self._recording = True
                stream.start()
                return label
            except Exception as exc:
                last_err = exc
                with self._lock:
                    self._recording = False
                    mine, self._stream = self._stream is stream, None
                if stream is not None and mine:
                    try:
                        stream.close()
                    except Exception:
                        pass
        raise RuntimeError(f"Could not open mic '{label}' at {sr} Hz: {last_err}")

    def stop_and_get_pcm(self) -> tuple[bytes, int, int, int, str]:
        """Stop recording and return (pcm16_bytes, sample_rate, frames_received, peak_level, device_name)."""
        with self._lock:
            if not self._recording:
                return b"", self.sample_rate, 0, 0, self.active_device_name
            self._recording = False
            stream, use = self._stream, self._use
            self._stream = None
            chunks = self._chunks
            self._chunks = []
            is_float = self._is_float
            sr = self.sample_rate
            frames = self.frames_received
            name = self.active_device_name
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
            sound.done(use)
        pcm, peak = _to_int16_bytes(chunks, is_float)
        self.peak_level = peak
        return pcm, sr, frames, peak, name

    def transcribe(self, pcm: bytes, sample_rate: int | None = None) -> str:
        sr = sample_rate or self.sample_rate or SAMPLE_RATE
        if not pcm or len(pcm) < sr // 5:
            return ""
        return understand(pcm, sr)


def understand(pcm: bytes, rate: int = SAMPLE_RATE) -> str:
    """Speech as text, on this PC. Words it was not sure of are noted for the model, see hearing.py."""
    from .compat import local_speech, speech_model

    mod, spec = local_speech(), speech_model()
    try:
        with mod._lock:
            model = mod._model
            found = _read_closely(model, pcm, rate) if model is not None and model.spec == spec else None
    except Exception:
        found = None  # the plain way still works
    if found is None:
        return mod._run(spec, pcm, rate).strip()
    hearing.unsure_of(*found)
    return found[0]


UNSURE = 0.6  # from a test with 132 generated sentences in noise: about half of the words below this were wrong


def understand_timed(pcm: bytes, rate: int = SAMPLE_RATE) -> list[tuple[str, float]]:
    """Each word with the second it begins at. Empty if this speech model cannot tell."""
    from .compat import local_speech, speech_model

    mod, spec = local_speech(), speech_model()
    with mod._lock:
        if mod._model is None or mod._model.spec != spec or (heard := _heard_closely(mod._model, pcm, rate)) is None:
            return []
    words: list[tuple[str, float]] = []
    for token, at in zip(heard.tokens or [], heard.timestamps or []):
        if token[:1] in (" ", "\u2581") or not words:
            words.append((token.lstrip(" \u2581"), float(at)))
        else:
            words[-1] = (words[-1][0] + token, words[-1][1])
    return words


def _read_closely(model, pcm: bytes, rate: int) -> tuple[str, list[str]] | None:
    """(text, the words it was least sure of), in the same time and with the same words as the plain way."""
    heard = _heard_closely(model, pcm, rate)
    return None if heard is None else (str(heard.text).strip(), shaky_words(heard.tokens or [], heard.logprobs or []))


def _heard_closely(model, pcm: bytes, rate: int):
    if model.options:  # another kind of speech model
        return None
    wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
    if rate != SAMPLE_RATE and len(wave):
        at = np.arange(int(len(wave) * SAMPLE_RATE / rate)) * rate / SAMPLE_RATE
        wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
    if len(wave) < SAMPLE_RATE // 10:
        return None
    return model.asr.with_timestamps().recognize(wave, sample_rate=SAMPLE_RATE)


def shaky_words(tokens: list[str], logprobs: list[float]) -> list[str]:
    words: list[list] = []
    for token, logprob in zip(tokens, logprobs):
        if token[:1] in (" ", "\u2581") or not words:
            words.append([token.lstrip(" \u2581"), logprob])
        else:
            words[-1][0] += token
            words[-1][1] = min(words[-1][1], logprob)
    return [w for word, least in words if least < np.log(UNSURE) and (w := word.strip(" .,;:!?\"")) and any(c.isalnum() for c in w)]


def test_microphone(device_name: str = "", duration_s: float = 1.5) -> tuple[bool, str]:
    """Quick non-UI diagnostic recording to verify a microphone actually delivers frames."""
    rec = VoiceRecorder()
    try:
        label = rec.start(device_name=device_name)
    except Exception as exc:
        return False, str(exc)
    time.sleep(max(0.5, duration_s))
    _pcm, sr, frames, peak, name = rec.stop_and_get_pcm()
    if diag := diagnose_recording(name or label, frames, peak):
        return False, diag
    return True, f"OK — '{name}' captured {frames} frames at {sr} Hz (peak {peak}/32767)."


_UNFINISHED = frozenset(
    "a an and are as at because but by could for from how if into is my of or please so than the then to um uh was "
    "when where which while who with would your "
    "et ou puis le la les un une des du de dans sur avec pour que qui à au aux mon ma mes ce cette si parce mais "
    # These too are seldom the last word of a request
    "except into near until about between every each some any another next euh hmm our their its via "
    "sauf près jusqu'au jusqu'à entre chaque quelques vers sans chez leur leurs notre votre son sa ses d'un d'une".split()
)
PAUSE_MS = 150  # a pause this long is enough to read what was said so far
LIVE_EVERY_S = 0.35


def sounds_finished(text: str) -> bool:
    """Whether a sentence could end here. Decides how long to wait for more."""
    clean = text.strip()
    words = re.findall(r"[\w']+", clean.lower())
    return bool(words) and words[-1] not in _UNFINISHED and not clean.endswith((",", "-", "…", "..."))


SURE, UNLIKELY = 0.8, 0.2  # Smart Turn's answer, from 0 to 1


def how_long(usual_ms: int, finished: bool, sure: float | None) -> int:
    """How much silence ends a request (ms), from the words and from how they were said.

    The two notice different things, so only when they agree is the wait short, or long. The numbers come
    from a test with 240 spoken sentences, finished and unfinished, in English and French.
    """
    if sure is None:
        return max(400, usual_ms - 100) if finished else usual_ms + 600
    if finished:
        return max(350, usual_ms - 350) if sure >= SURE else usual_ms + 500
    return usual_ms + 500 if sure >= SURE else usual_ms + 1500


class _VADState:
    """Pure adaptive energy-based Voice Activity Detector for continuous open-mic capture."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        *,
        silence_ms: int = 1100,
        min_speech_ms: int = 350,
        pre_roll_ms: int = 350,
        trigger_ms: int = 90,
        max_utterance_s: float = 28.0,
        long_s: float = 18.0,
    ) -> None:
        self.sample_rate = max(1, int(sample_rate))
        self.silence_samples = int(self.sample_rate * silence_ms / 1000.0)
        self.min_speech_samples = int(self.sample_rate * min_speech_ms / 1000.0)
        self.pre_roll_samples = int(self.sample_rate * pre_roll_ms / 1000.0)
        self.trigger_samples = int(self.sample_rate * trigger_ms / 1000.0)
        self.max_samples = int(self.sample_rate * max_utterance_s)  # the speech model is made for at most this much at once
        self.long_samples = int(self.sample_rate * long_s)  # from here on, any breath will do to read a part of it
        self.breath_samples = int(self.sample_rate * PAUSE_MS / 1000.0)
        self.cut = False  # the last utterance handed over was only a part: they had not finished

        self.noise_floor = 0.004
        self._calib_samples = 0
        self._calib_target = int(self.sample_rate * 0.35)
        self._pre_roll: collections.deque[np.ndarray] = collections.deque()
        self._pre_roll_len = 0
        self._pending: list[np.ndarray] = []
        self._pending_len = 0
        self._utterance: list[np.ndarray] = []
        self._utterance_len = 0
        self._speech_len = 0
        self._silence_len = 0
        self.is_speaking = False
        self.utterance_id = 0
        self._usual_silence = self.silence_samples

    def wait_for(self, silence_ms: float) -> None:
        """How long a pause ends the current utterance. Back to normal for the next one."""
        self.silence_samples = int(self.sample_rate * silence_ms / 1000.0)

    def progress(self) -> tuple[int, int, float]:
        """(utterance id, samples of speech so far, current pause in ms)."""
        return self.utterance_id, self._speech_len, self._silence_len * 1000.0 / self.sample_rate

    def so_far(self) -> bytes:
        parts = list(self._utterance)
        return np.concatenate(parts, axis=0).astype(np.int16).tobytes() if parts else b""

    def forget(self) -> None:
        self.is_speaking = False
        self._reset_utterance()

    def begin_with(self, sound: np.ndarray) -> None:
        """Somebody is speaking already, and this is what they said so far."""
        self._reset_utterance()
        self.is_speaking = True
        self.utterance_id += 1
        self._calib_samples = self._calib_target
        self._utterance, self._utterance_len, self._speech_len = [sound], sound.size, sound.size

    def _reset_utterance(self) -> None:
        self.silence_samples = self._usual_silence
        self.is_speaking = False
        self._pending.clear()
        self._pending_len = 0
        self._utterance.clear()
        self._utterance_len = 0
        self._speech_len = 0
        self._silence_len = 0

    def _push_pre_roll(self, chunk: np.ndarray) -> None:
        self._pre_roll.append(chunk)
        self._pre_roll_len += chunk.size
        while self._pre_roll and self._pre_roll_len > self.pre_roll_samples:
            old = self._pre_roll.popleft()
            self._pre_roll_len -= old.size

    @property
    def threshold(self) -> float:
        return max(0.015, self.noise_floor * 2.8)

    def feed(self, chunk_int16: np.ndarray) -> tuple[bytes | None, float, bool]:
        """Process one mono int16 chunk. Returns (completed_pcm_or_None, level_0_to_1, is_speaking)."""
        if chunk_int16.size == 0:
            return None, 0.0, self.is_speaking
        arr = chunk_int16.reshape(-1)
        x = arr.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(x * x)))
        level = min(1.0, rms * 6.0)

        if not self.is_speaking:
            if self._calib_samples < self._calib_target:
                self.noise_floor = (
                    (self.noise_floor * self._calib_samples + rms * arr.size)
                    / (self._calib_samples + arr.size)
                    if self._calib_samples > 0
                    else rms
                )
                self._calib_samples += arr.size
                self._push_pre_roll(arr)
                return None, level, False

            if rms >= self.threshold:
                self._pending.append(arr)
                self._pending_len += arr.size
                if self._pending_len >= self.trigger_samples:
                    self.is_speaking = True
                    self.utterance_id += 1
                    self._utterance = list(self._pre_roll) + list(self._pending)
                    self._utterance_len = self._pre_roll_len + self._pending_len
                    self._speech_len = self._pending_len
                    self._silence_len = 0
                    self._pre_roll.clear()
                    self._pre_roll_len = 0
                    self._pending.clear()
                    self._pending_len = 0
            else:
                self.noise_floor = 0.95 * self.noise_floor + 0.05 * rms
                if self._pending:
                    for p in self._pending:
                        self._push_pre_roll(p)
                    self._pending.clear()
                    self._pending_len = 0
                self._push_pre_roll(arr)
            return None, level, self.is_speaking

        # Currently inside an utterance
        self._utterance.append(arr)
        self._utterance_len += arr.size
        if rms >= self.threshold * 0.8:
            self._speech_len += arr.size
            self._silence_len = 0
        else:
            self._silence_len += arr.size

        over = self._silence_len >= self.silence_samples
        part = self._utterance_len >= self.max_samples or (self._utterance_len >= self.long_samples and self._silence_len >= self.breath_samples)
        if over or part:
            self.cut = not over
            emitted: bytes | None = None
            if self._speech_len >= self.min_speech_samples:
                pcm = np.concatenate(self._utterance, axis=0).astype(np.int16).tobytes()
                emitted = pcm
            self._reset_utterance()
            return emitted, level, False

        return None, level, True


class _LiveReader:
    """Reads an utterance while it is being spoken. `step` runs on the transcription thread."""

    NOISE_MS = 110  # a click or breath shorter than this is not the user going on

    def __init__(
        self,
        vad: _VADState,
        rate: int,
        transcribe: Callable[[bytes], str],
        *,
        usual_ms: int,
        on_begin=None,
        on_partial=None,
        on_pause=None,
        on_resume=None,
        turn: Callable[[bytes], float | None] | None = None,
        along: bool = True,  # read while they speak too, not only at a pause
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.vad, self.rate, self.transcribe, self.usual_ms = vad, rate, transcribe, usual_ms
        self.turn, self.along = turn, along
        self.on_begin, self.on_partial, self.on_pause, self.on_resume = on_begin, on_partial, on_pause, on_resume
        self.enabled = on_partial is not None and on_pause is not None
        self.clock = clock
        self._utterance = 0
        self._next = 0.0
        self._paused: tuple[int, int, str] | None = None  # utterance, speech samples, text

    def _went_on(self, utterance: int, spoken: int) -> bool:
        assert self._paused is not None
        return utterance != self._paused[0] or spoken - self._paused[1] > self.rate * self.NOISE_MS / 1000

    def step(self) -> None:
        vad = self.vad
        if not vad.is_speaking:
            return
        utterance, spoken, pause = vad.progress()
        if utterance != self._utterance:
            self._utterance, self._paused = utterance, None
            self._next = self.clock() + LIVE_EVERY_S
            if self.on_begin:
                self.on_begin()
        if self._paused is not None:
            if not self._went_on(utterance, spoken):
                return
            self._paused = None
            vad.wait_for(self.usual_ms)
            if self.on_resume:
                self.on_resume()
        if pause >= PAUSE_MS:
            sound = vad.so_far()
            text = self.transcribe(sound)
            sure = self.turn(sound) if self.turn is not None and text else None
            after = vad.progress()
            if not text or after[0] != utterance or after[1] - spoken > self.rate * self.NOISE_MS / 1000:
                return  # they went on while it was read
            self._paused = (utterance, spoken, text)
            finished = sounds_finished(text)
            vad.wait_for(how_long(self.usual_ms, finished, sure))
            (self.on_pause if finished and (sure is None or sure >= UNLIKELY) else self.on_partial)(text)
        elif self.along and self.clock() >= self._next:
            began = self.clock()
            text = self.transcribe(vad.so_far())
            self._next = self.clock() + max(LIVE_EVERY_S, self.clock() - began)  # a long one takes longer to read
            if text and vad.progress()[0] == utterance:
                self.on_partial(text)

    def final(self, utterance: int, spoken: int) -> str | None:
        """The text already read at the last pause, if nothing was said after it."""
        if self._paused is None or self._went_on(utterance, spoken):
            return None
        return self._paused[2]


JOIN_S = 3.0  # going on this soon after a request is probably still about it
KEPT_S = 1.5  # after a part of something long, this much quiet means that was the end
MOST_PARTS = 6
ECHO_KEPT_S, ECHO_HEARD_S, LOOK_EVERY_S = 6.0, 4.0, 0.8  # listening for somebody else under SkyHover's voice


class Ears:
    """Turns a stream of sound into finished requests. Where the sound comes from, a microphone here or a
    phone, is up to the caller: it calls `feed` with 16-bit samples of one channel.

    Something long is read in parts and handed over as one. `on_goes_on` gets the words instead of
    `on_transcript` when they began within a moment of the last ones; `after` is when those ended, if
    another microphone heard them.

    While SkyHover speaks (`muted`), nothing counts as said, unless `saying` has its words: then somebody
    can cut in. `on_cut_in` is called at once, to silence it, and `on_over` gets the finished sentence.
    `cut_if` can want more, such as the name. See cut_in.py.

    With the live callbacks, `on_partial` gets the words so far while the user speaks, `on_pause` the likely
    whole sentence at a short pause, and `on_resume` means they went on after that. `on_transcript` is always
    the final word. All of them are called on this object's own thread.
    """

    def __init__(
        self,
        rate: int = SAMPLE_RATE,
        *,
        silence_ms: int = 700,
        transcribe: Callable[[bytes, int], str] = understand,
        turn: Callable[[bytes, int], float | None] | None = shared_turn_end.sure,
        on_transcript: Callable[[str], None] | None = None,
        on_transcribing: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_begin: Callable[[], None] | None = None,
        on_partial: Callable[[str], None] | None = None,
        on_pause: Callable[[str], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        on_goes_on: Callable[[str], None] | None = None,
        on_cut_in: Callable[[], None] | None = None,
        on_over: Callable[[str], None] | None = None,
        cut_if: Callable[[str], bool] = lambda _text: True,
        timed: Callable[[bytes, int], list[tuple[str, float]]] = understand_timed,
        after: float = float("-inf"),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.rate, self.muted = rate, False
        self.saying = ""  # what SkyHover says right now
        self._on_cut_in, self._on_over, self._cut_if, self._timed = on_cut_in, on_over, cut_if, timed
        self._echo: collections.deque[np.ndarray] = collections.deque()  # the last seconds under its voice
        self._echo_len = self._echo_all = 0  # samples kept, and all since it began to speak
        self._loud_at = float("-inf")
        self._next_look = 0.0
        self._cut_at: int | None = None  # where in it somebody else began
        self._over = False  # the current utterance began under its voice
        self._clock, self._ended, self._soon = clock, after, False
        self._on_goes_on = on_goes_on
        self._parts: list[str] = []  # of something long, read so far
        self._part_at, self._part_soon = 0.0, False
        self.vad = _VADState(sample_rate=rate, silence_ms=silence_ms)
        self._transcribe = transcribe
        self._on_transcript, self._on_transcribing, self._on_error = on_transcript, on_transcribing, on_error
        self._queue: queue.Queue[tuple[bytes, int, int, bool, bool, bool] | None] = queue.Queue()
        along = on_partial is not None
        self._joins = along  # not while waiting for the name: a television never stops talking
        on_partial, on_pause = self._whole(on_partial), self._whole(on_pause)
        if turn is not None:  # reading along is needed to weigh a pause, even if nobody wants the words yet
            on_partial, on_pause = on_partial or (lambda _t: None), on_pause or (lambda _t: None)
        self._live = _LiveReader(
            self.vad, rate, lambda pcm: transcribe(pcm, rate), usual_ms=silence_ms, on_begin=on_begin, on_partial=on_partial,
            on_pause=on_pause, on_resume=on_resume, along=along, turn=(lambda pcm: turn(pcm, rate)) if turn is not None else None,
        )  # fmt: skip
        threading.Thread(target=self._work, name="skyhover-ears", daemon=True).start()

    def _whole(self, tell: Callable[[str], None] | None) -> Callable[[str], None] | None:
        """The words so far, with the parts that were read before."""
        return None if tell is None else lambda text: tell(" ".join([*self._parts, text]) if text else text)

    def feed(self, chunk: np.ndarray) -> tuple[float, bool]:
        """(level from 0 to 1, whether someone is speaking)"""
        if self.muted:
            self._ended = float("-inf")  # SkyHover said something in between
            if self.saying and self._on_cut_in is not None:
                self._keep_echo(chunk)
            if self.vad.is_speaking or self.vad.progress()[1]:
                self.vad.forget()  # words from before SkyHover spoke are not an answer to it
            return 0.0, False
        if self._echo_all:
            if self._cut_at is not None:
                sound = np.concatenate(list(self._echo))
                self.vad.begin_with(sound[max(0, self._cut_at - (self._echo_all - self._echo_len)) :])
                self._over = True
            self._echo.clear()
            self._echo_len, self._echo_all, self._cut_at = 0, 0, None
        before = self.vad.progress()
        was = self.vad.is_speaking
        utterance, level, speaking = self.vad.feed(chunk)
        if speaking and not was:
            self._soon = self._clock() - self._ended < JOIN_S
        if utterance is not None:
            self._ended = self._clock() - before[2] / 1000
            self._queue.put((utterance, before[0], before[1], self.vad.cut, self._soon, self._over))
        if was and not speaking:
            self._over = False
        return level, speaking

    def _keep_echo(self, chunk: np.ndarray) -> None:
        sound = chunk.reshape(-1)
        self._echo.append(sound.copy())
        self._echo_len += sound.size
        self._echo_all += sound.size
        while self._echo and self._echo_len - self._echo[0].size > ECHO_KEPT_S * self.rate and self._cut_at is None:
            self._echo_len -= self._echo.popleft().size
        if sound.size and float(np.sqrt(np.mean((sound.astype(np.float32) / 32768) ** 2))) > self.vad.threshold:
            self._loud_at = self._clock()

    def _look_for_others(self) -> None:
        """Is somebody else speaking over SkyHover? On this object's own thread."""
        now, saying = self._clock(), self.saying
        if not (self.muted and saying and self._on_cut_in) or self._cut_at is not None or now < self._next_look or now - self._loud_at > 1.0:
            return
        kept, upto = list(self._echo), self._echo_all
        sound = np.concatenate(kept)[-int(ECHO_HEARD_S * self.rate) :] if kept else np.zeros(0, np.int16)
        if sound.size < 1.6 * self.rate:
            return  # too little of its own voice to know it by
        words = self._timed(sound.astype(np.int16).tobytes(), self.rate)
        self._next_look = self._clock() + max(LOOK_EVERY_S - (self._clock() - now), self._clock() - now)
        piece = cuts_in(" ".join(w for w, _at in words), saying)
        if not piece or not self._cut_if(piece) or not self.muted:
            return
        first = begins(piece, [w for w, _at in words])
        self._cut_at = max(0, upto - sound.size + int((words[first][1] - 0.2) * self.rate))
        self._on_cut_in()

    def stop(self) -> None:
        self._queue.put(None)

    def _work(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.03 if self._live.enabled else 0.2)
            except queue.Empty:
                if self._parts and not self.vad.is_speaking and self._clock() - self._part_at > KEPT_S:
                    self._hand_over("", self._part_soon)
                try:
                    self._look_for_others()
                    self._live.step()
                except Exception:
                    pass  # the final transcript will report a real problem
                continue
            if item is None:
                break
            pcm, utterance, spoken, cut, soon, over = item
            try:
                text = self._live.final(utterance, spoken)
                if text is None:
                    if self._on_transcribing is not None:
                        self._on_transcribing()
                    text = self._transcribe(pcm, self.rate)
                if self._parts:
                    soon = self._part_soon
                if cut and self._joins and len(self._parts) < MOST_PARTS:
                    self._parts += [text] if text else []
                    self._part_at, self._part_soon = self._clock(), soon
                    continue
                self._hand_over(text, soon, over)
            except Exception as exc:
                if self._on_error is not None:
                    self._on_error(f"STT error: {exc}")

    def _hand_over(self, text: str, soon: bool, over: bool = False) -> None:
        text = " ".join(filter(None, [*self._parts, text]))
        self._parts = []
        tell = self._on_goes_on if soon and self._on_goes_on is not None else self._on_transcript
        if over and self._on_over is not None:
            tell = self._on_over
        if tell is not None:
            tell(text)


class ContinuousVoiceListener:
    """The open microphone of this PC (WASAPI). What it hears goes through `Ears`."""

    def __init__(self, silence_ms: int = 700) -> None:
        self.silence_ms = silence_ms
        self._stream = None
        self._use: object = None
        self._lock = threading.Lock()
        self._running = False
        self._muted, self._saying = False, ""
        self.sample_rate = SAMPLE_RATE
        self.active_device_name = ""
        self.frames_received = 0
        self._last_level_ts = 0.0
        self._ears: Ears | None = None
        self._watchdog_gen = 0

    @property
    def is_running(self) -> bool:
        return self._running

    def set_muted(self, muted: bool, saying: str = "") -> None:
        """`saying`: SkyHover's words, if people may cut in."""
        self._muted, self._saying = bool(muted), saying
        if self._ears is not None:
            self._ears.saying, self._ears.muted = saying, self._muted

    def start(
        self,
        *,
        device_name: str = "",
        silence_ms: int | None = None,
        on_level: Callable[[float, bool], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        after: float = float("-inf"),
        **heard: Callable[..., None],
    ) -> str:
        """Listen until stopped. `heard`: the callbacks of `Ears`, and `after` as there."""
        with self._lock:
            if self._running:
                return self.active_device_name
        return sound.opened(lambda sd, use: self._open(sd, use, device_name, silence_ms, on_level, on_error, after, heard))

    def _open(
        self,
        sd,
        use: object,
        device_name: str,
        silence_ms: int | None,
        on_level: Callable[[float, bool], None] | None,
        on_error: Callable[[str], None] | None,
        after: float,
        heard: dict[str, Callable[..., None]],
    ) -> str:
        with self._lock:
            self.frames_received = 0
            self._last_level_ts = 0.0
            if silence_ms is not None:
                self.silence_ms = max(400, int(silence_ms))

        info = resolve_input_device(device_name)
        dev_idx = info.index if info is not None else None
        sr = info.sample_rate if info is not None else SAMPLE_RATE
        label = info.label if info is not None else "Default Microphone"
        ears = self._ears = Ears(sr, silence_ms=self.silence_ms, on_error=on_error, after=after, **heard)  # type: ignore[arg-type]
        ears.saying, ears.muted = self._saying, self._muted

        def _make_cb(is_float: bool):
            def _cb(indata, frames, time_info, status):
                if not self._running:
                    return
                self.frames_received += int(frames)
                raw = indata[:, 0] if indata.ndim > 1 else indata
                if is_float:
                    chunk = np.clip(raw.astype(np.float32) * 32767.0, -32768.0, 32767.0).astype(np.int16)
                else:
                    chunk = raw.astype(np.int16, copy=True)
                level, speaking = ears.feed(chunk)
                if on_level is not None and not ears.muted:
                    now = time.monotonic()
                    if now - self._last_level_ts >= 0.065:
                        self._last_level_ts = now
                        try:
                            on_level(level, speaking)
                        except Exception:
                            pass

            return _cb

        last_err: Exception | None = None
        for dtype, is_float in (("int16", False), ("float32", True)):
            stream = None
            try:
                stream = sd.InputStream(
                    device=dev_idx,
                    samplerate=sr,
                    channels=1,
                    dtype=dtype,
                    callback=_make_cb(is_float),
                )
                with self._lock:
                    self._stream, self._use = stream, use
                    self.sample_rate = sr
                    self.active_device_name = info.name if info is not None else label
                    self._running = True
                    self._watchdog_gen += 1
                    my_gen = self._watchdog_gen
                stream.start()

                def _watchdog() -> None:
                    time.sleep(3.5)
                    with self._lock:
                        still_mine = self._running and self._watchdog_gen == my_gen
                        got_frames = self.frames_received
                        dev_nm = self.active_device_name or label
                    if still_mine and got_frames <= 0:
                        self.stop()
                        if on_error is not None:
                            diag = diagnose_recording(dev_nm, 0, 0) or f"Mic '{dev_nm}' returned 0 audio frames."
                            on_error(diag)

                threading.Thread(target=_watchdog, name="skyhover-vad-watchdog", daemon=True).start()
                return label
            except Exception as exc:
                last_err = exc
                with self._lock:
                    self._running = False
                    mine, self._stream = self._stream is stream, None
                if stream is not None and mine:
                    try:
                        stream.close()
                    except Exception:
                        pass
        ears.stop()
        raise RuntimeError(f"Could not open mic '{label}' at {sr} Hz: {last_err}")

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._watchdog_gen += 1
            stream, use = self._stream, self._use
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
            sound.done(use)
        if self._ears is not None:
            self._ears.stop()


class LocalSpeaker:
    """Speaks in the background: the natural voice if it is downloaded, else the Windows voice.

    The callback gets True as soon as something is queued, so the microphone never hears
    SkyHover itself, and False when it has finished.
    """

    IDLE_S = 600.0  # then the voice model leaves memory

    def __init__(self, on_speaking_changed: Callable[[bool], None] | None = None) -> None:
        self.voice = "anna"  # for English, or "windows"; see config.voice_name
        self.voice_french = "estelle"
        self.on_missing: Callable[[str], None] | None = None  # a chosen voice is not on this PC yet
        self._warm: dict = {}
        self.speed = 1.05
        self.language = "en"  # used when a text does not show its own
        self.last_text = ""
        self.busy = False
        self._saying: list[str] = []
        self._queue: queue.Queue[tuple[int, str, str] | None] = queue.Queue()
        self._lock = threading.Lock()
        self._started = False
        self._turn = 0  # raised by stop(), which makes everything queued before it stale
        self._waiting = 0
        self._natural = None
        self._sapi = None
        self.reader = ScreenReader()
        self.use_reader = True  # speak through a running screen reader instead of beside it
        self._on_speaking_changed = on_speaking_changed

    def set_speaking_callback(self, cb: Callable[[bool], None] | None) -> None:
        self._on_speaking_changed = cb

    def speak(self, text: str, lang: str = "") -> None:
        text = " ".join((text or "").split())
        if text:
            self.last_text = text
            self._add(text, lang)

    @property
    def saying(self) -> str:
        """The words of this moment, and what comes right after them."""
        return " ".join(self._saying) if self.busy else ""

    def repeat(self) -> bool:
        if self.last_text:
            self._add(self.last_text, "")
        return bool(self.last_text)

    def tone(self, kind: str) -> None:
        """A short sound: "listen", "heard" or "off"."""
        self._add(f"\0{kind}", "")

    def _add(self, what: str, lang: str) -> None:
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._run, name="skyhover-tts", daemon=True).start()
            self._waiting += 1
            turn = self._turn
            if not self.busy:
                self._saying = []
            self.busy = True
            if not what.startswith("\0"):
                self._saying = [*self._saying[-5:], what]
        self._notify(True)
        self._queue.put((turn, what, lang))

    def stop(self) -> None:
        """Silence at once."""
        with self._lock:
            self._turn += 1
            was, self.busy = self.busy, False
        if was:
            if self.use_reader:
                self.reader.cancel()
            self._notify(False)

    def shutdown(self) -> None:
        self.stop()
        self._queue.put(None)

    def _notify(self, speaking: bool) -> None:
        cb = self._on_speaking_changed
        if cb is not None:
            try:
                cb(speaking)
            except Exception:
                pass

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=self.IDLE_S)
            except queue.Empty:
                self._natural = None
                self._drop_warm()
                continue
            if item is None:
                self._drop_warm()
                return
            turn, what, lang = item
            if turn == self._turn and not os.environ.get("SKYHOVER_MUTE"):  # set by automated checks
                try:
                    self._tone(what[1:]) if what.startswith("\0") else self._say(what, lang, turn)
                except Exception:
                    pass  # no sound device, for example
            with self._lock:
                self._waiting -= 1
                over = self._waiting == 0 and self.busy and turn == self._turn
            if over:
                time.sleep(0.2)  # let the room go quiet
                with self._lock:
                    over = self._waiting == 0 and self.busy and turn == self._turn
                    if over:
                        self.busy = False
                if over:
                    self._notify(False)

    def _say(self, text: str, lang: str, turn: int) -> None:
        from . import natural_voice

        if self.use_reader and self.reader.speak(text, lambda: turn != self._turn):
            return
        lang = lang or natural_voice.language(text, self.language)
        for model, voice, speed in self._models(lang):
            try:
                self._say_naturally(model, voice, speed, text, lang, turn)
                return
            except Exception:
                self._natural = None
                self._drop_warm()
        self._say_with_windows(text, lang, turn)

    def _drop_warm(self) -> None:
        warm, self._warm = self._warm, {}
        for model in warm.values():
            model.close()

    def _models(self, lang: str) -> Iterator[tuple]:
        """(model, voice, speed) for this language: the chosen one, then what else is on this PC."""
        from . import natural_voice, warm_voice

        wanted = self.voice_french if lang == "fr" else self.voice
        if wanted == "windows":
            return
        if wanted in warm_voice.VOICES:
            if warm_voice.installed(lang):
                if lang not in self._warm:
                    self._warm[lang] = warm_voice.WarmVoice(lang)
                yield self._warm[lang], wanted, self.speed / 1.05  # its own pace is what is called normal
            elif self.on_missing is not None:
                self.on_missing(lang)
        if natural_voice.installed():
            if self._natural is None:
                self._natural = natural_voice.NaturalVoice()
            yield self._natural, wanted if wanted in natural_voice.VOICES else "F1", self.speed

    def _say_naturally(self, model, voice: str, speed: float, text: str, lang: str, turn: int) -> None:
        from concurrent.futures import ThreadPoolExecutor

        from . import natural_voice

        with ThreadPoolExecutor(1, "skyhover-tts-next") as ahead:
            jobs = [ahead.submit(model.speak, part, voice, speed=speed, lang=lang) for part in natural_voice.sentences(text)]
            with sound.playing() as sd, sd.OutputStream(samplerate=model.rate, channels=1, dtype="int16", latency="high") as out:
                block = model.rate // 20
                for job in jobs:
                    samples = job.result() if turn == self._turn else None
                    if samples is None:
                        break
                    samples = np.concatenate([samples, np.zeros(model.rate // 8, np.int16)])
                    for start in range(0, len(samples), block):
                        if turn != self._turn:
                            break
                        out.write(samples[start : start + block].reshape(-1, 1))
                if turn != self._turn:
                    for job in jobs:
                        job.cancel()
                    out.abort()

    def make(self, text: str, lang: str = "") -> Iterator[tuple[np.ndarray, int]]:
        """The same voice without playing it here: (float samples, rate) for each sentence."""
        from . import natural_voice

        text = " ".join((text or "").split())
        lang = lang or natural_voice.language(text, self.language)
        for model, voice, speed in self._models(lang):
            for part in natural_voice.sentences(text):
                samples = model.speak(part, voice, speed=speed, lang=lang)
                yield np.concatenate([samples, np.zeros(model.rate // 8, np.int16)]).astype(np.float32) / 32768, model.rate
            return
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            sapi, stream = win32com.client.Dispatch("SAPI.SpVoice"), win32com.client.Dispatch("SAPI.SpMemoryStream")
            stream.Format.Type = 22  # 22 kHz, 16 bit, mono
            sapi.AudioOutputStream = stream
            self._pick_windows_voice(sapi, lang)
            sapi.Speak(text)
            yield np.frombuffer(bytes(stream.GetData()), np.int16).astype(np.float32) / 32768, 22050
        finally:
            del sapi, stream
            pythoncom.CoUninitialize()

    def _pick_windows_voice(self, sapi, lang: str) -> None:
        wanted = ("40C", "C0C") if lang == "fr" else ("409", "809")
        for code in wanted:
            found = sapi.GetVoices(f"Language={code}")
            if found.Count:
                sapi.Voice = found.Item(0)
                break
        sapi.Rate = max(-10, min(10, round((self.speed - 1.0) * 10)))

    def _say_with_windows(self, text: str, lang: str, turn: int) -> None:
        import pythoncom
        import win32com.client

        if self._sapi is None:
            pythoncom.CoInitialize()
            self._sapi = win32com.client.Dispatch("SAPI.SpVoice")
        sapi = self._sapi
        self._pick_windows_voice(sapi, lang)
        sapi.Speak(text, 1)  # returns at once
        while not sapi.WaitUntilDone(50):
            if turn != self._turn:
                sapi.Speak("", 3)
                return

    @staticmethod
    def _tone(kind: str) -> None:
        rate = 44100
        notes = {"listen": (660, 880), "heard": (880,), "off": (880, 660)}[kind]
        parts = []
        for pitch in notes:
            n = np.arange(int(rate * 0.075))
            fade = np.minimum(1.0, np.minimum(n, n[::-1]) / (rate * 0.012))
            parts.append(np.sin(2 * np.pi * pitch * n / rate) * fade * 5200)
        with sound.playing() as sd, sd.OutputStream(samplerate=rate, channels=1, dtype="int16") as out:
            out.write(np.concatenate(parts).astype(np.int16).reshape(-1, 1))
