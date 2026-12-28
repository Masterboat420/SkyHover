"""Microphones and speakers that are connected while SkyHover is running."""

import sys
import types

import pytest

from skyhover import sound
from skyhover.voice import ContinuousVoiceListener, LocalSpeaker, VoiceRecorder, list_input_devices

BUILT_IN, BUDS = "Built-in microphone", "Earbuds"


class Stream:
    def __init__(self, pc, device=None, **_):
        if device is None and not pc.listed:
            raise RuntimeError("Error querying device -1")
        self.pc, self.name = pc, pc.listed[device] if device is not None else "speaker"
        if self.name in pc.refuses:
            raise RuntimeError("busy")
        self.open = True
        pc.streams.append(self)

    def start(self):
        if self.pc.wont_start:
            self.pc.wont_start -= 1
            raise RuntimeError("did not start")

    def stop(self): ...
    def abort(self): ...
    def write(self, _samples): ...

    def close(self):
        assert self in self.pc.streams, "closed after the library had thrown it away"
        self.open = False
        self.pc.streams.remove(self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class PC:
    """A sound library that lists what is connected once, like the real one."""

    def __init__(self, *devices):
        self.plugged, self.refuses, self.wont_start = list(devices), set(), 0
        self.streams, self.looks = [], 0
        self.listed = list(devices)
        self.sd = types.ModuleType("sounddevice")
        self.sd._terminate, self.sd._initialize = self.terminate, self.initialize
        self.sd.query_hostapis = lambda: [{"name": "Windows WASAPI", "default_input_device": 0}]
        self.sd.query_devices = lambda: [
            {"name": n, "hostapi": 0, "max_input_channels": 1, "default_samplerate": 16000.0} for n in self.listed
        ]
        self.sd.InputStream = self.sd.OutputStream = lambda **k: Stream(self, **k)

    def terminate(self):
        assert not self.streams, "this would have cut off a sound"

    def initialize(self):
        self.looks += 1
        self.listed = list(self.plugged)


@pytest.fixture
def pc(monkeypatch):
    def make(*devices):
        it = PC(*devices)
        monkeypatch.setitem(sys.modules, "sounddevice", it.sd)
        monkeypatch.setattr(sound, "connected", lambda: tuple(it.plugged))
        monkeypatch.setattr(sound, "_seen", tuple(devices))
        monkeypatch.setattr(sound, "_open", set())
        return it

    return make


def mics():
    return [d.name for d in list_input_devices()]


@pytest.fixture(params=["hold to talk", "hands-free"])
def ear(request):
    if request.param == "hold to talk":
        it = VoiceRecorder()
        it.close = it.stop_and_get_pcm
    else:
        it = ContinuousVoiceListener()
        it.close = it.stop
    yield it
    it.close()


def test_earbuds_connected_after_the_start_are_found(pc, ear):
    it = pc()
    it.plugged = [BUDS]
    assert ear.start(device_name=BUDS).startswith(BUDS)
    assert it.looks == 1


def test_the_chosen_earbuds_are_used_and_not_the_microphone_that_was_there_before(pc, ear):
    it = pc(BUILT_IN)
    it.plugged = [BUILT_IN, BUDS]
    assert ear.start(device_name=BUDS).startswith(BUDS)


def test_without_the_earbuds_the_other_microphone_still_works(pc, ear):
    it = pc(BUDS, BUILT_IN)
    it.plugged = [BUILT_IN]
    assert ear.start(device_name=BUDS).startswith(BUILT_IN)


def test_it_does_not_look_again_when_nothing_changed(pc, ear):
    it = pc(BUDS)
    for _ in range(3):
        ear.start(device_name=BUDS)
        ear.close()
    assert it.looks == 0 and not sound._open


def test_a_microphone_that_fails_is_tried_once_more_after_looking_again(pc, ear):
    it = pc(BUDS)
    it.wont_start = 2  # both ways of opening it
    assert ear.start(device_name=BUDS).startswith(BUDS)
    assert it.looks == 1 and len(it.streams) == 1


def test_no_microphone_at_all_is_said_and_leaves_nothing_open(pc, ear):
    it = pc()
    with pytest.raises(RuntimeError, match="Could not open mic"):
        ear.start(device_name=BUDS)
    assert not sound._open and not it.streams
    it.plugged = [BUDS]
    assert ear.start(device_name=BUDS).startswith(BUDS)


def test_speech_is_never_cut_off_to_look_for_a_microphone(pc, ear):
    it = pc(BUILT_IN)
    with sound.playing() as sd, sd.OutputStream():
        it.plugged = [BUILT_IN, BUDS]
        assert mics() == [BUILT_IN]
        it.refuses = {BUILT_IN}
        with pytest.raises(RuntimeError):
            ear.start(device_name=BUDS)
        assert it.looks == 0
    assert mics() == [BUILT_IN, BUDS]


def test_an_open_microphone_is_never_cut_off(pc, ear):
    it = pc(BUILT_IN)
    ear.start(device_name=BUILT_IN)
    it.plugged = [BUILT_IN, BUDS]
    LocalSpeaker._tone("listen")
    assert mics() == [BUILT_IN] and it.looks == 0 and len(it.streams) == 1
    ear.close()
    assert mics() == [BUILT_IN, BUDS]


def test_looking_again_is_repeated_if_it_failed(pc):
    it = pc()
    it.plugged = [BUDS]
    works, it.sd._initialize = it.sd._initialize, lambda: 1 / 0
    assert mics() == []
    it.sd._initialize = works
    assert mics() == [BUDS]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_says_what_is_connected():
    names = sound.connected()
    assert names == sound.connected()
    assert all(n.startswith(("In ", "Out ")) and len(n) > 4 for n in names)
