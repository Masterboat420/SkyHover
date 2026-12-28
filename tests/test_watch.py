"""Watching the user's own work, power mode and hearing its name."""

from __future__ import annotations

import json
import time

import pytest
from PIL import Image

from skyhover import usage, wake, watch
from skyhover.marks import Mark
from skyhover.watch import Notes, Remark, Rhythm, Watch
from test_routine import desk  # noqa: F401
from test_ui import _until, app, ui  # noqa: F401

WRONG = json.dumps({"tell": True, "sure": 90, "what": "Maple Woods is marked as Water", "fix": "Set its type to Forest", "box": [10, 20, 100, 30]})
FINE = '{"tell": false, "sure": 95, "what": ""}'


class _Reader:
    def __init__(self):
        self.window, self.shade, self.password, self.full, self.grabs = (7, "qgis.exe", "map"), 0, False, False, 0

    def active_window(self, _own):
        return self.window

    def busy(self):
        return self.full

    def has_password_field(self, _hwnd):
        return self.password

    def grab(self, _hwnd):
        self.grabs += 1
        return Image.new("RGB", (3200, 1800), (self.shade, 90, 90)), 100, 50


@pytest.fixture
def watching(tmp_path):
    class _Bench:
        reader, answers, asked, told = _Reader(), [], [], []
        clock, idle, may = 1000.0, 99.0, True

    b = _Bench()
    b.answers, b.asked, b.told = [], [], []

    async def _look(text, frame, again):
        b.asked.append((text, frame, again))
        return b.answers.pop(0) if b.answers else FINE

    b.watch = Watch(
        _look, b.told.append, apps=lambda: ["QGIS", "excel.exe"], private=lambda: ["keepass"], own=lambda: [], may_look=lambda: b.may,
        notes=Notes(tmp_path / "w.json"), reader=b.reader, idle=lambda: b.idle, now=lambda: b.clock,
    )  # fmt: skip

    def _change(*answers, wait=60.0):
        """The user does something, and pauses."""
        b.answers = list(answers)
        b.watch.tick()
        b.reader.shade = (b.reader.shade + 60) % 250
        b.watch.tick()
        b.clock += wait
        return b.watch.tick()

    b.change = _change
    return b


def test_it_looks_once_after_a_change_and_a_pause(watching):
    b = watching
    for _ in range(5):
        b.clock += 60
        assert not b.watch.tick(), "nothing changed, so nothing is asked"
    assert b.change(FINE) and len(b.asked) == 1 and not b.told
    b.clock += 600
    assert not b.watch.tick() and len(b.asked) == 1


def test_a_remark_points_at_its_place(watching):
    assert watching.change(WRONG)
    remark = watching.told[0]
    assert (remark.what, remark.fix, remark.app) == ("Maple Woods is marked as Water", "Set its type to Forest", "qgis.exe")
    assert remark.place == Mark(120, 90, 200, 60), "the picture was half the size of the window, which is not at the corner"
    assert watching.asked[0][1].width == watch.EDGE


def test_it_waits_while_they_work(watching):
    b = watching
    b.idle = 0.5
    assert not b.change(WRONG)
    b.idle = 99.0
    assert b.watch.tick()
    assert not b.change(WRONG, wait=10.0), "not again so soon"


@pytest.mark.parametrize("what", ["another program", "a private window", "a password", "full screen", "busy", "nothing"])
def test_what_it_never_looks_at(watching, what):
    b = watching
    if what == "another program":
        b.reader.window = (7, "chrome.exe", "bank")
    elif what == "a private window":
        b.reader.window = (7, "excel.exe", "report InPrivate")
    elif what == "a password":
        b.reader.password = True
    elif what == "full screen":
        b.reader.full = True
    elif what == "busy":
        b.may = False
    else:
        b.reader.window = None
    assert not b.change(WRONG) and not b.asked
    if what in ("another program", "a private window", "nothing"):
        assert b.reader.grabs == 0, "not even on this PC"


def test_coming_to_a_window_is_not_a_change(watching):
    b = watching
    b.watch.tick()
    b.reader.window, b.reader.shade = (8, "excel.exe", "sheet"), 200
    b.watch.tick()
    b.clock += 100
    assert not b.watch.tick()


@pytest.mark.parametrize("answer", [
    FINE, "I think it is fine.", "", "{", "[1]", '{"tell": "yes", "sure": 99, "what": "x"}', '{"tell": true, "sure": 40, "what": "Maybe"}',
    '{"tell": true, "sure": "a lot", "what": "Hmm"}', '{"tell": true, "sure": 99, "what": ""}',
])  # fmt: skip
def test_doubt_means_silence(watching, answer):
    assert watching.change(answer) and not watching.told


def test_the_same_thing_is_not_said_twice(watching):
    b = watching
    b.change(WRONG)
    b.change(WRONG)
    assert len(b.asked) == 2 and len(b.told) == 1


def test_not_a_mistake_is_remembered_and_makes_it_quieter(watching, tmp_path):
    b = watching
    b.watch.notes.wrong("qgis.exe", "Maple Woods is marked as Water")
    b.change(json.dumps({"tell": True, "sure": 99, "what": "Maple Woods is still marked as Water"}))
    assert not b.told
    assert Notes(tmp_path / "w.json").known("qgis.exe", "maple woods is marked as water.")
    assert not b.watch.notes.known("excel.exe", "Maple Woods is marked as Water") and not b.watch.notes.known("qgis.exe", "The total is off by 100")
    low = b.watch.notes.bar()
    for n in range(9):
        b.watch.notes.wrong("qgis.exe", f"other thing {n}")
    assert low < b.watch.notes.bar() <= 94 and b.watch.notes.slower() == 2.0


def test_power_mode_is_quick_and_checks_twice(watching):
    b = watching
    b.watch.power = True
    assert b.change(WRONG, FINE, wait=7.0) and not b.told and [a for _t, _f, a in b.asked] == [False, True]
    assert "Maple Woods is marked as Water" in b.asked[1][0]
    b.change(WRONG, WRONG, wait=7.0)
    assert len(b.told) == 1


def test_odd_boxes(watching):
    for box in (None, [1, 2, 3], ["a", 1, 2, 3], [5, 5, 0, 0], [99999, 5, 10, 10], "x"):
        b = watching
        b.watch.last = ""
        b.change(json.dumps({"tell": True, "sure": 90, "what": "Something else entirely", "box": box}))
        assert b.told[-1].place is None


def test_rhythm():
    r = Rhythm()
    assert not r.ready(1e6, 1e6, watch.CALM)
    r.changed(100.0)
    assert not r.ready(102.0, 99, watch.CALM) and r.ready(105.0, 99, watch.CALM)
    r.looked(105.0)
    r.changed(106.0)
    assert not r.ready(112.0, 99, watch.CALM) and r.ready(112.0, 99, watch.POWER) and not r.ready(160.0, 99, watch.CALM, 2.0)


@pytest.mark.parametrize("said, wants", [
    ("power mode", ("power", True)), ("turn off power mode", ("power", False)), ("watch mode off", ("watch", False)), ("mode puissance", ("power", True)),
    ("arrête le mode surveillance", ("watch", False)), ("watch", None), ("power", None), ("turn off the power", None), ("watch this video", None),
])  # fmt: skip
def test_switching_by_words(said, wants):
    assert watch.switch(said) == wants


# In the app ----------------------------------------------------------------------------------------


REMARK = Remark("Maple Woods is marked as Water", "Set its type to Forest", "qgis.exe", "Land use", 90, Mark(100, 100, 80, 30), 0)


@pytest.fixture
def watcher(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(desk.routine.watch), "running", property(lambda self: True))
    return desk


def test_a_remark_is_quiet_and_changes_nothing(app, watcher):  # noqa: F811
    watcher.routine._on_remark(REMARK)
    assert watcher.island.state == "remark" and not watcher.started and not watcher.speaker.heard
    watcher.island.show_btn.click()
    assert watcher.rings.isVisible() and watcher.island.state == "remark"
    watcher.island.answer_remark("close")
    assert not watcher.rings.isVisible() and watcher.island.state == "rest" and not watcher.started


def test_fix_it_and_not_a_mistake(app, watcher):  # noqa: F811
    watcher.routine._on_remark(REMARK)
    watcher.island.answer_remark("wrong")
    assert watcher.routine.watch.notes.known("qgis.exe", REMARK.what) and not watcher.started
    watcher.routine._on_remark(REMARK)
    watcher.island.fix_btn.click()
    assert watcher.started[0][0] == "Fix this mistake in Land use: Maple Woods is marked as Water. Set its type to Forest"


def test_no_remark_during_a_job(app, watcher):  # noqa: F811
    watcher.submit("open the mail")
    watcher.routine._on_remark(REMARK)
    assert not watcher.island.remark and not watcher.routine._may_look()


def test_power_mode_ends_by_itself(app, desk):  # noqa: F811
    r = desk.routine
    r.set_power(True)
    assert desk.engine.power and desk.window.power_switch.isChecked()
    r._on_looked()
    assert desk.island.power == "Power, 1 look" == desk.island.rest_note.text()
    r.tick()
    assert desk.engine.power
    r.idle = lambda: 9999.0
    r.tick()
    assert not desk.engine.power and "stepped away" in desk.phone._chat[-1]["text"] and not desk.window.power_switch.isChecked()
    r.idle = lambda: 0.0
    r.set_power(True)
    r._power_since -= desk.settings.power_minutes * 60
    r.tick()
    assert not desk.engine.power
    desk.settings.auto_limit = 1
    desk.engine.usage.add("watch", "m")
    r.set_power(True)
    assert not desk.engine.power and not r._may_look(), "the limit holds"


def test_watching_needs_a_program_and_the_switch(app, desk, monkeypatch):  # noqa: F811
    on = []
    monkeypatch.setattr(desk.routine.watch, "start", lambda: on.append(True))
    monkeypatch.setattr(desk.routine.watch, "stop", lambda: on.append(False))
    monkeypatch.setattr(desk, "_open_settings", lambda page: on.append(page))
    desk.submit("watch mode on")
    assert on == [False, "Watch"], "it asks which programs"
    desk.window.watch_edit.setText("qgis, excel")
    desk.window.watch_edit.editingFinished.emit()
    assert on[-1] is True and desk.settings.watch_apps == ["qgis", "excel"]
    desk.submit("watch mode off")
    assert on[-1] is False and not desk.settings.watch_on and not desk.started


def test_the_usage_page(app, desk):  # noqa: F811
    desk.engine.usage.add("jobs", "claude-code:sonnet", sent=1000, price=0.02)
    desk.engine.usage.add("watch", "claude-code:haiku", sent=3000)
    desk.window.open("Usage")
    _until(app, lambda: "2 requests" in desk.window.today_row.about.text())
    assert "Used today: 1" in desk.window.limit_row.about.text() and desk.window.usage_box.count() == 2
    desk.window.clear_usage_btn.click()
    _until(app, lambda: desk.window.today_row.about.text() == "Nothing yet")
    assert usage.describe(desk.engine.usage.total()) == "Nothing yet"


# Its name -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("heard, rest", [
    ("Skyhover, open my email.", "open my email"), ("Sky Hover open my email.", "open my email"), ("Hey Sky Hover scroll down.", "scroll down"),
    ("Hey Sky Horror.", ""), ("Skiover ouvre mes courriels.", "ouvre mes courriels"), ("Dis Sky Over ferme cette fenêtre.", "ferme cette fenêtre"),
    ("The sky over the city was grey.", None), ("Sky over London is grey.", None), ("Hover over the button.", None), ("Le ciel est couvert.", None),
    ("I use SkyHover every day.", None), ("Hey, how are you?", None), ("", None), ("Okay.", None),
])  # fmt: skip
def test_the_name(heard, rest):
    assert wake.called(heard) == rest


def test_the_name_as_this_user_says_it():
    own = ["Ski au vert.", "Disquets au vert", "ok"]
    assert wake.called("Ski au vert ouvre mes courriels.", own) == "ouvre mes courriels"
    assert wake.called("Disquet au vert, ferme la fenêtre", own) == "ferme la fenêtre", "nearly the same will do"
    assert wake.called("ok, on y va", own) is None and wake.called("Le ski au vert est fermé", own) is None


def test_only_the_name_starts_anything(app, desk, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(desk, "keep_listening", lambda after=None: opened.append(True))
    monkeypatch.setattr(desk.routine.waker, "stop", lambda: None)
    desk.settings.wake_word = True
    desk.routine._on_heard("We should delete everything today")
    assert not desk.started and not opened
    desk.routine._on_heard("SkyHover")
    assert opened and not desk.started, "the name alone only listens"
    desk.routine._on_heard("SkyHover, open my email")
    assert desk.started[0][0] == "open my email" and desk.started[0][1]["spoken"]
    assert desk.started[0][1]["careful"] and len(opened) == 2, "it goes on listening, and risky steps need a yes"
    stopped = []
    monkeypatch.setattr(desk.engine, "stop", lambda why="": stopped.append(why))
    desk.routine._on_heard("SkyHover, stop")
    assert stopped
    desk.settings.wake_word = False
    desk.finish()
    desk.routine._on_heard("SkyHover, open my email")
    assert len(desk.started) == 1


def test_the_microphone_is_shared(app, desk, monkeypatch):  # noqa: F811
    r, log = desk.routine, []

    class _Waker:
        is_running = False

        def start(self, **_how):
            self.is_running = True
            log.append("start")

        def stop(self):
            self.is_running = False
            log.append("stop")

        def set_muted(self, on):
            pass

    r.waker = _Waker()
    r._sync_wake()
    assert not log, "off unless switched on"
    desk.settings.wake_word = True
    r._sync_wake()
    _until(app, lambda: r.waker.is_running and not r._waking)
    r._sync_wake()
    assert desk.island._ears_on, "that it listens is always in sight"
    desk._mic_opening = True
    r._sync_wake()
    assert log == ["start", "stop"] and not desk.island._ears_on


def test_teaching_it_a_voice(app, desk, monkeypatch):  # noqa: F811
    heard = ["Ski au vert.", "Ski au vert", "hm"]

    class _Voice:
        is_recording = False
        start = staticmethod(lambda **_k: "mic")
        stop_and_get_pcm = staticmethod(lambda: (b"", 16000, 1, 1, "mic"))
        transcribe = staticmethod(lambda pcm, sample_rate=0: heard.pop(0))

    monkeypatch.setattr(desk, "voice", _Voice())
    monkeypatch.setattr("skyhover.routine.time.sleep", lambda s: None)
    desk.routine.teach_name()
    _until(app, lambda: not desk.routine._teaching)
    assert desk.settings.wake_heard == ["Ski au vert.", "Ski au vert"] and "Got it" in desk.window.wake_row.about.text()
    assert time.monotonic() > 0
