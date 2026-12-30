"""Phone control: connects the phone page to the app, on the app's own thread."""

from __future__ import annotations

import ctypes
import sys
import threading
import webbrowser
from collections.abc import Callable
from ctypes import wintypes
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from .config import DATA_DIR
from .correct import holds
from .remote import PhoneServer, tailscale
from .remote.devices import CODE_LASTS_S, Devices
from .screen_cache import WindowsReader, is_blocked
from .theme import SOFT, font
from .voice import Ears
from .wording import end_message, shorten

if TYPE_CHECKING:
    from .ui import SkyHoverUI

CHAT_KEPT = 30


def qr_pixmap(text: str, size: int) -> QPixmap:
    import segno

    rows = [bytes(row) for row in segno.make(text, error="m").matrix]
    n = len(rows) + 8  # with the white margin that cameras need
    image = QImage(n, n, QImage.Format.Format_RGB32)
    image.fill(0xFFFFFFFF)
    for y, row in enumerate(rows, 4):
        for x, dark in enumerate(row, 4):
            if dark:
                image.setPixel(x, y, 0xFF0E2A48)
    return QPixmap.fromImage(image).scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)


def private_windows(blocked: list[str]) -> list[tuple[int, int, int, int]]:
    """Where a password program is in front, to be covered in the picture."""
    if sys.platform != "win32":
        return []
    try:
        found = WindowsReader().active_window([])
        if found is None or not is_blocked(found[1], "", blocked):
            return []
        rect = wintypes.RECT()
        ctypes.WinDLL("user32").GetWindowRect(wintypes.HWND(found[0]), ctypes.byref(rect))
        return [(rect.left, rect.top, rect.right, rect.bottom)]
    except Exception:
        return []


class PhoneLink(QObject):
    _sig_command = Signal(str, object, str)
    _sig_pair = Signal(str, str, object)
    _sig_change = Signal()
    _sig_ready = Signal(str, str, str)  # address, problem, link

    def __init__(self, ui: "SkyHoverUI", network: Any = tailscale) -> None:
        super().__init__(ui)
        self.ui, self._network = ui, network
        folder = ui.settings._path.parent if ui.settings._path else DATA_DIR
        self.devices = Devices(folder / "phones.json")
        self.server = PhoneServer(
            self.devices,
            on_command=self._command,
            on_pair=self._sig_pair.emit,
            on_change=self._sig_change.emit,
            hear=lambda sound: ui.voice.transcribe(sound, 16000),
            ears=Ears,
            hidden_windows=lambda: private_windows(ui.settings.cache_blocked_apps),
            may_touch=lambda: ui.settings.phone_touch,
        )
        self.address = ""
        self._fix_link = ""
        self._chat: list[dict[str, str]] = []
        self._questions = 0
        self._saying = 0  # raised to silence what came before
        self._question: dict | None = None
        self._sig_command.connect(self._on_command)
        self._sig_pair.connect(self._on_pair)
        self._sig_change.connect(self.refresh)
        self._sig_ready.connect(self._on_ready)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self._code_timer = QTimer(self)
        self._code_timer.setSingleShot(True)
        self._code_timer.timeout.connect(self.hide_code)
        w = ui.window
        w.phone_switch.setChecked(ui.settings.phone_control)
        w.phone_touch_switch.setChecked(ui.settings.phone_touch)
        w.new_app_combo.pick(ui.settings.ask_new_app)
        w.phone_switch.toggled.connect(self._on_switch)
        w.phone_touch_switch.toggled.connect(self._on_touch_switch)
        w.new_app_combo.currentIndexChanged.connect(lambda: ui._save(ask_new_app=str(w.new_app_combo.currentData())))
        w.add_phone_btn.clicked.connect(self.show_code)
        w.phone_link_btn.clicked.connect(self._on_fix)
        self.server.publish(running=False, paused=False, question=None, chat=[], blocked="", waiting=[], held=False, power=False)
        self.refresh()

    # On and off --------------------------------------------------------------------------------

    def start(self) -> None:
        """Called once the app is running, if phone control was left on."""
        if self.ui.settings.phone_control:
            self._connect()

    def _on_switch(self, on: bool) -> None:
        self.ui._save(phone_control=on)
        if on:
            self._connect()
        else:
            self.close()
            self._say_status("")
        self.refresh()

    def _on_touch_switch(self, on: bool) -> None:
        self.ui._save(phone_touch=on)
        self.server.publish(may_touch=on)
        if not on:
            self.server.end_touch()

    def _connect(self) -> None:
        port = self.server.start()
        self._say_status("Connecting through Tailscale…")
        self.ui.window.phone_link_btn.setVisible(False)

        def _work() -> None:
            try:
                address, _port = self._network.serve(port)
                self._sig_ready.emit(address, "", "")
            except tailscale.TailscaleError as exc:
                self._sig_ready.emit("", str(exc), exc.link)
            except Exception as exc:
                self._sig_ready.emit("", f"Tailscale couldn't share the page. {exc}"[:200], "")

        threading.Thread(target=_work, name="skyhover-tailscale", daemon=True).start()

    def _on_fix(self) -> None:
        """Open the page that solves the problem; the next click tries again."""
        link, self._fix_link = self._fix_link, ""
        if link:
            webbrowser.open(link)
            self.ui.window.phone_link_btn.setText("Try again")
        else:
            self._connect()

    def _on_ready(self, address: str, problem: str, link: str) -> None:
        if not self.server.running:  # switched off in the meantime
            return
        self.address, self._fix_link = address, link
        if address:
            self.server.hosts.add(address.removeprefix("https://").lower())
        button = self.ui.window.phone_link_btn
        button.setVisible(bool(problem))
        button.setText("Open the page" if link and "login" in link else "Get Tailscale" if link else "Try again")
        self._say_status(problem or f"Ready at {address}")
        self.refresh()

    def close(self) -> None:
        self.hide_code()
        if self.server.running:
            port = self.server.port
            self.server.stop()
            if self.address:
                self.address = ""
                threading.Thread(target=self._network.stop, args=(port,), name="skyhover-tailscale", daemon=False).start()

    def _say_status(self, text: str) -> None:
        self.ui.window.phone_status.setText(text)
        self.ui.window.phone_status.setVisible(bool(text))

    # Phones ------------------------------------------------------------------------------------

    def show_code(self) -> None:
        if not self.address:
            return
        link = f"{self.address}/#pair={self.devices.new_code()}"
        w = self.ui.window
        w.phone_code.setPixmap(qr_pixmap(link, 232))
        w.phone_code_box.setVisible(True)
        self._code_timer.start(int(CODE_LASTS_S * 1000))

    def hide_code(self) -> None:
        self.devices.cancel_code()
        self.ui.window.phone_code_box.setVisible(False)
        self.ui.window.phone_code.setPixmap(QPixmap())

    def _on_pair(self, name: str, number: str, answer: Callable[[bool], None]) -> None:
        """A phone has scanned the code. Only a yes at the PC lets it in."""
        self.hide_code()
        if self.ui.island.confirming or self.ui.engine.is_running or not number:
            answer(False)
            self._say_status("A phone tried to connect while SkyHover was busy. Let the job finish, then add the phone again.")
            return
        self.ui._ask(
            "Connect this phone?",
            f"{name} wants to see this PC and use SkyHover. It should show the number {number}.",
            "Only say yes if that is your phone",
            "Connect",
            "Don't",
            answer,
            private=True,
        )

    def refresh(self) -> None:
        """The list of phones, and a sign on the island while one is watching."""
        w, on = self.ui.window, self.ui.settings.phone_control
        watching, control = self.server.watching, self.server.in_control
        w.add_phone_btn.setEnabled(on and bool(self.address))
        w.phone_touch_row.setVisible(on)
        w.phone_add_row.setVisible(on)
        while item := w.phones_box.takeAt(0):
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for device in self.devices.list():
            state = "in control now" if device.name == control else "connected now" if device.name in watching else ""
            w.phones_box.addWidget(self._phone_row(device.id, device.name, state))
        w.phones_group.setVisible(bool(self.devices.list()))
        self.ui.island.set_phone("Phone in control" if control else "Phone watching" if watching else "")

    def _phone_row(self, id: str, name: str, state: str) -> QWidget:
        from .settings_window import button

        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 9, 0, 9)
        label = QLabel(name)
        label.setFont(font(14.5))
        line.addWidget(label)
        about = QLabel(state)
        about.setFont(font(13))
        about.setStyleSheet(f"color: {SOFT};")
        line.addWidget(about, 1)
        remove = button("Remove")
        remove.setAccessibleName(f"Remove {name}")
        remove.clicked.connect(lambda: self.server.remove(id))
        line.addWidget(remove)
        return row

    # From the phone ------------------------------------------------------------------------------

    def _command(self, kind: str, data: dict, who: str) -> None:
        """On the server's thread. A touch has to pause the job before it lands, so it does not wait its turn."""
        if kind == "touched":
            self.ui.engine.take_over(who)
        elif kind == "stop":
            self.ui.engine.stop("Stopped")
        else:
            self._sig_command.emit(kind, data, who)

    def _on_command(self, kind: str, data: dict, who: str) -> None:
        ui, engine = self.ui, self.ui.engine
        self._saying += 1  # they are talking now
        if kind == "hush":
            return
        if kind == "resume":
            engine.give_back(data["text"])
        elif kind == "answer":
            if self._question is not None and data["id"] == self._question["id"]:
                if ui.island.choosing:
                    ui.island.choose(data["pick"] if 0 <= data.get("pick", -1) < ui.island.offered else -1)
                else:
                    ui.island.decide(data["yes"])
        elif kind == "unlist":
            ui.routine.list.remove(data["id"])
        elif kind == "go":
            ui.routine.go()
        elif kind == "power":
            ui.routine.set_power(data["on"])
        elif kind == "restart":
            self._add("skyhover", "Restarting. This page comes back by itself in a moment.")
            QTimer.singleShot(700, ui.restart)
        elif kind == "ask":
            text = data["text"]
            if data.get("open") is True and engine.is_running and len(text.split()) < 2 and text.lower().strip(" .,!?") not in ui.stop_words and not holds(text):
                return  # one word into an open microphone is more likely a cough than a job
            if data.get("more") is True and ui.routine.join(text, remote=True, careful=True, first=lambda: self._add("you", text)):
                return
            if engine.paused:
                self._add("you", text)
                engine.give_back(text)
            elif ui.island.confirming and self._question is not None and (data.get("spoken") is True or ui.island.choosing):
                self._add("you", text)
                if data.get("over") is not True or not ui._answers_yes(text, tell=self.note):
                    ui._take_answer(text, tell=self.note)
            elif ui.island.confirming:
                self._add("skyhover", "There is a question to answer first." if self._question else "Something needs an answer at the PC first.")
            elif text.startswith("/"):
                self._add("skyhover", "Commands that start with / only work at the PC.")
            elif not ui.settings.setup_done:
                self._add("skyhover", "Finish setting up SkyHover at the PC first.")
            else:
                self._add("you", text)
                ui.submit(text, remote=True, display=int(data.get("monitor") or 0), spoken=data.get("spoken") is True, also=data.get("also") or ())
                if not engine.is_running and not ui.island.confirming and self._chat[-1]["who"] == "you":  # nothing answered yet
                    self._add("skyhover", "That was done at the PC.")

    # To the phone ----------------------------------------------------------------------------------

    def show_routine(self) -> None:
        """The jobs that wait, and whether power mode is on."""
        routine = getattr(self.ui, "routine", None)
        if routine is not None:
            self.server.publish(
                waiting=[{"id": w.id, "text": w.text[:200]} for w in routine.list.items], held=bool(routine.held and routine.list.items),
                power=self.ui.engine.power,
            )  # fmt: skip

    def _add(self, who: str, text: str, bad: bool = False) -> None:
        if self._chat and self._chat[-1]["text"] == text and self._chat[-1]["who"].startswith(who):
            return
        self._chat = [*self._chat, {"who": who + (" bad" if bad else ""), "text": text[:1500]}][-CHAT_KEPT:]
        self.server.publish(chat=self._chat)

    def note(self, text: str, bad: bool = False) -> None:
        self._add("skyhover", text, bad)

    def question(self, title: str = "", text: str = "", reason: str = "", yes: str = "", no: str = "", options: list[str] | None = None, aloud: str = "") -> None:
        """An open question, or none. With `options` it is a choice, otherwise yes or no."""
        if not title:
            self._question = None
        else:
            self._questions += 1
            self._question = {
                "id": self._questions, "title": title, "text": text[:1500], "reason": reason[:1].upper() + reason[1:], "yes": yes, "no": no,
                "options": [label[:80] or f"Number {n}" for n, label in enumerate(options or (), 1)],
            }  # fmt: skip
        self.server.publish(question=self._question)
        self.server.hurry()
        if self._question is not None and self.ui._remote:
            self.say(aloud or f"{title} {text}")

    def say(self, text: str) -> None:
        """Read `text` aloud on the phone, if it plays sound and the PC is not saying it already."""
        ui = self.ui
        if not text or not self.server.listening or not ui.settings.speak_answers or ui.settings.eyes_free:
            return
        self._saying += 1
        mine, words = self._saying, shorten(text) if ui.settings.cut_in else ""

        def _work() -> None:
            try:
                for samples, rate in ui.speaker.make(shorten(text), ui.engine.speaker_language if len(text) < 25 else ""):
                    if mine != self._saying:
                        return
                    self.server.speak(samples, rate, words)
            except Exception as exc:
                ui.engine._log("warn", f"The phone's voice failed: {exc}")

        threading.Thread(target=_work, name="skyhover-phone-voice", daemon=True).start()

    def activity(self, kind: str, data: dict) -> None:
        """Called after the island has been updated, and says the same."""
        i = self.ui.island
        if kind == "task":
            self._add("you", data["title"])
            self._clock.start()
        elif kind == "say":
            self._add("skyhover", data["text"])
        elif kind == "helper_done" and not i.running:
            self._add("skyhover", data["text"], bad=not data["ok"])
        elif kind == "end":
            self._clock.stop()
            practice = "That was practice, so nothing was clicked." if self.ui.settings.mode == "dry-run" else "Done. I checked it." if data.get("checked") == "ok" else "Done."
            back = " Say undo and I'll " + data["undo"] + "." if data.get("undo") else ""
            self._add("skyhover", (end_message(data["text"]) or practice) + back, bad=not data["ok"])
            if self.ui._remote:
                self.say(end_message(data["text"]))
        self._tick(stalled=bool(data.get("stalled")))

    def _tick(self, stalled: bool | None = None) -> None:
        i = self.ui.island
        facts: dict[str, Any] = {} if stalled is None else {"stalled": stalled}
        self.server.publish(
            running=i.running, paused=i.paused, title=i.work_title.full_text() if i.running else "", step=i.work_step.full_text() if i.running else "",
            time=i.time_label.text() if i.running else "", share=i.pace.share() or 0, **facts,
        )  # fmt: skip
