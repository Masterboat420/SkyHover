"""What SkyHover does without being asked right then: the job list, schedules, watching, power mode
and hearing its name. Connects those parts to the app, on the app's own thread."""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import correct, joblist, schedules, startup, tellme, usage, wake, watch
from .config import DATA_DIR, short_model
from .glance import glance, on_grid
from .joblist import JobList, Waiting
from .remote.touch import blocked_by_windows
from .schedules import Plan, Schedules
from .theme import MEDIUM, SOFT, Switch, font
from .voice import ContinuousVoiceListener
from .watch import Notes, Remark, Watch, idle_seconds
from .wording import closes_mic, say, yes_or_no

if TYPE_CHECKING:
    from .ui import SkyHoverUI

NEXT_AFTER_MS = 1300  # a moment to read how the last job ended
AWAY_S = 120.0  # nobody touched the PC for this long: the mouse is free
LATE_S = 3600.0  # a job that could not start within the hour is asked about instead
POWER_AWAY_S = 300.0


class Routine(QObject):
    _sig_remark = Signal(object)
    _sig_looked = Signal()
    _sig_problem = Signal(str)
    _sig_usage = Signal()
    _sig_heard = Signal(str)
    _sig_over = Signal(str)
    _sig_seen = Signal(object, object, int, str, object)  # wish, how it was asked, window, program, first look
    _sig_tell = Signal(object, str)
    _sig_wake_error = Signal(str)
    _sig_sample = Signal(object, str)

    def __init__(self, ui: "SkyHoverUI", now: Callable[[], dt.datetime] = dt.datetime.now) -> None:
        super().__init__(ui)
        self.ui = ui
        folder = ui.settings._path.parent if ui.settings._path else DATA_DIR
        self.list = JobList(folder / "joblist.json")
        self.plans = Schedules(folder / "schedules.json", now)
        self.held = "restart" if self.list.items else ""  # why the list does not go on by itself
        self._asked: set[tuple[int, str]] = set()  # schedule times that were already asked about
        self._starting: Plan | None = None
        self._offers: list[Plan] = []  # understood during a job, to be asked about after it
        self._remark: Remark | None = None
        self._power_since = 0.0
        self._power_looks = 0
        self._told_limit: dt.date | None = None
        self.idle: Callable[[], float] = idle_seconds
        self.locked: Callable[[], bool] = lambda: blocked_by_windows() == "locked"
        self.watch = Watch(
            self._look, self._sig_remark.emit, apps=lambda: ui.settings.watch_apps, private=lambda: ui.settings.cache_blocked_apps,
            own=lambda: ui.engine.exclude_hwnds, may_look=self._may_look, grid=lambda: on_grid(self._watcher(), ui.settings), notes=Notes(folder / "watch.json"),
            on_look=self._sig_looked.emit, on_problem=self._sig_problem.emit,
        )  # fmt: skip
        self.waker = ContinuousVoiceListener(silence_ms=700)
        self.eyes: Any = None  # reads a window for "tell me when"; made when first needed
        self.teller = tellme.Teller(self._sig_tell.emit, eyes=self)
        self._tell_end = False  # they want to hear when the running job is done
        self._waking = False  # the microphone for the name is being opened
        self._samples: list[str] = []
        self._teaching = False

        self._sig_remark.connect(self._on_remark)
        self._sig_looked.connect(self._on_looked)
        self._sig_problem.connect(lambda text: ui.engine._log("warn", f"Watch: {text}"))
        self._sig_usage.connect(self.show_usage)
        self._sig_seen.connect(self._on_seen)
        self._sig_tell.connect(self._on_tell)
        self._sig_heard.connect(self._on_heard)
        self._sig_over.connect(lambda text: self.ui._answers_yes(wake.called(text, self.ui.settings.wake_heard) or "") or self._on_heard(text))
        self._sig_wake_error.connect(self._on_wake_error)
        self._sig_sample.connect(self._on_sample)
        self.list.on_change = self._list_changed
        self.plans.on_change = self.show_plans
        ui.engine.usage.on_change = self._sig_usage.emit

        self._next_timer = self._timer(NEXT_AFTER_MS, self._go_on, once=True)
        self._clock = self._timer(10_000, self.tick)
        self._ears = self._timer(1000, self._sync_wake)
        self._rings_timer = self._timer(8000, self._rings_over, once=True)
        self._fill()
        self._connect()

    def _timer(self, ms: int, run: Callable[[], None], *, once: bool = False) -> QTimer:
        timer = QTimer(self)
        timer.setInterval(ms)
        timer.setSingleShot(once)
        timer.timeout.connect(run)
        return timer

    def start(self) -> None:
        """Called once the app is running."""
        self._clock.start()
        self._ears.start()
        self.sync_watch()
        threading.Thread(target=startup.keep_up_to_date, name="skyhover-startup", daemon=True).start()
        if self.list.items and self.ui.settings.setup_done:
            QTimer.singleShot(4000, self._offer_list)

    def close(self) -> None:
        for timer in (self._next_timer, self._clock, self._ears, self._rings_timer):
            timer.stop()
        self.list.on_change = self.plans.on_change = self.ui.engine.usage.on_change = lambda: None
        self.watch.stop()
        self.teller.close()
        self.waker.stop()

    @property
    def _free(self) -> bool:
        """Nothing else is going on in SkyHover."""
        i = self.ui.island
        return not (self.ui.engine.is_running or i.confirming or i.asking or i.watching or self.ui.engine.paused)

    # Settings ----------------------------------------------------------------------------------------

    def _fill(self) -> None:
        s, w = self.ui.settings, self.ui.window
        w.screen_combo.pick(s.ask_on_screen)
        w.watch_switch.setChecked(s.watch_on)
        w.watch_edit.setText(", ".join(s.watch_apps))
        for combo, first, current in ((w.watch_combo, "Same as the main model", s.watch_model), (w.power_combo, "The one for demanding jobs", s.power_model)):
            combo.clear()
            combo.addItem(first, "")
            for label, spec in s.model_presets:
                combo.addItem(label, spec)
            if not combo.pick(current):
                combo.addItem(current, current)
                combo.pick(current)
        if not w.power_time_combo.pick(s.power_minutes):
            w.power_time_combo.pick(30)
        if not w.limit_combo.pick(s.auto_limit):
            w.limit_combo.addItem(f"{s.auto_limit} requests", s.auto_limit)
            w.limit_combo.pick(s.auto_limit)
        w.wake_switch.setChecked(s.wake_word)
        self.show_list()
        self.show_plans()
        self.show_waits()
        self.show_usage()

    def _connect(self) -> None:
        ui, w = self.ui, self.ui.window
        w.screen_combo.currentIndexChanged.connect(lambda: ui._save(ask_on_screen=str(w.screen_combo.currentData())))
        w.start_switch.toggled.connect(self._on_start_switch)
        w.shown.connect(self._on_shown)
        w.go_list_btn.clicked.connect(self.go)
        w.add_plan_btn.clicked.connect(self._add_plan)
        w.plan_edit.returnPressed.connect(self._add_plan)
        w.watch_switch.toggled.connect(self.set_watch)
        w.watch_edit.editingFinished.connect(self._on_watch_apps)
        w.watch_add_btn.clicked.connect(self._add_front)
        w.watch_combo.currentIndexChanged.connect(lambda: ui._save(watch_model=str(w.watch_combo.currentData() or "")))
        w.power_combo.currentIndexChanged.connect(lambda: ui._save(power_model=str(w.power_combo.currentData() or "")))
        w.power_time_combo.currentIndexChanged.connect(lambda: ui._save(power_minutes=int(w.power_time_combo.currentData())))
        w.power_switch.toggled.connect(self.set_power)
        w.limit_combo.currentIndexChanged.connect(self._on_limit)
        w.clear_usage_btn.clicked.connect(ui.engine.usage.clear)
        w.wake_switch.toggled.connect(self._on_wake_switch)
        w.wake_teach_btn.clicked.connect(self.teach_name)
        ui.island.power_clicked.connect(lambda: self.set_power(not ui.engine.power))
        ui.island.remark_answered.connect(self._on_remark_answer)
        ui.rings.gone.connect(ui.island.go_home)

    def _on_shown(self) -> None:
        w = self.ui.window
        w.start_switch.blockSignals(True)
        w.start_switch.setChecked(startup.is_on() and not startup.blocked())
        w.start_switch.blockSignals(False)
        if startup.is_on() and startup.blocked():
            w.start_row.about.setText("Switched off in Windows. Switch it on in Task Manager, under Startup apps.")  # type: ignore[attr-defined]
        self.show_usage()

    def _on_start_switch(self, on: bool) -> None:
        about = self.ui.window.start_row.about  # type: ignore[attr-defined]
        try:
            startup.switch(on)
            about.setText("Opens quietly after you sign in, with the microphone off.")
        except OSError as exc:
            about.setText(f"Windows didn't allow that. {exc}")

    # What people say about all this -------------------------------------------------------------------

    def take(self, text: str, *, by_voice: bool, remote: bool, display: int, spoken: bool = False, also: Sequence[str] = (), careful: bool = False) -> bool:
        """Deal with a sentence that is about the list, a time or a mode. False: it is an ordinary request."""
        ui, busy = self.ui, self.ui.engine.is_running
        how: dict[str, Any] = {"by_voice": by_voice, "remote": remote, "display": display, "spoken": spoken or by_voice, "also": tuple(also), "careful": careful}
        if watch.this_program(text):
            self._add_front(tell=True)
            return True
        if (mode := watch.switch(text)) is not None:
            (self.set_power if mode[0] == "power" else self.set_watch)(mode[1])
            self._say(self._mode_text(*mode), aloud=by_voice)
            return True
        if self.teller.items and tellme.cancels(text):
            self.teller.clear()
            self.show_waits()
            self._say("OK, I stopped waiting for that.", aloud=by_voice)
            return True
        if (wait := tellme.parse(text)) is not None and self._wait_for(wait, {**how, "text": text}):
            return True
        if ui.engine.paused:
            return False  # they have control, so what they say now is for this job
        if busy and text.lower().strip(" .,!?") in ui.stop_words:
            ui.engine.stop("Stopped")
            return True
        wish = joblist.wish(text)
        if wish is not None and (busy or self.list.items):
            self._on_wish(wish, how)
            return True
        if wish is not None and wish.what == "first":
            ui.submit(wish.text, **how)
            return True
        if (plan := schedules.parse(text, self.plans.now())) is not None:
            self._offer_plan(plan)
            return True
        if busy:
            if correct.holds(text) and ui.engine.take_over():
                return True  # "wait": what comes next says how to go on
            about = correct.changes(text)
            if about and self.change(text, **how):
                return True
            if about is None and how["spoken"] and self._ask_which(text, how):
                return True
            self.add(text, **how)
            return True
        return False

    def change(self, text: str, *, goes_on: bool = False, remote: bool = False, spoken: bool = False, careful: bool = False, **_how: Any) -> bool:
        """These words are about the job that is running. False if it can't take them any more."""
        ui = self.ui
        if ui.island.choosing:
            return ui._take_answer(text)  # it was asking what is meant
        if not ui.engine.tell(text, goes_on=goes_on, spoken=spoken, careful=careful or remote):
            return False
        if ui._pending_approval is not None:
            ui.island.decide(False)  # not the step it was asking about
        self._say(f"Got it: {text if len(text) <= 60 else text[:59].rstrip() + '…'}")
        return True

    def _ask_which(self, text: str, how: dict[str, Any]) -> bool:
        """It is not clear whether this is about the running job, so ask. Without an answer it waits its turn."""
        ui = self.ui
        if ui.island.confirming:
            return False

        def _answer(yes: bool) -> None:
            if not yes:
                self.add(text, **how)
            elif not self.change(text, **how):  # the job has ended in the meantime
                ui.begin_job(text, remote=how["remote"], display=how["display"], spoken=how["spoken"], also=how["also"], careful=how["careful"]) if self._free else self.add(text, first=True, **how)

        ui._ask("Is this about what I'm doing now?", f"\u201c{text}\u201d", "I'm still working on the job before", "Yes, this job", "No, do it after", _answer)
        return True

    def join(self, text: str, *, remote: bool = False, careful: bool = False, first: Callable[[], None] = lambda: None) -> bool:
        """The user went on speaking right after a request. True if this was the rest of it. `first` runs before it is told."""
        ui, busy = self.ui, self.ui.engine.is_running
        put = ui.last_put
        if (
            len(text.split()) < 2 or not busy or ui.engine.paused or ui.island.confirming or put is None
            or closes_mic(text) or correct.holds(text) or correct.changes(text) or not correct.goes_on(text)
            or joblist.wish(text) is not None or schedules.parse(text, self.plans.now()) is not None
        ):  # fmt: skip
            return False
        first()
        if put != "job":
            whole = self.list.extend(int(put), text)
            if whole is None:
                return False
            self._say(f"In the list: {whole.text if len(whole.text) <= 60 else whole.text[:59].rstrip() + '…'}")
            return True
        return self.change(text, goes_on=True, remote=remote, spoken=True, careful=careful)

    def _say(self, text: str, *, aloud: bool = False, ok: bool = True) -> None:
        """A short word back, wherever the user is looking."""
        ui = self.ui
        if ui.island.running:
            ui.island.set_step(text, record=False)
        else:
            ui.island.show_result(ok, text)
        ui.phone.note(text, bad=not ok)
        if ui.settings.eyes_free or (aloud and ui.settings.speak_answers):
            ui.speaker.speak(text)

    # Tell me when ---------------------------------------------------------------------------------------

    def init_thread(self) -> None:
        self._eyes().init_thread()

    def _eyes(self) -> Any:
        if self.eyes is None:
            self.eyes = tellme.Windows(lambda: self.ui.settings.cache_blocked_apps)
        return self.eyes

    def look(self, hwnd: int, *, read: bool = True) -> tellme.Look:
        """For the teller, on its thread."""
        if self.locked():
            return tellme.Look(seen=False)
        return self._eyes().look(hwnd, read=read)

    def _wait_for(self, wish: tellme.Wish, how: dict[str, Any]) -> bool:
        if wish.kind == "you":
            self._tell_end = self.ui.engine.is_running
            self._say("OK, I'll tell you." if self._tell_end else "I'm not working on anything right now.", aloud=how["by_voice"])
            return True
        if wish.kind == "download":
            self._keep_waiting(wish, how, 0, "", None)
            return True
        ui = self.ui

        def _work() -> None:
            hwnd, app, look = 0, "", None
            try:
                eyes = self._eyes()
                eyes.init_thread()
                if wish.kind == "closes":
                    hwnd, app = eyes.find(wish.words, ui.engine.exclude_hwnds)
                else:
                    from .teach import program_name
                    from .uia import process_of

                    hwnd, app, _title = ui.engine.window_meant(how["display"])
                    app = program_name(app, process_of(hwnd)) if hwnd else app
                look = eyes.look(hwnd, read=wish.kind != "closes") if hwnd else None
            except Exception as exc:
                ui.engine._log("warn", f"Tell me when: {exc}")
            self._sig_seen.emit(wish, how, hwnd, app, look)

        threading.Thread(target=_work, name="skyhover-tell-me-look", daemon=True).start()
        return True

    def _on_seen(self, wish: tellme.Wish, how: dict[str, Any], hwnd: int, app: str, look: tellme.Look | None) -> None:
        """The first look at what they mean."""
        there = look is not None and look.there
        if (wish.kind == "closes" and not there) or (not wish.sure and not (there and look.busy)):
            self._as_request(how)  # not something on this PC after all, so a question like any other
        elif not there or not look.seen:
            self._say(f"I can't read {app or 'that window'}, so I can't wait for it.", aloud=how["by_voice"], ok=False)
        elif wish.kind == "text" and look.has(wish.words):
            self._say(f"It already shows \u201c{wish.words}\u201d.", aloud=how["by_voice"])
        elif wish.kind == "done" and not look.busy:
            change = tellme.Wish("change", "something changes there")
            self.ui._ask(
                f"I can't see any progress in {app or 'that window'}", "Shall I tell you when something changes in that window?", "I look on this PC, without AI", "Yes", "No",
                lambda yes: self._keep_waiting(change, how, hwnd, app, look) if yes else self.ui.island.clear_result(),
            )  # fmt: skip
        else:
            self._keep_waiting(wish, how, hwnd, app, look)

    def _as_request(self, how: dict[str, Any]) -> None:
        more = {k: how[k] for k in ("remote", "display", "spoken", "also", "careful")}
        if self.ui.engine.is_running:
            self.add(how["text"], by_voice=how["by_voice"], **more)
        else:
            self.ui.begin_job(how["text"], **more)

    def _keep_waiting(self, wish: tellme.Wish, how: dict[str, Any], hwnd: int, app: str, look: tellme.Look | None) -> None:
        item = self.teller.add(wish, hwnd=hwnd, place=app, remote=how["remote"], first=look)
        if item is None:
            self._say(f"I'm already waiting for {tellme.MOST} things. Say \u201cstop waiting for that\u201d first.", aloud=how["by_voice"], ok=False)
            return
        self.show_waits()
        keep = " Keep that window in view, so that I can see it." if look is not None and look.picture else ""
        self._say(f"OK. I'll tell you when {wish.what}.{keep}", aloud=how["by_voice"])

    def _on_tell(self, item: tellme.Item, text: str) -> None:
        ui = self.ui
        self.show_waits()
        ui.engine._log("info", f"Tell me when: {text}", private="Tell me when: told")
        if not ui.island.isVisible():
            ui.island.show()
        self._say(text)
        if ui.tray is not None:
            ui.tray.showMessage("SkyHover", text)
        if item.remote and ui.phone.server.listening:
            ui.phone.say(text)
        elif ui.settings.speak_answers and not ui.settings.eyes_free:  # with guidance it was read already
            ui.speaker.speak(text)

    def show_waits(self) -> None:
        w, items = self.ui.window, self.teller.items
        self._empty(w.waits_box)
        for item in items:
            remove = self._small("Remove", f"Stop waiting: {item.about()}", lambda i=item.id: (self.teller.remove(i), self.show_waits()) and None)
            w.waits_box.addWidget(self._line(item.about(), "Asked for on your phone" if item.remote else "", remove))
        w.waits_card.setVisible(bool(items))
        w.waits_note.setVisible(not items)

    # The job list ----------------------------------------------------------------------------------------

    def add(self, text: str, *, first: bool = False, by_voice: bool = False, remote: bool = False, display: int = 0, spoken: bool = False, also: Sequence[str] = (), careful: bool = False) -> None:
        if self.list.add(text, first=first, remote=remote, display=display, spoken=spoken, also=also, careful=careful) is None:
            self._say(f"The list is full. It holds {joblist.MOST} jobs.", aloud=by_voice, ok=False)
            return
        self.ui.last_put = next(w.id for w in (self.list.items if first else reversed(self.list.items)))
        short = text if len(text) <= 60 else text[:59].rstrip() + "…"
        self._say(f"{'Next' if first else 'Added to the list'}: {short}", aloud=by_voice)
        if self._free and not self.held:
            self._next_timer.start()

    def _on_wish(self, wish: joblist.Wish, how: dict[str, Any]) -> None:
        items, by_voice = self.list.items, how["by_voice"]
        if wish.what in ("add", "first"):
            self.add(wish.text, first=wish.what == "first", **how)
        elif wish.what == "remove":
            if not items or wish.place >= len(items):
                self._say("There is no such job in the list.", aloud=by_voice, ok=False)
            else:
                gone = self.list.remove(items[wish.place].id)
                self._say(f"Removed: {gone.text if gone else ''}"[:90], aloud=by_voice)
        elif wish.what == "clear":
            self.list.clear()
            self._say("The list is empty now.", aloud=by_voice)
        elif wish.what == "read":
            text = ". ".join(f"{n}: {w.text}" for n, w in enumerate(items, 1)) or "Nothing is waiting."
            self._say(text, aloud=True)
        elif wish.what == "go":
            self.go()

    def go(self) -> None:
        """The user wants the list to go on."""
        self.held = ""
        self.show_list()
        self._go_on()

    def over(self, data: dict, *, stopped: bool) -> None:
        """A job has ended. The next one starts by itself only if this one went well."""
        self.show_list()
        if self._tell_end:
            self._tell_end = False
            if not stopped and not data.get("text"):  # with something to say, it is read anyway
                lang = self.ui.engine.speaker_language
                (self.ui.phone.say if self.ui._remote and self.ui.phone.server.listening else self.ui.speaker.speak)(say("done", lang))
        if self._offers:
            QTimer.singleShot(1000, self._next_offer)
        if not self.list.items:
            self.held = ""
            return
        if data.get("ok") and not data.get("asks"):
            self.held = ""
            self._next_timer.start()
        elif data.get("asks"):
            self.held = "question"  # the answer comes first
        elif stopped:
            self.held = "stopped"
        else:
            self.held = "failed"
            QTimer.singleShot(2500, self._offer_list)
        self.show_list()

    def _go_on(self) -> None:
        if self.held or not self.list.items:
            return
        if not self._free or self.locked():
            self._next_timer.start()
            return
        job = self.list.next()
        if job is not None:
            self.ui.begin_job(job.text, remote=job.remote, display=job.display, spoken=job.spoken, also=job.also, careful=job.careful)

    def _offer_list(self) -> None:
        if not self.held or not self.list.items or not self._free:
            return
        n = len(self.list.items)
        jobs = f"{n} job{'s are' if n > 1 else ' is'} waiting. Next: {self.list.items[0].text[:120]}"
        title = "That one didn't finish. Go on with the list?" if self.held == "failed" else "Go on with the list?"
        self.ui._ask(title, jobs, "From before SkyHover was closed" if self.held == "restart" else "The list is waiting", "Go on", "Not now", lambda yes: self.go() if yes else self.ui.island.clear_result())

    def _list_changed(self) -> None:
        self.ui.island.set_waiting(len(self.list.items))
        self.show_list()
        self.ui.phone.show_routine()

    @staticmethod
    def _empty(box: QVBoxLayout) -> None:
        while item := box.takeAt(0):
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    @staticmethod
    def _line(title: str, about: str, *controls: QWidget) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 9, 0, 9)
        line.setSpacing(9)
        words = QVBoxLayout()
        words.setSpacing(2)
        name = QLabel(title)
        name.setFont(font(14.5, MEDIUM))
        name.setWordWrap(True)
        name.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(name)
        if about:
            from .settings_window import note

            small = note(about)
            small.setTextFormat(Qt.TextFormat.PlainText)
            words.addWidget(small)
        line.addLayout(words, 1)
        for control in controls:
            line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    @staticmethod
    def _small(text: str, name: str, run: Callable[[], None]) -> QWidget:
        from .settings_window import button

        b = button(text)
        b.setAccessibleName(name)
        b.clicked.connect(lambda _c=False: QTimer.singleShot(0, run))  # the row goes away with its button
        return b

    def show_list(self) -> None:
        w, items = self.ui.window, self.list.items
        self._empty(w.waiting_box)
        for n, job in enumerate(items):
            up = self._small("Up", f"Move up: {job.text}", lambda i=job.id: self.list.move(i, -1))
            up.setEnabled(n > 0)
            remove = self._small("Remove", f"Remove: {job.text}", lambda i=job.id: self.list.remove(i) and None)
            w.waiting_box.addWidget(self._line(f"{n + 1}.  {job.text}", "Asked for on your phone" if job.remote else "", up, remove))
        w.waiting_card.setVisible(bool(items))
        w.waiting_note.setVisible(not items)
        w.go_list_btn.setVisible(bool(items and self.held))

    # At a set time --------------------------------------------------------------------------------------------

    def _offer_plan(self, plan: Plan) -> None:
        """Say what was understood, the time above all, and keep it only after a yes."""
        if not self._free:  # one question at a time, and a job may have its own
            self._offers.append(plan)
            self._say(f"For later: {plan.words()}. I'll check that with you after this job.", aloud=self.ui._by_voice)
            return
        kind = "When it's time, it asks if you are using the PC." if plan.mouse else "It looks this up in the background."

        def _answer(yes: bool) -> None:
            if yes:
                self.plans.add(plan)
                self._say(f"Saved. I'll do it {plan.words()}.", aloud=self.ui._by_voice)
            else:
                self._say("OK, I didn't save it.")
            if self._offers:
                QTimer.singleShot(1500, self._next_offer)

        self.ui._ask(f"Do this {plan.words()}?", plan.text, kind, "Yes, save it", "No", _answer)

    def _next_offer(self) -> None:
        if self._offers and self._free:
            self._offer_plan(self._offers.pop(0))
        elif self._offers:
            QTimer.singleShot(1500, self._next_offer)

    def _add_plan(self) -> None:
        w = self.ui.window
        about = w.plan_row.about  # type: ignore[attr-defined]
        plan = schedules.parse(w.plan_edit.text(), self.plans.now())
        if plan is None:
            about.setText("I need a time and a job, for example: every Friday at 4, make the weekly report")
            return
        self.plans.add(plan)
        w.plan_edit.clear()
        about.setText(f"Added: {plan.words()}.")

    def show_plans(self) -> None:
        w = self.ui.window
        self._empty(w.plans_box)
        now = self.plans.now()
        for plan in self.plans.plans:
            on = Switch(name=f"Use: {plan.text}")
            on.setChecked(plan.on)
            on.toggled.connect(lambda yes, i=plan.id: QTimer.singleShot(0, lambda: self.plans.switch(i, yes)))
            remove = self._small("Remove", f"Remove: {plan.text}", lambda i=plan.id: self.plans.remove(i))
            following = plan.next(now)
            when = plan.words()
            about = f"{when[:1].upper()}{when[1:]}" + ("" if plan.mouse else ", in the background") + (f". Next: {_soon(following, now)}" if plan.on and following and plan.every != "once" else "")
            w.plans_box.addWidget(self._line(plan.text, about, on, remove))
        w.plans_card.setVisible(bool(self.plans.plans))
        self.ui.phone.show_routine()

    def tick(self) -> None:
        """Every few seconds: is something due, and should power mode end?"""
        self._mind_power()
        for plan, when in self.plans.due():
            if self._limit_reached():
                self.plans.handled(plan, when)
                self._say(f"I skipped \u201c{plan.text}\u201d, because today's limit for what I do by myself is reached.", ok=False)
            elif not plan.mouse:
                self.plans.handled(plan, when)
                self.ui.engine._log("info", "A scheduled look-up starts")
                self.ui.engine.spawn_background_subagent(plan.text, kind="scheduled")
            elif self._mouse_job(plan, when):
                return  # one at a time

    def _mouse_job(self, plan: Plan, when: dt.datetime) -> bool:
        if self._starting is not None or not self._free or self.locked():
            return False
        late = (self.plans.now() - when).total_seconds()
        away = self.idle() >= AWAY_S and not self.ui.phone.server.in_control
        key = (plan.id, when.isoformat())
        if late > LATE_S:
            if away:
                return False  # ask when somebody is back, and only once however often it was missed
            self.plans.handled(plan, when)
            self._ask_start(plan, f"I missed this: {when.strftime('%A')} at {schedules.clock(when.time())}", "Do it now", "Skip it", silence=False)
            return True
        if away:
            self.plans.handled(plan, when)
            self._ask_start(plan, "I start in one minute", "Start now", "Not now", silence=True)
            return True
        if key not in self._asked:  # they are here, so ask once; without an answer it waits until they are away
            self._asked.add(key)
            self._ask_start(plan, "It's time for this. I need the mouse and keyboard.", "Start now", "Wait until I'm away", silence=False, handle=when)
            return True
        return False

    def _ask_start(self, plan: Plan, title: str, yes: str, no: str, *, silence: bool, handle: dt.datetime | None = None) -> None:
        self._starting = plan

        def _answer(go: bool) -> None:
            self._starting = None
            if go:
                if handle is not None:
                    self.plans.handled(plan, handle)
                self.ui.begin_job(plan.text, alone=True)
            else:
                self.ui.island.clear_result()

        self.ui._ask(title, plan.text, "Scheduled " + plan.words(), yes, no, _answer, seconds=60, silence=silence)

    # Usage ---------------------------------------------------------------------------------------------------------

    def _limit_reached(self) -> bool:
        return self.ui.engine.usage.left_today(self.ui.settings.auto_limit) <= 0

    def _on_limit(self) -> None:
        self.ui._save(auto_limit=int(self.ui.window.limit_combo.currentData()))
        self._told_limit = None
        self.show_usage()

    def show_usage(self) -> None:
        w, log, limit = self.ui.window, self.ui.engine.usage, self.ui.settings.auto_limit
        w.today_row.about.setText(usage.describe(log.total(1)))  # type: ignore[attr-defined]
        w.week_row.about.setText(usage.describe(log.total(7)))  # type: ignore[attr-defined]
        used = log.total(1, usage.BY_ITSELF).requests
        w.limit_row.about.setText(  # type: ignore[attr-defined]
            "For watching, power mode and scheduled jobs. What you ask for always runs." + (f" Used today: {used}." if used else "")
        )
        w.limit_row.about.setStyleSheet(f"color: {SOFT if not limit or used < limit else '#a85a00'};")  # type: ignore[attr-defined]
        if not w.isVisible() and w.usage_box.count():
            return  # filled again when the window opens
        self._empty(w.usage_box)
        for kind, model, count in log.rows(7)[:12]:
            w.usage_box.addWidget(self._line(f"{usage.KINDS.get(kind, kind)}, {short_model(model)}", usage.describe(count)))
        w.usage_card.setVisible(w.usage_box.count() > 0)

    # Watching ----------------------------------------------------------------------------------------------------------

    def set_watch(self, on: bool) -> None:
        self.ui._save(watch_on=on)
        self._show_switch(self.ui.window.watch_switch, on)
        self.sync_watch()
        if on and not self.ui.settings.watch_apps:
            self.ui._open_settings("Watch")

    @staticmethod
    def _show_switch(switch: Switch, on: bool) -> None:
        switch.blockSignals(True)
        switch.setChecked(on)
        switch.blockSignals(False)

    def sync_watch(self) -> None:
        s = self.ui.settings
        if s.watch_apps and s.setup_done and (s.watch_on or self.ui.engine.power):
            self.watch.start()
        else:
            self.watch.stop()

    def _on_watch_apps(self) -> None:
        apps = [a.strip() for a in self.ui.window.watch_edit.text().split(",") if a.strip()][:20]
        if apps != self.ui.settings.watch_apps:
            self.ui._save(watch_apps=apps)
            self.sync_watch()

    def _add_front(self, _checked: bool = False, *, tell: bool = False) -> None:
        """The program in front joins the ones that are watched."""
        from .teach import program_name

        found = watch.WindowsReader().active_window(self.ui.engine.exclude_hwnds)
        app = watch.plain_app(found[1]) if found else ""
        if not app or watch.is_blocked(found[1] if found else "", "", self.ui.settings.cache_blocked_apps):
            self._say("I can't watch this program.", ok=False) if tell else None
            return
        apps = self.ui.settings.watch_apps
        if app not in map(watch.plain_app, apps):
            self.ui._save(watch_apps=[*apps, app])
            self.ui.window.watch_edit.setText(", ".join(self.ui.settings.watch_apps))
        if tell:
            self.set_watch(True)
            name = program_name(found[1], 0) if found else app
            self._say(f"I'm keeping an eye on {name or app}. I'll only speak up about clear mistakes.", aloud=self.ui._by_voice)
        self.sync_watch()

    def _may_look(self) -> bool:
        """Asked on the watching thread before each look."""
        i = self.ui.island
        if self.ui.engine.is_running or i.confirming or i.asking or i.remark or self.ui.rings.marks:
            return False
        if self._limit_reached():
            today = self.plans.now().date()
            if self._told_limit != today:
                self._told_limit = today
                self._sig_problem.emit("today's limit is reached, so it rests until tomorrow")
            return False
        return not self.locked()

    def _watcher(self) -> str:
        """The model that watches now."""
        s = self.ui.settings
        return (s.power_model or s.hard_model or s.provider) if self.ui.engine.power else (s.watch_model or s.provider)

    async def _look(self, text: str, frame, again: bool) -> str:
        s, spec = self.ui.settings, self._watcher()
        with usage.counted_as(self.ui.engine.usage, "watch"):
            return await glance(spec, s, watch.GRID_SYSTEM if on_grid(spec, s) else watch.SYSTEM, text, frame)

    def _on_looked(self) -> None:
        if self.ui.engine.power:
            self._power_looks += 1
            self._show_power()

    def _on_remark(self, remark: Remark) -> None:
        ui = self.ui
        if ui.engine.is_running or ui.island.confirming or not self.watch.running:
            return
        self._remark = remark
        text = remark.what if remark.what[-1:] in ".!?" else remark.what + "."
        ui.island.show_remark(text, place=remark.place is not None)
        ui.engine._log("info", f"Watch: {remark.what}", private="Watch: a remark was shown")
        ui.phone.note(f"Something looks off. {text}")
        if ui.settings.eyes_free:
            ui.speaker.speak(f"Something looks off. {text}")

    def _on_remark_answer(self, what: str) -> None:
        ui, remark = self.ui, self._remark
        if remark is None:
            return
        if what == "show":
            if remark.place is not None:
                ui.rings.show_marks([remark.place], remark.hwnd)
                ui.island.make_room(ui.rings.places)
                self._rings_timer.start()
            return
        self._rings_over()
        self._remark = None
        if what == "wrong":
            self.watch.notes.wrong(remark.app, remark.what)
        elif what == "fix":
            self.watch.notes.right()
            how = f" {remark.fix}" if remark.fix else ""
            ui.begin_job(f"Fix this mistake in {remark.title or remark.app}: {remark.what}{'' if remark.what.endswith('.') else '.'}{how}")

    def _rings_over(self) -> None:
        self._rings_timer.stop()
        if not self.ui.island.confirming:
            self.ui.rings.clear()
            self.ui.island.go_home()

    # Power mode --------------------------------------------------------------------------------------------------------------

    def set_power(self, on: bool) -> None:
        ui = self.ui
        if on and self._limit_reached():
            self._say("Today's limit for what I do by myself is reached. You can raise it in Settings > Usage.", ok=False)
            on = False
        self._show_switch(ui.window.power_switch, on)
        if on == ui.engine.power:
            return
        ui.engine.power = self.watch.power = on
        self._power_since, self._power_looks = time.monotonic(), 0
        self.sync_watch()
        self._show_power()
        if on:
            ui.engine.warm_up_provider()
        ui.phone.show_routine()

    def _show_power(self) -> None:
        n = self._power_looks
        self.ui.island.set_power("" if not self.ui.engine.power else "Power" if not n else f"Power, {n} look{'s' if n != 1 else ''}")

    def _mind_power(self) -> None:
        ui = self.ui
        if not ui.engine.power:
            return
        why = (
            "the time is up" if time.monotonic() - self._power_since >= ui.settings.power_minutes * 60
            else "today's limit is reached" if self._limit_reached()
            else "you stepped away" if not ui.engine.is_running and self.idle() >= POWER_AWAY_S
            else ""
        )  # fmt: skip
        if why:
            self.set_power(False)
            self._say(f"Power mode is off: {why}.")

    @staticmethod
    def _mode_text(which: str, on: bool) -> str:
        return f"{'Power mode' if which == 'power' else 'Watching'} is {'on' if on else 'off'}."

    # Its name -------------------------------------------------------------------------------------------------------------------

    def _on_wake_switch(self, on: bool) -> None:
        self.ui._save(wake_word=on)
        self.ui.window.wake_row.about.setText(  # type: ignore[attr-defined]
            "Say \u201cSkyHover\u201d and then what you want. It listens on this PC all the time, and sends nothing until it hears its name."
        )
        self._sync_wake()

    def _sync_wake(self) -> None:
        """Listen for the name whenever the microphone is not used for something else."""
        ui = self.ui
        wants = (
            ui.settings.wake_word and ui.settings.setup_done and ui.speech_ready and not self._teaching
            and not (ui.listener.is_running or ui.voice.is_recording or ui._mic_opening)
        )  # fmt: skip
        if wants and not self.waker.is_running and not self._waking:
            self._waking = True

            def _open() -> None:
                try:
                    self.waker.start(
                        device_name=ui.settings.mic_device, silence_ms=700,
                        on_transcript=self._sig_heard.emit, on_error=self._sig_wake_error.emit, on_cut_in=ui.speaker.stop, on_over=self._sig_over.emit,
                        cut_if=lambda text: wake.called(text, ui.settings.wake_heard) is not None,
                    )  # fmt: skip
                except Exception as exc:
                    self._sig_wake_error.emit(str(exc))
                finally:
                    self._waking = False

            threading.Thread(target=_open, name="skyhover-wake", daemon=True).start()
        elif not wants and self.waker.is_running:
            self.waker.stop()
        ui.island.set_ears(self.waker.is_running and wants)

    def _on_wake_error(self, text: str) -> None:
        self.ui.engine._log("warn", f"Wake word: {text}")
        self.ui.window.wake_row.about.setText(f"The microphone isn't working. {text}"[:200])  # type: ignore[attr-defined]
        self.waker.stop()

    def _on_heard(self, text: str) -> None:
        """Something was said nearby. Unless it began with the name, it is forgotten here."""
        ui = self.ui
        if not ui.settings.wake_word or ui.listener.is_running or ui.voice.is_recording:
            return
        rest = wake.called(text, ui.settings.wake_heard)
        if rest is None:
            return
        words = rest.split()
        if ui.island.confirming and words and (ui.island.choosing or yes_or_no(rest, ui.engine.speaker_language) is not None):
            ui._take_answer(rest)
        elif ui.engine.is_running and rest.lower() in ui.stop_words:
            ui.engine.stop("Stopped by voice")
        else:  # from here on they can go on talking, without the name each time
            self.waker.stop()
            ui.keep_listening(after=time.monotonic() - 0.7 if len(words) >= 2 else None)
            if len(words) >= 2:
                ui.submit(rest, by_voice=True, careful=True)

    def teach_name(self) -> None:
        """Hear the name three times the way this user says it, and keep how it was written down."""
        ui, about = self.ui, self.ui.window.wake_row.about  # type: ignore[attr-defined]
        if self._teaching or not ui.speech_ready or ui.listener.is_running or ui.voice.is_recording:
            about.setText("The microphone or the speech model is busy. Try again in a moment.")
            return
        self._teaching, self._samples = True, []
        self.waker.stop()
        self._next_sample()

    def _next_sample(self) -> None:
        ui, n = self.ui, len(self._samples) + 1
        ui.window.wake_row.about.setText(f"Say \u201cSkyHover\u201d now, as you would call it ({n} of 3)…")  # type: ignore[attr-defined]
        ui.speaker.tone("listen")

        def _record() -> None:
            try:
                ui.voice.start(device_name=ui.settings.mic_device)
                time.sleep(2.4)
                pcm, rate, _frames, _peak, _name = ui.voice.stop_and_get_pcm()
                self._sig_sample.emit(ui.voice.transcribe(pcm, sample_rate=rate), "")
            except Exception as exc:
                self._sig_sample.emit(None, str(exc))

        threading.Thread(target=_record, name="skyhover-wake-sample", daemon=True).start()

    def _on_sample(self, heard: object, problem: str) -> None:
        ui, about = self.ui, self.ui.window.wake_row.about  # type: ignore[attr-defined]
        if problem:
            self._teaching = False
            about.setText(f"The microphone isn't working. {problem}"[:200])
            return
        self._samples.append(str(heard or "").strip())
        if len(self._samples) < 3:
            self._next_sample()
            return
        self._teaching = False
        good = [t for t in self._samples if wake.usable(t)]
        if len(good) < 2:
            about.setText("I couldn't hear that well enough. Try again a little closer to the microphone.")
            return
        known = {wake.flat(t) for t in ui.settings.wake_heard}
        ui._save(wake_heard=[*ui.settings.wake_heard, *(t for t in good if wake.flat(t) not in known)][-12:])
        about.setText("Got it. I'll listen for " + ", ".join(f"\u201c{t.strip(' .,!?')}\u201d" for t in dict.fromkeys(good)) + ".")


def _soon(when: dt.datetime, now: dt.datetime) -> str:
    days = (when.date() - now.date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else when.strftime("%A") if days < 7 else f"{when.strftime('%B')} {when.day}"
    return f"{day} at {schedules.clock(when.time())}"
