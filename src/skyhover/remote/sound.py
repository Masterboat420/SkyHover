"""What the PC plays, for the phone's speaker. Nothing is recorded: sound goes out as it comes."""

from __future__ import annotations

import contextlib
import ctypes
import struct
import sys
import threading
import time
from collections.abc import Callable

import numpy as np

HEAD = struct.Struct(">BBBHB")  # kind, how it is written (1: 16-bit, 2: mu-law), channels, rate / 10, what (0: PC, 1: SkyHover's voice)
PCM, MULAW = 1, 2
PC, VOICE = 0, 1
# (rate divided by, stereo, mu-law). Mu-law halves the size and is hard to hear on a phone.
WAYS = {"saver": (2, False, True), "normal": (2, True, True), "sharp": (1, True, False)}
QUIET = 1.5e-4  # below this nothing is playing
CHUNK_S = 0.04


def mulaw(samples: np.ndarray) -> bytes:
    """Floats from -1 to 1 as one byte each (G.711, continuous form)."""
    x = np.clip(samples, -1.0, 1.0)
    y = np.sign(x) * np.log1p(255.0 * np.abs(x)) / np.log1p(255.0)
    return ((y + 1.0) * 127.5 + 0.5).astype(np.uint8).tobytes()


def package(samples: np.ndarray, rate: int, how: str, what: int = PC) -> bytes:
    """Float samples (frames, channels) as one message for the page."""
    divide, stereo, small = WAYS[how]
    if samples.shape[1] > 2:
        samples = samples[:, :2]
    if not stereo and samples.shape[1] == 2:
        samples = samples.mean(axis=1, keepdims=True)
    if divide > 1 and rate >= 32000:
        whole = len(samples) // divide * divide
        samples, rate = samples[:whole].reshape(-1, divide, samples.shape[1]).mean(axis=1), rate // divide
    body = mulaw(samples) if small else (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    return HEAD.pack(3, MULAW if small else PCM, samples.shape[1], rate // 10, what) + body


class _Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", ctypes.c_uint), ("bytes_per_s", ctypes.c_uint),
                ("frame", ctypes.c_ushort), ("bits", ctypes.c_ushort), ("more", ctypes.c_ushort)]  # fmt: skip


def _interfaces():
    """The few parts of Windows' sound interface that are needed."""
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    P, dword, longlong = ctypes.POINTER, ctypes.c_uint32, ctypes.c_longlong
    m = lambda name, *args: COMMETHOD([], HRESULT, name, *args)  # noqa: E731

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            m("Activate", (["in"], P(GUID)), (["in"], dword), (["in"], ctypes.c_void_p), (["out"], P(P(IUnknown)))),
            m("OpenPropertyStore", (["in"], dword), (["out"], P(P(IUnknown)))),
            m("GetId", (["out"], P(ctypes.c_wchar_p))),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            m("EnumAudioEndpoints", (["in"], dword), (["in"], dword), (["out"], P(P(IUnknown)))),
            m("GetDefaultAudioEndpoint", (["in"], dword), (["in"], dword), (["out"], P(P(IMMDevice)))),
        ]

    class IAudioClient(IUnknown):
        _iid_ = GUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
        _methods_ = [
            m("Initialize", (["in"], dword), (["in"], dword), (["in"], longlong), (["in"], longlong), (["in"], P(_Format)), (["in"], ctypes.c_void_p)),
            m("GetBufferSize", (["out"], P(dword))),
            m("GetStreamLatency", (["out"], P(longlong))),
            m("GetCurrentPadding", (["out"], P(dword))),
            m("IsFormatSupported", (["in"], dword), (["in"], P(_Format)), (["out"], P(P(_Format)))),
            m("GetMixFormat", (["out"], P(P(_Format)))),
            m("GetDevicePeriod", (["out"], P(longlong)), (["out"], P(longlong))),
            m("Start"),
            m("Stop"),
            m("Reset"),
            m("SetEventHandle", (["in"], ctypes.c_void_p)),
            m("GetService", (["in"], P(GUID)), (["out"], P(P(IUnknown)))),
        ]

    class IAudioCaptureClient(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
        _methods_ = [
            m("GetBuffer", (["out"], P(ctypes.c_void_p)), (["out"], P(dword)), (["out"], P(dword)), (["out"], P(ctypes.c_ulonglong)), (["out"], P(ctypes.c_ulonglong))),
            m("ReleaseBuffer", (["in"], dword)),
            m("GetNextPacketSize", (["out"], P(dword))),
        ]

    return IMMDeviceEnumerator, IAudioClient, IAudioCaptureClient


class Loopback:
    """The sound going to the PC's speakers right now. Belongs to the thread that uses it."""

    def __init__(self) -> None:
        import comtypes
        import comtypes.client
        from comtypes import GUID

        with contextlib.suppress(OSError):  # this thread is set up already
            comtypes.CoInitializeEx(0)
        self._enumerator_type, self._client_type, self._capture_type = _interfaces()
        self._enumerator = comtypes.client.CreateObject(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=self._enumerator_type)
        device = self._enumerator.GetDefaultAudioEndpoint(0, 0)  # what plays now
        self._id = device.GetId()
        self._client = device.Activate(self._client_type._iid_, 23, None).QueryInterface(self._client_type)
        mix = self._client.GetMixFormat()
        self.rate, self.channels = mix.contents.rate, mix.contents.channels
        if mix.contents.bits != 32:
            raise OSError("unexpected sound format")
        self._client.Initialize(0, 0x00020000, 2_000_000, 0, mix, None)  # shared, loopback, 0.2 s
        ctypes.WinDLL("ole32").CoTaskMemFree(mix)
        self._capture = self._client.GetService(self._capture_type._iid_).QueryInterface(self._capture_type)
        self._client.Start()

    def changed(self) -> bool:
        """The user switched to other speakers or headphones."""
        try:
            return self._enumerator.GetDefaultAudioEndpoint(0, 0).GetId() != self._id
        except Exception:
            return True

    def read(self) -> np.ndarray:
        """Everything since the last call, as floats (frames, channels). Empty while nothing plays."""
        parts = []
        while self._capture.GetNextPacketSize():
            data, frames, flags, _at, _when = self._capture.GetBuffer()
            if frames and data and not flags & 2:  # 2: silent
                raw = np.ctypeslib.as_array(ctypes.cast(data, ctypes.POINTER(ctypes.c_float)), (frames * self.channels,))
                parts.append(raw.reshape(-1, self.channels).copy())
            elif frames:
                parts.append(np.zeros((frames, self.channels), np.float32))
            self._capture.ReleaseBuffer(frames)
        return np.concatenate(parts) if parts else np.zeros((0, self.channels), np.float32)

    def close(self) -> None:
        try:
            self._client.Stop()
        except Exception:
            pass


class SoundStream(threading.Thread):
    """Sends the PC's sound to one phone while it is wanted and something plays."""

    def __init__(self, send: Callable[[bytes], None], source: Callable[[], Loopback] = Loopback) -> None:
        super().__init__(name="skyhover-phone-sound", daemon=True)
        self._send, self._source = send, source
        self._stop_now, self._wake = threading.Event(), threading.Event()
        self.on = False
        self.how = "normal"

    def show(self, on: bool, how: str = "") -> None:
        self.on = on
        if how in WAYS:
            self.how = how
        self._wake.set()

    def stop(self) -> None:
        self._stop_now.set()
        self._wake.set()

    def run(self) -> None:
        source = None
        looked = 0.0
        while not self._stop_now.is_set():
            if not self.on:
                if source is not None:
                    source.close()
                    source = None
                self._wake.wait()
                self._wake.clear()
                continue
            try:
                now = time.monotonic()
                if source is not None and now - looked > 2.0:
                    looked = now
                    if source.changed():
                        source.close()
                        source = None
                if source is None:
                    source, looked = self._source(), now
                samples = source.read()
                if len(samples) and float(np.abs(samples).max()) > QUIET:
                    self._send(package(samples, source.rate, self.how))
            except Exception:  # no sound device just now
                source = None
                self._stop_now.wait(2.0)
            self._stop_now.wait(CHUNK_S)
        if source is not None:
            source.close()


if sys.platform != "win32":  # pragma: no cover
    Loopback = None  # type: ignore[assignment,misc]
