"""The job list, schedules, starting with Windows, and how they work in the app."""

from __future__ import annotations

import datetime as dt
import threading

import pytest

from skyhover import joblist, schedules, startup
from skyhover.joblist import JobList, Wish
from skyhover.schedules import Plan, Schedules
from test_ui import _until, app, ui  # noqa: F401

NOW = dt.datetime(2026, 12, 23, 10, 30)  # a Wednesday


# The list ----------------------------------------------------------------------------------------


def test_the_list_keeps_its_order_and_survives_a_restart(tmp_path):
    jobs = JobList(tmp_path / "j.json")
    a, b, c = jobs.add("one"), jobs.add("two", remote=True, display=2, spoken=True, also=["too"]), jobs.add("zero", first=True)
    jobs.move(b.id, -5)
    assert [w.text for w in jobs.items] == ["two", "zero", "one"]
    again = JobList(tmp_path / "j.json")
    first = again.next()
    assert (first.text, first.remote, first.display, first.spoken, first.also) == ("two", True, 2, True, ("too",))
    again.remove(again.items[0].id)
    assert again.remove(99) is None and [w.text for w in JobList(tmp_path / "j.json").items] == ["one"]
    for _ in range(joblist.MOST):
        again.add("more")
    assert len(again.items) == joblist.MOST and again.add("too much") is None and a and c


def test_a_damaged_list_does_no_harm(tmp_path):
    for text in ("{", '{"a": 1}', '[{"no": 1}]', "[5]"):
        (tmp_path / "j.json").write_text(text, encoding="utf-8")
        assert JobList(tmp_path / "j.json").items == []


@pytest.mark.parametrize("said, wish", [
    ("do this first: open mail", Wish("first", "open mail")), ("then save it", Wish("add", "save it")), ("next, open Word", Wish("add", "open Word")),
    ("cancel the second one", Wish("remove", place=1)), ("remove the last job from the list", Wish("remove", place=-1)), ("annule le deuxième", Wish("remove", place=1)),
    ("what's next?", Wish("read")), ("clear the list", Wish("clear")), ("go on with the list", Wish("go")), ("ensuite ouvre Word", Wish("add", "ouvre Word")),
    ("next slide please", None), ("cancel the meeting", None), ("open the list", None), ("delete the second paragraph", None),
])  # fmt: skip
def test_words_about_the_list(said, wish):
    assert joblist.wish(said) == wish


# Times -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, when, task, mouse", [
    ("Every Friday at 4, make the weekly report", "every Friday at 4:00 PM", "Make the weekly report", True),
    ("make the weekly report every Friday at 4", "every Friday at 4:00 PM", "Make the weekly report", True),
    ("At 9 am every day check the weather", "every day at 9:00 AM", "Check the weather", False),
    ("every morning open my email", "every day at 8:00 AM", "Open my email", True),
    ("every day at 16:30 save my work", "every day at 4:30 PM", "Save my work", True),
    ("every month on the 1st at 10 send the invoice", "every month on the 1st at 10:00 AM", "Send the invoice", True),
    ("Tomorrow at 7, open Spotify", "on Thursday, December 24 at 7:00 AM", "Open Spotify", True),
    ("in 20 minutes save this document", "on Wednesday, December 23 at 10:50 AM", "Save this document", True),
    ("on Monday at 9 open the budget file", "on Monday, December 28 at 9:00 AM", "Open the budget file", True),
    ("at 9 open the budget file", "on Thursday, December 24 at 9:00 AM", "Open the budget file", True),
    ("Chaque vendredi à 16h, fais le rapport", "every Friday at 4:00 PM", "Fais le rapport", True),
    ("Chaque jour à 4h, fais la copie", "every day at 4:00 AM", "Fais la copie", True),
    ("demain à 8h ouvre QGIS", "on Thursday, December 24 at 8:00 AM", "Ouvre QGIS", True),
    ("at noon every weekday look up the weather in Paris", "Monday to Friday at 12:00 PM", "Look up the weather in Paris", False),
])  # fmt: skip
def test_times_in_words(said, when, task, mouse):
    plan = schedules.parse(said, NOW)
    assert plan is not None and (plan.words(), plan.text, plan.mouse) == (when, task, mouse)


@pytest.mark.parametrize("said", [
    "Create a meeting every friday at 4", "open the file from friday", "send an email saying I arrive tomorrow at 4", "set the alarm for tomorrow at 7",
    "click the button at 300 200", "scroll down", "in 2026 sales grew, make a chart", "every row at 5 percent", "rename every file in this folder",
    "zoom at 50%", "every day", "delete every monday column", "at 25 open the file", "look at 3 files",
])  # fmt: skip
def test_ordinary_requests_stay_ordinary(said):
    assert schedules.parse(said, NOW) is None


def test_when_something_is_due(tmp_path):
    now = [NOW]
    plans = Schedules(tmp_path / "s.json", lambda: now[0])
    weekly = plans.add(Plan(text="report", every="week", day=4, at="16:00"))
    daily = plans.add(Plan(text="backup", every="day", at="09:00"))
    assert plans.due() == [], "not for times before it was made"
    now[0] = dt.datetime(2026, 12, 25, 16, 0)
    assert [(p.text, when.hour) for p, when in plans.due()] == [("backup", 9), ("report", 16)]
    plans.handled(weekly, plans.due()[1][1])
    assert [p.text for p, _ in plans.due()] == ["backup"], "never twice"
    now[0] = dt.datetime(2027, 1, 20, 12, 0)
    assert len(plans.due()) == 2, "however often it was missed, it is due once"
    again = Schedules(tmp_path / "s.json", lambda: now[0])
    assert [p.text for p in again.plans] == ["report", "backup"] and len(again.due()) == 2
    again.switch(daily.id, False)
    again.switch(daily.id, True)
    assert [p.text for p, _ in again.due()] == ["report"], "what was missed while it was off stays missed"


def test_once_and_the_last_day_of_the_month(tmp_path):
    now = [NOW]
    plans = Schedules(tmp_path / "s.json", lambda: now[0])
    plans.add(Plan(text="once", every="once", at="11:00", date="2026-12-23"))
    now[0] = NOW.replace(hour=11)
    plan, when = plans.due()[0]
    plans.handled(plan, when)
    assert plans.plans == []
    assert Plan(text="x", every="month", day=31, at="08:00").next(dt.datetime(2027, 2, 3)).day == 28
    assert Plan(text="x", every="month", day=3).words().startswith("every month on the 3rd")


def test_damaged_schedules_are_left_out(tmp_path):
    good = '{"text": "ok", "every": "day", "at": "08:00", "future": 1}'
    (tmp_path / "s.json").write_text(f'[{good}, {{"text": "x", "at": "99:99"}}, {{"text": "", "at": "08:00"}}, 7, {{"text": "y", "every": "week", "day": 9}}]', encoding="utf-8")
    assert [p.text for p in Schedules(tmp_path / "s.json").plans] == ["ok"]


# With Windows ------------------------------------------------------------------------------------


class _Key:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self.values

    def __exit__(self, *_):
        return False


class _Registry:
    HKEY_CURRENT_USER, REG_SZ = "HKCU", 1

    def __init__(self):
        self.keys = {startup.RUN: {}, startup.ALLOWED: {}}

    def OpenKey(self, _root, path):
        return _Key(self.keys[path])

    CreateKey = OpenKey

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        return key[name], 1

    def SetValueEx(self, key, name, _z, _kind, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        del key[name]


def test_starting_with_windows(monkeypatch):
    registry = _Registry()
    monkeypatch.setattr(startup, "_registry", lambda: registry)
    startup.keep_up_to_date()
    assert not startup.is_on(), "never switched on by itself"
    startup.switch(True)
    assert startup.is_on() and not startup.blocked() and registry.keys[startup.RUN]["SkyHover"].endswith(startup.QUIET)
    registry.keys[startup.ALLOWED]["SkyHover"] = b"\x03" + b"\0" * 11
    assert startup.blocked()
    startup.switch(False)
    startup.switch(False)
    assert not startup.is_on()


def test_starting_again_waits_for_this_copy(monkeypatch):
    started = []
    monkeypatch.setattr(startup.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    startup.start_again()
    cmd, kw = started[0]
    assert startup.after(cmd) == startup.os.getpid() and startup.QUIET in cmd and "skyhover.app" in cmd
    monkeypatch.setattr(startup.sys, "frozen", True, raising=False)
    startup.start_again()
    assert started[1][0][0] == startup.sys.executable and started[1][1]["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert startup.after(["x"]) == 0 == startup.after(["x", startup.AFTER]) == startup.after(["x", startup.AFTER, "y"])
    startup.wait_for(0)


# In the app ----------------------------------------------------------------------------------------


@pytest.fixture
def desk(app, ui, monkeypatch):  # noqa: F811
    """The app with jobs that only start when the test says so."""
    ui.routine.idle, ui.routine.locked = (lambda: 0.0), (lambda: False)
    ui.routine._next_timer.setInterval(1)
    ui.now = [NOW]
    ui.routine.plans.now = lambda: ui.now[0]
    ui.started, ui.background = [], []

    def _submit(text, **how):
        ui.started.append((text, how))
        ui.engine._running = True
        ui._on_activity("task", {"title": text})

    def _finish(ok=True, text="", asks=False):
        ui.engine._running = False
        ui._on_activity("end", {"ok": ok, "text": text, "asks": asks})

    monkeypatch.setattr(ui.engine, "submit_task", _submit)
    monkeypatch.setattr(ui.engine, "spawn_background_subagent", lambda text, **how: ui.background.append((text, how)))
    ui.finish = _finish
    return ui


def _texts(desk):
    return [t for t, _ in desk.started]


def test_a_second_request_waits_its_turn(app, desk):
    desk.submit("open the mail")
    desk.submit("write to Dana", by_voice=True, also=["right to Dana"])
    desk.submit("do this first: save the file")
    assert _texts(desk) == ["open the mail"] and [w.text for w in desk.routine.list.items] == ["save the file", "write to Dana"]
    assert desk.island.count_label.text() == "2 waiting"
    desk.finish()
    _until(app, lambda: len(desk.started) == 2)
    desk.finish()
    _until(app, lambda: len(desk.started) == 3)
    assert _texts(desk) == ["open the mail", "save the file", "write to Dana"]
    assert desk.started[2][1]["spoken"] and desk.started[2][1]["also"] == ("right to Dana",), "what helps to understand speech is kept"


def test_the_list_waits_after_a_problem_or_a_question(app, desk):
    desk.submit("open the mail")
    desk.submit("write to Dana")
    desk.finish(ok=False, text="It broke")
    app.processEvents()
    assert _texts(desk) == ["open the mail"] and desk.routine.held == "failed"
    desk.routine._offer_list()
    assert desk.island.confirming and "didn't finish" in desk.island.confirm_head.text()
    desk.island.decide(True)
    assert _texts(desk)[-1] == "write to Dana"
    desk.submit("and a third job")
    desk.finish(text="Which Dana?", asks=True)
    assert desk.routine.held == "question"
    desk.submit("Dana Smith")
    assert _texts(desk)[-1] == "Dana Smith", "the answer goes first"
    desk.finish()
    _until(app, lambda: _texts(desk)[-1] == "and a third job")


def test_changing_the_list_by_words(app, desk):
    desk.submit("open the mail")
    for text in ("job number a", "job number b", "job number c"):
        desk.submit(text)
    desk.submit("cancel the second one")
    desk.submit("cancel the fifth one")
    assert [w.text for w in desk.routine.list.items] == ["job number a", "job number c"]
    desk.submit("what's next?")
    assert "1: job number a" in desk.phone._chat[-1]["text"]
    desk.submit("clear the list")
    assert desk.routine.list.items == []


def test_words_about_a_list_are_a_request_when_there_is_none(desk):
    desk.submit("clear the list")
    assert _texts(desk) == ["clear the list"]


def test_after_a_restart_it_asks_before_going_on(app, desk):
    desk.routine.list.add("write to Dana")
    desk.routine.held = "restart"
    desk.routine._go_on()
    assert not desk.started
    desk.routine._offer_list()
    desk.island.decide(False)
    assert not desk.started and desk.routine.list.items
    desk.routine.go()
    assert _texts(desk) == ["write to Dana"]


def test_a_set_time_is_repeated_back_and_needs_a_yes(app, desk):
    desk.submit("every Friday at 4, make the weekly report")
    assert desk.island.confirm_head.text() == "Do this every Friday at 4:00 PM?" and desk.island.confirm_text.text() == "Make the weekly report"
    desk.island.decide(False)
    assert desk.routine.plans.plans == [] and not desk.started
    desk.submit("every Friday at 4, make the weekly report")
    desk.island.decide(True)
    assert [p.text for p in desk.routine.plans.plans] == ["Make the weekly report"]


def test_a_set_time_said_during_a_job_is_asked_about_later(app, desk):
    desk.submit("open the mail")
    desk.submit("every Friday at 4, make the weekly report")
    assert not desk.island.confirming and not desk.routine.plans.plans
    desk.finish()
    desk.routine._next_offer()
    assert desk.island.confirming


def _due(desk, **plan):
    desk.routine.plans.add(Plan(**({"text": "make the report", "every": "day", "at": "11:00"} | plan)))
    desk.now[0] = NOW.replace(hour=11)


def test_a_look_up_runs_in_the_background(desk):
    _due(desk, text="check the weather", mouse=False)
    desk.routine.tick()
    desk.routine.tick()
    assert desk.background == [("check the weather", {"kind": "scheduled"})] and not desk.started


def test_a_mouse_job_asks_someone_at_the_pc_only_once(desk):
    _due(desk)
    desk.routine.tick()
    assert desk.island.confirming and "It's time" in desk.island.confirm_head.text()
    desk.island.decide(False)
    desk.routine.tick()
    assert not desk.island.confirming and not desk.started, "it waits until they are away"
    desk.routine.idle = lambda: 500.0
    desk.routine.tick()
    assert "one minute" in desk.island.confirm_head.text()
    desk.island._confirm_left = 1
    desk.island._confirm_tick()
    assert desk.started[0][1]["alone"] is True, "nobody stopped it, and risky steps need a yes"
    desk.finish()
    desk.routine.tick()
    assert len(desk.started) == 1


def test_not_now_skips_this_time_only(desk):
    _due(desk)
    desk.routine.idle = lambda: 500.0
    desk.routine.tick()
    desk.island.decide(False)
    desk.routine.tick()
    assert not desk.started and not desk.island.confirming
    desk.now[0] += dt.timedelta(days=1)
    desk.routine.tick()
    assert desk.island.confirming


def test_a_missed_job_is_offered_once_to_someone_who_is_there(desk):
    _due(desk)
    desk.now[0] += dt.timedelta(days=6, hours=3)
    desk.routine.idle = lambda: 500.0
    desk.routine.tick()
    assert not desk.island.confirming, "nobody is there to ask"
    desk.routine.idle = lambda: 1.0
    desk.routine.tick()
    assert "I missed this" in desk.island.confirm_head.text()
    desk.island._confirm_left = 1
    desk.island._confirm_tick()
    desk.routine.tick()
    assert not desk.started and not desk.island.confirming, "no answer is a no here"


def test_schedules_never_interrupt(desk):
    _due(desk)
    desk.routine.idle = lambda: 500.0
    desk.routine.locked = lambda: True
    desk.routine.tick()
    assert not desk.island.confirming
    desk.routine.locked = lambda: False
    desk.submit("open the mail")
    desk.routine.tick()
    assert not desk.island.confirming


def test_the_daily_limit_stops_schedules_but_not_requests(desk):
    desk.settings.auto_limit = 1
    desk.engine.usage.add("watch", "m")
    _due(desk, mouse=False)
    desk.routine.tick()
    assert not desk.background and "limit" in desk.phone._chat[-1]["text"]
    desk.submit("open the mail")
    assert _texts(desk) == ["open the mail"]


def test_a_jobs_question_never_answers_ours(app, desk):
    """Allowing a step must not save a schedule that happened to be open."""
    desk.submit("every Friday at 4, make the weekly report")
    desk._on_approval("Delete the file", "risky", (__import__("asyncio").new_event_loop(), None))
    desk._pending_approval = None
    desk.island.decide(True)
    assert desk.routine.plans.plans == []


def test_typing_the_next_job_holds_the_keyboard(app, desk):
    desk.submit("open the mail")
    desk.open_ask()
    assert desk.island.state == "ask" and desk.engine.user_typing
    desk.island.input.setText("write to Dana")
    assert desk.island.rows[0].suggestion.title == "Do this after that"
    desk.island.run_selected()
    assert not desk.engine.user_typing and desk.island.state == "work" and len(desk.routine.list.items) == 1


def test_the_phone_adds_removes_and_switches(app, desk):
    phone, facts = desk.phone, {}
    phone.server.publish = lambda **f: facts.update(f)
    phone._on_command("ask", {"text": "open the mail"}, "Fold")
    phone._on_command("ask", {"text": "write to Dana"}, "Fold")
    assert [w["text"] for w in facts["waiting"]] == ["write to Dana"] and desk.routine.list.items[0].remote
    assert [c["text"] for c in phone._chat][-2:] == ["write to Dana", "Added to the list: write to Dana"]
    phone._on_command("unlist", {"id": facts["waiting"][0]["id"]}, "Fold")
    assert facts["waiting"] == []
    phone._on_command("power", {"on": True}, "Fold")
    assert facts["power"] and desk.engine.power and desk.island.power == "Power"
    phone._on_command("power", {"on": False}, "Fold")
    assert not desk.engine.power


def test_the_phone_can_start_it_again(app, desk, monkeypatch):
    again = threading.Event()
    monkeypatch.setattr(desk, "restart", again.set)
    desk.phone._on_command("restart", {}, "Fold")
    _until(app, again.is_set)


def test_enter_on_an_empty_line_never_removes_a_job(app, desk):
    desk.routine.list.add("write to Dana")
    desk.routine.held = "stopped"
    desk.open_ask()
    desk.island.run_selected()
    assert _texts(desk) == ["write to Dana"]


def test_stop_is_never_a_job(app, desk, monkeypatch):
    stopped = []
    monkeypatch.setattr(desk.engine, "stop", lambda why="": stopped.append(why))
    desk.submit("open the mail")
    desk.submit("Stop!")
    assert stopped and not desk.routine.list.items


def test_what_is_said_while_the_user_has_control_is_for_this_job(app, desk, monkeypatch):
    back = []
    monkeypatch.setattr(desk.engine, "give_back", lambda note="": back.append(note))
    desk.submit("open the mail")
    desk.engine.handover.take()
    desk.submit("then click save")
    assert back == ["then click save"] and not desk.routine.list.items


def test_no_text_is_cut_off_in_a_small_window(app, desk):
    from PySide6.QtWidgets import QLabel

    desk.engine.usage.add("watch", "claude-code:haiku", sent=3000)
    desk.routine.list.add("a job with a rather long description that needs more than one line in a window as small as this one is " * 2)
    for size in ((780, 520), (900, 590), (900, 660), (1400, 900)):
        desk.window.resize(*size)
        for page in desk.window.sections:
            desk.window.open(page)
            for _ in range(5):
                app.processEvents()
            labels = [n for n in desk.window.stack.currentWidget().findChildren(QLabel) if n.isVisible() and n.wordWrap()]
            cut = [n.text()[:60] for n in labels if n.height() < n.heightForWidth(n.width())]
            assert not cut, (size, page, cut)
    row = desk.window.today_row
    assert row.about.text().startswith("1 request")
