"""The island: a small glass capsule that grows to take a request, show progress or ask."""

from __future__ import annotations

import collections
import ctypes
import math
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Sequence

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .formation import Flight, FormationView
from .pace import Pace
from .rings import clear_spot
from .theme import (
    ACCENT,
    ACCENT_TEXT,
    GOOD,
    HAIRLINE,
    HELPER,
    INK,
    MEDIUM,
    SEMI,
    SOFT,
    STOP,
    WARN,
    Label,
    font,
    icon,
    pixmap,
)

CANVAS = QSize(840, 470)
TOP = 26  # room for the shadow above the panel
TICK_MS = 1100
CONFIRM_S = 30
CHOOSE_S = 60
NOBODY = -2  # a choice that ran out of time
CELL = 8  # the desktop behind the glass is kept at an eighth of its size

STYLE = f"""
QWidget {{ background: transparent; color: {INK}; }}
QToolTip {{ background: #ffffff; color: {INK}; border: 1px solid #c9d3dd; padding: 6px; }}
QLineEdit {{ border: none; padding: 0; selection-background-color: {ACCENT}; selection-color: white; }}
QToolButton {{ border: none; border-radius: 10px; padding: 5px; }}
QToolButton:hover {{ background: rgba(14, 42, 72, 20); }}
QToolButton:focus {{ background: rgba(10, 122, 255, 36); }}
QPushButton {{ border: none; border-radius: 11px; padding: 9px 18px; background: rgba(14, 42, 72, 24); }}
QPushButton:hover {{ background: rgba(14, 42, 72, 40); }}
QPushButton:focus {{ background: rgba(14, 42, 72, 48); }}
QPushButton#go {{ background: {ACCENT}; color: white; }}
QPushButton#go:hover, QPushButton#go:focus {{ background: #0067e0; }}
QPushButton#link {{ background: transparent; color: {SOFT}; padding: 4px 8px; border-radius: 8px; }}
QPushButton#link:hover, QPushButton#link:focus {{ background: rgba(14, 42, 72, 20); color: {INK}; }}
QFrame#line {{ background: {HAIRLINE}; border: none; }}
QFrame#card {{ background: rgba(255, 255, 255, 150); border: 1px solid rgba(14, 42, 72, 22); border-radius: 12px; }}
"""


@dataclass
class Suggestion:
    title: str
    detail: str = ""
    icon: str = "go"
    tile: str = ACCENT
    run: Callable[[], None] = lambda: None


def _line() -> QFrame:
    line = QFrame()
    line.setObjectName("line")
    line.setFixedHeight(1)
    return line


def _tool(name: str, tip: str, size: int = 20, color: str = SOFT) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(name, size, color))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def _button(text: str, name: str = "", px: float = 14.5) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setFont(font(px, MEDIUM))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setAutoDefault(False)
    return b


def _picture(name: str, size: int, color: str = INK) -> QLabel:
    label = QLabel()
    label.setPixmap(pixmap(name, size, color))
    label.setFixedSize(size, size)
    return label


class Ring(QWidget):
    """The logo inside an arc that turns while work is going on."""

    def __init__(self, size: int = 46) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self._angle = 0.0
        self.holding = False
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._turn)

    def _turn(self) -> None:
        if not self.holding:
            self._angle = (self._angle + 7.5) % 360
            self.update()

    def showEvent(self, event) -> None:
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setPen(QPen(QColor(14, 42, 72, 30), 3.6))
        p.drawEllipse(box)
        p.setPen(QPen(QColor(ACCENT), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(box, int(-self._angle * 16), 110 * 16)
        s = round(self.width() * 0.44)
        p.drawPixmap(QPointF((self.width() - s) / 2, (self.height() - s) / 2 - 1), pixmap("logo", s))


class Wave(QWidget):
    """The last moments of microphone level."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(62, 26)
        self.levels: collections.deque[float] = collections.deque([0.0] * 11, maxlen=11)

    def push(self, level: float) -> None:
        self.levels.append(max(0.0, min(1.0, level)))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT))
        for i, level in enumerate(self.levels):
            h = 4 + 20 * math.sqrt(level)
            p.drawRoundedRect(QRectF(1 + i * 5.6, 13 - h / 2, 3.4, h), 1.7, 1.7)


class StopButton(QToolButton):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(44, 44)
        self.setToolTip("Stop (Esc twice)")
        self.setAccessibleName("Stop")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(255, 69, 58, 110), 3) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor("#e0362c" if self.underMouse() else STOP))
        p.drawEllipse(QRectF(2, 2, 40, 40))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(15.5, 15.5, 13, 13), 3, 3)


class SuggestionRow(QWidget):
    clicked = Signal()
    hovered = Signal()

    def __init__(self, s: Suggestion) -> None:
        super().__init__()
        self.suggestion = s
        self.setFixedHeight(46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{s.title}. {s.detail}")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 14, 0)
        row.setSpacing(13)
        self._tile = QLabel()
        self._tile.setFixedSize(30, 30)
        self._tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tile.setPixmap(pixmap(s.icon, 17, "#ffffff"))
        self._title = Label(s.title, 16, display=True)
        self._detail = QLabel(s.detail)
        self._detail.setFont(font(13.5))
        row.addWidget(self._tile)
        row.addWidget(self._title, 1)
        row.addWidget(self._detail)
        self.set_selected(False)

    def set_selected(self, on: bool) -> None:
        self._on = on
        self._title.set_color("#ffffff" if on else INK)
        self._detail.setStyleSheet(f"color: {'#e4f0ff' if on else SOFT};")
        tile = "rgba(255,255,255,56)" if on else self.suggestion.tile
        self._tile.setStyleSheet(f"background: {tile}; border-radius: 8px;")
        self.update()

    def paintEvent(self, event) -> None:
        if self._on:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(self.rect(), 12, 12)

    def enterEvent(self, event) -> None:
        self.hovered.emit()

    def mouseReleaseEvent(self, event) -> None:
        if self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class HelperCard(QFrame):
    def __init__(self, helper) -> None:
        super().__init__()
        self.setObjectName("card")
        self.setFixedHeight(54)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 7, 10, 7)
        col.setSpacing(1)
        top = QHBoxLayout()
        name = Label(helper.model, 13, HELPER if helper.ok else STOP, SEMI)
        top.addWidget(name, 1)
        if helper.end is not None:
            top.addWidget(_picture("check" if helper.ok else "close", 14, GOOD if helper.ok else STOP))
        col.addLayout(top)
        col.addWidget(Label(helper.task, 13, INK))
        self.setToolTip(f"{helper.task}\n\n{helper.text[:500]}" if helper.text else helper.task)


class Input(QLineEdit):
    move = Signal(int)
    dismissed = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.move.emit(1 if event.key() == Qt.Key.Key_Down else -1)
        elif event.key() == Qt.Key.Key_Escape:
            self.dismissed.emit()
        else:
            super().keyPressEvent(event)


class Island(QWidget):
    """View only. The controller sets facts (running, listening...), and the island picks its shape."""

    ask_requested = Signal()
    text_changed = Signal(str)
    dismissed = Signal()
    mic_clicked = Signal()
    stop_clicked = Signal()
    resume_clicked = Signal()
    undo_clicked = Signal()
    lesson_over = Signal(bool)  # whether to keep it
    settings_clicked = Signal()
    memory_clicked = Signal()
    decided = Signal(bool)
    remark_answered = Signal(str)  # "show" | "fix" | "wrong" | "close"
    power_clicked = Signal()
    chosen = Signal(int)  # which of several things: from 0, or -1 for none of them
    worded = Signal(str)  # an answer in the user's own words
    moved = Signal(int, int)

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("SkyHover")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(CANVAS)
        self.setStyleSheet(STYLE)

        self.flight = Flight()
        self.state = "rest"
        self.asking = self.listening = self.running = self.confirming = False
        self.result: tuple[bool, str] | None = None
        self.expanded = False
        self.pace = Pace()
        self.timed_out = False
        self.remark = ""  # something looks off in the user's own work
        self.waiting = 0  # jobs in the list
        self._ears_on = False
        self.power = ""  # what power mode has used so far, while it is on
        self._on_silence = False  # what no answer means
        self.choosing = False  # a question with answers to choose from, or one to answer in words
        self.offered = 0  # how many answers there are
        self._home: QPoint | None = None  # where it goes back to after making room
        self.paused = self.watching = False
        self.phone = ""
        self._note = ("", INK)
        self.plan = None
        self._last_step = ""
        self._press: tuple[QPoint, QPoint] | None = None
        self._dragged = False
        self._backdrop: tuple[QRect, QPixmap] | None = None
        self._can_blur = self._protected = False
        self._behind: tuple[tuple[int, int], object] | None = None  # where it was seen from, and the desktop there, tiny
        self.on_area: Callable[[tuple[int, int, int, int] | None], None] | None = None
        self._grabber = None

        self._clip = QWidget(self)
        self.pages: dict[str, QWidget] = {
            "rest": self._build_rest(),
            "ask": self._build_ask(),
            "listen": self._build_listen(),
            "work": self._build_work(),
            "teach": self._build_teach(),
            "confirm": self._build_confirm(),
            "choose": self._build_choose(),
            "remark": self._build_remark(),
            "result": self._build_result(),
            "tick": self._build_tick(),
        }
        for page in self.pages.values():
            page.setParent(self._clip)
            page.hide()

        self._panel = QRectF()
        self._anim = QPropertyAnimation(self, b"panel", self)
        self._anim.setDuration(self._animation_ms())
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._blur_timer = QTimer(self)
        self._blur_timer.timeout.connect(self._refresh_backdrop)
        self._pace_timer = QTimer(self)
        self._pace_timer.setInterval(1000)
        self._pace_timer.timeout.connect(self._show_pace)
        self._result_timer = QTimer(self)
        self._result_timer.setSingleShot(True)
        self._result_timer.timeout.connect(self.clear_result)
        self._remark_timer = QTimer(self)
        self._remark_timer.setSingleShot(True)
        self._remark_timer.timeout.connect(self._remark_over)
        self._confirm_timer = QTimer(self)
        self._confirm_timer.setInterval(100)
        self._confirm_timer.timeout.connect(self._confirm_tick)
        self.set_status(asks=True, practice=False, models="")
        self.sync(animate=False)

    # Pages ---------------------------------------------------------------------

    def _build_rest(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(13, 0, 6, 0)
        row.setSpacing(9)
        row.addWidget(_picture("logo", 19))
        self.rest_label = Label("Ask SkyHover", 14.5, INK, MEDIUM, True)
        row.addWidget(self.rest_label, 1)
        self.rest_note = QLabel()
        self.rest_note.setFont(font(13, MEDIUM))
        row.addWidget(self.rest_note)
        self.rest_mic = _tool("mic", "Speak (Ctrl+Shift+Space)", 18)
        self.rest_mic.clicked.connect(self.mic_clicked)
        row.addWidget(self.rest_mic)
        return page

    def _build_ask(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(20, 14, 14, 14)
        top.setSpacing(14)
        top.addWidget(_picture("logo", 28))
        self.input = Input()
        self.input.setFont(font(23, display=True))
        self.input.setPlaceholderText("What should I do?")
        self.input.setAccessibleName("Your request")
        self.input.textChanged.connect(self.text_changed)
        self.input.returnPressed.connect(self.run_selected)
        self.input.move.connect(self._move_selection)
        self.input.dismissed.connect(self.dismissed)
        top.addWidget(self.input, 1)
        mic = _tool("mic", "Speak (Ctrl+Shift+Space)", 23)
        mic.clicked.connect(self.mic_clicked)
        top.addWidget(mic)
        col.addLayout(top)
        col.addWidget(_line())
        self._rows_box = QVBoxLayout()
        self._rows_box.setContentsMargins(9, 9, 9, 9)
        self._rows_box.setSpacing(2)
        col.addLayout(self._rows_box)
        col.addStretch()
        col.addWidget(_line())
        foot = QHBoxLayout()
        foot.setContentsMargins(13, 5, 9, 6)
        self.models_btn = _button("", "link", 13)
        self.asks_btn = _button("", "link", 13)
        more = _button("Settings", "link", 13)
        for b in (self.models_btn, self.asks_btn, more):
            b.clicked.connect(self.settings_clicked)
        foot.addWidget(self.models_btn)
        foot.addWidget(self.asks_btn)
        self.memory_btn = _button("", "link", 13)
        self.memory_btn.setToolTip("Remember past tasks and the job in hand, even after closing SkyHover. Click to switch.")
        self.memory_btn.clicked.connect(self.memory_clicked)
        foot.addWidget(self.memory_btn)
        self.power_btn = _button("Power off", "link", 13)
        self.power_btn.setToolTip("Power mode answers sooner and watches closely. It uses more, and ends by itself. Click to switch.")
        self.power_btn.clicked.connect(self.power_clicked)
        foot.addWidget(self.power_btn)
        foot.addStretch()
        foot.addWidget(more)
        col.addLayout(foot)
        self.rows: list[SuggestionRow] = []
        self.selected = 0
        return page

    def _build_listen(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(20, 0, 9, 0)
        row.setSpacing(14)
        self.wave = Wave()
        row.addWidget(self.wave)
        self.listen_label = Label("Listening", 15.5, INK, MEDIUM, True)
        self.listen_label.keep_end = True  # the newest words matter
        row.addWidget(self.listen_label, 1)
        done = _tool("close", "Turn the microphone off", 18)
        done.clicked.connect(self.mic_clicked)
        row.addWidget(done)
        return page

    def _build_work(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(17, 14, 16, 14)
        top.setSpacing(14)
        self.ring = Ring()
        top.addWidget(self.ring)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.work_title = Label("", 17.5, INK, SEMI, True)
        self.work_step = Label("", 14.5, SOFT)
        words.addWidget(self.work_title)
        words.addWidget(self.work_step)
        top.addLayout(words, 1)
        self.phone_tag = QLabel()
        self.phone_tag.setFont(font(13, MEDIUM))
        self.phone_tag.setStyleSheet(f"color: {WARN};")
        self.phone_tag.hide()
        top.addWidget(self.phone_tag)
        self.count_label = QLabel()
        self.count_label.setFont(font(13, MEDIUM))
        self.count_label.setStyleSheet(f"color: {ACCENT_TEXT};")
        self.count_label.hide()
        top.addWidget(self.count_label)
        self.time_label = QLabel()
        self.time_label.setFont(font(13.5, MEDIUM))
        self.time_label.setStyleSheet(f"color: {SOFT};")
        self.time_label.setToolTip("Time so far, and an estimate from how long the finished steps took")
        top.addWidget(self.time_label)
        self.add_btn = _tool("plus", "Add another job. It waits its turn.", 20)
        self.add_btn.clicked.connect(self.ask_requested)
        top.addWidget(self.add_btn)
        self.expand_btn = _tool("down", "Show the flight path", 22)
        self.expand_btn.clicked.connect(self.toggle_formation)
        top.addWidget(self.expand_btn)
        self.resume_btn = _button("Carry on", "go", 14)
        self.resume_btn.setToolTip("Let SkyHover go on from what is on screen now")
        self.resume_btn.clicked.connect(self.resume_clicked)
        self.resume_btn.hide()
        top.addWidget(self.resume_btn)
        self.stop_btn = StopButton()
        self.stop_btn.clicked.connect(self.stop_clicked)
        top.addWidget(self.stop_btn)
        col.addLayout(top)
        self.cards = QWidget()
        self.cards_box = QHBoxLayout(self.cards)
        self.cards_box.setContentsMargins(16, 0, 16, 16)
        self.cards_box.setSpacing(9)
        col.addWidget(self.cards)
        self.formation_line = _line()
        col.addWidget(self.formation_line)
        self.formation = FormationView(self.flight)
        col.addWidget(self.formation, 1)
        return page

    def _build_teach(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(17, 0, 9, 0)
        row.setSpacing(10)
        row.addWidget(_picture("eye", 22, ACCENT_TEXT))
        self.teach_label = Label("", 15, INK, MEDIUM, True)
        row.addWidget(self.teach_label, 1)
        self.teach_count = QLabel()
        self.teach_count.setFont(font(13.5))
        self.teach_count.setStyleSheet(f"color: {SOFT};")
        row.addWidget(self.teach_count)
        drop, keep = _button("Cancel", "", 14), _button("Done", "go", 14)
        drop.clicked.connect(lambda: self.lesson_over.emit(False))
        keep.clicked.connect(lambda: self.lesson_over.emit(True))
        row.addWidget(drop)
        row.addWidget(keep)
        return page

    def set_watching(self, on: bool, goal: str = "", steps: int = 0) -> None:
        """The user shows how something is done, and SkyHover takes notes."""
        self.watching = on
        self.teach_label.setText(f"Watching: {goal}" if goal else "Watching what you do")
        self.teach_count.setText(f"{steps} step{'s' if steps != 1 else ''}" if steps else "")
        if on:
            self.asking, self.result = False, None
        self.sync()

    def _build_confirm(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(22, 18, 22, 20)
        col.setSpacing(5)
        self.confirm_head = QLabel()
        self.confirm_head.setFont(font(18, SEMI, display=True))
        self.confirm_head.setWordWrap(True)
        self.confirm_head.setTextFormat(Qt.TextFormat.PlainText)
        col.addWidget(self.confirm_head)
        self.confirm_text = QLabel()
        self.confirm_text.setFont(font(15))
        self.confirm_text.setWordWrap(True)
        self.confirm_text.setTextFormat(Qt.TextFormat.PlainText)
        self.confirm_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        col.addWidget(self.confirm_text, 1)
        self.confirm_reason = Label("", 13.5, SOFT)
        col.addWidget(self.confirm_reason)
        col.addSpacing(9)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.deny_btn = _button("Don't allow")
        self.allow_btn = _button("Allow once", "go")
        for b, answer in ((self.deny_btn, False), (self.allow_btn, True)):
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _c=False, a=answer: self.decide(a))
            row.addWidget(b)
        col.addLayout(row)
        return page

    def _build_choose(self) -> QWidget:
        """Several things could be meant. If they are on the screen, these are the same numbers as there."""
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(22, 18, 22, 20)
        col.setSpacing(6)
        self.choose_head = QLabel()
        self.choose_head.setFont(font(18, SEMI, display=True))
        self.choose_head.setWordWrap(True)
        self.choose_head.setTextFormat(Qt.TextFormat.PlainText)
        col.addWidget(self.choose_head)
        self.choose_hint = Label("", 13.5, SOFT)
        col.addWidget(self.choose_hint)
        col.addSpacing(4)
        self.choices: list[QPushButton] = []
        for n in range(4):
            b = _button("", "", 14.5)
            b.setAccessibleName(f"Choice {n + 1}")
            b.setStyleSheet("text-align: left;")
            b.clicked.connect(lambda _c=False, i=n: self.choose(i))
            self.choices.append(b)
            col.addWidget(b)
        self.own_words = QLineEdit()
        self.own_words.setFont(font(14.5))
        self.own_words.setPlaceholderText("Or type what you meant")
        self.own_words.setAccessibleName("Your answer")
        self.own_words.setMaxLength(1000)
        self.own_words.setStyleSheet("QLineEdit { background: rgba(255,255,255,190); border: 1px solid rgba(14,42,72,46); border-radius: 10px; padding: 8px 12px; }")
        self.own_words.textEdited.connect(lambda: self.restart_countdown(CHOOSE_S))  # they are writing
        self.own_words.returnPressed.connect(lambda: self.own_words.text().strip() and self.worded.emit(self.own_words.text().strip()))
        col.addWidget(self.own_words)
        col.addStretch()
        self.none_btn = none = _button("None of these", "link", 14)
        none.clicked.connect(lambda: self.choose(-1))
        stop = _button("Stop", "link", 14)
        stop.clicked.connect(self.stop_clicked)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.addWidget(none)
        foot.addStretch()
        foot.addWidget(stop)
        col.addLayout(foot)
        return page

    def _build_remark(self) -> QWidget:
        """One quiet line about the user's own work, with what to do about it."""
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(18, 13, 12, 12)
        col.setSpacing(9)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(_picture("eye", 24, WARN), 0, Qt.AlignmentFlag.AlignTop)
        self.remark_text = QLabel()
        self.remark_text.setFont(font(15.5))
        self.remark_text.setWordWrap(True)
        self.remark_text.setTextFormat(Qt.TextFormat.PlainText)
        top.addWidget(self.remark_text, 1)
        close = _tool("close", "Close", 18)
        close.clicked.connect(lambda: self.answer_remark("close"))
        top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(top, 1)
        row = QHBoxLayout()
        row.setSpacing(9)
        self.show_btn, self.fix_btn = _button("Show me", "", 14), _button("Fix it", "go", 14)
        wrong = _button("Not a mistake", "link", 14)
        for b, what in ((self.show_btn, "show"), (self.fix_btn, "fix"), (wrong, "wrong")):
            b.clicked.connect(lambda _c=False, w=what: self.answer_remark(w))
            row.addWidget(b)
        row.addStretch()
        col.addLayout(row)
        return page

    def _build_result(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(18, 14, 12, 14)
        row.setSpacing(13)
        self.result_icon = QLabel()
        self.result_icon.setFixedSize(26, 26)
        row.addWidget(self.result_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.result_text = QLabel()
        self.result_text.setFont(font(15.5))
        self.result_text.setWordWrap(True)
        self.result_text.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.result_text, 1)
        close = _tool("close", "Close", 18)
        close.clicked.connect(self.clear_result)
        row.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        return page

    def _build_tick(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(13, 0, 15, 0)
        row.setSpacing(8)
        self.tick_icon = _picture("check", 18, GOOD)
        row.addWidget(self.tick_icon)
        self.tick_label = Label("Done", 14.5, INK, MEDIUM, True)
        row.addWidget(self.tick_label, 1)
        self.undo_btn = _button("Undo", "link", 13.5)
        self.undo_btn.setToolTip("Put the files back where they were")
        self.undo_btn.clicked.connect(self.undo_clicked)
        self.undo_btn.hide()
        row.addWidget(self.undo_btn)
        return page

    # Facts from the controller ---------------------------------------------------

    def set_status(self, *, asks: bool, practice: bool, models: str, memory: bool = False) -> None:
        """`asks`: risky steps are confirmed. `practice`: nothing is really clicked."""
        self._note = ("Practice", ACCENT_TEXT) if practice else ("", INK) if asks else ("Won't ask", WARN)
        self._show_note()
        self.models_btn.setText(models)
        self.memory_btn.setText("Memory on" if memory else "Memory off")
        self.memory_btn.setStyleSheet(f"color: {ACCENT_TEXT};" if memory else "")
        self.asks_btn.setText(
            "Practice only" if practice else "Asks before risky steps" if asks else "Won't ask first"
        )
        self.asks_btn.setStyleSheet("" if asks or practice else f"color: {WARN};")
        if self.state == "rest":
            self.sync()

    def set_ears(self, on: bool) -> None:
        """It listens for its name. The microphone shows that all the time."""
        if on != self._ears_on:
            self._ears_on = on
            self.rest_mic.setIcon(icon("mic", 18, ACCENT if on else SOFT))
            self.rest_mic.setToolTip("Listening for \u201cSkyHover\u201d. Click to speak (Ctrl+Shift+Space)" if on else "Speak (Ctrl+Shift+Space)")

    def set_waiting(self, n: int) -> None:
        """How many jobs wait their turn."""
        self.waiting = n
        self.count_label.setText(f"{n} waiting")
        self.count_label.setVisible(n > 0)
        self._show_note()
        self.sync()

    def set_power(self, text: str) -> None:
        """What power mode has used so far, or "" while it is off. Always in sight while it is on."""
        self.power = text
        self.power_btn.setText("Power on" if text else "Power off")
        self.power_btn.setStyleSheet(f"color: {WARN};" if text else "")
        self._show_note()
        self.sync()

    def show_remark(self, text: str, *, place: bool, seconds: int = 40) -> None:
        self.remark = text
        self.remark_text.setText(text)
        self.show_btn.setVisible(place)
        self._remark_timer.start(seconds * 1000)
        self.sync()

    def answer_remark(self, what: str) -> None:
        if self.remark and what != "show":
            self.remark = ""
            self._remark_timer.stop()
            self.sync()
        self.remark_answered.emit(what)

    def _remark_over(self) -> None:
        if self.remark and self._panel.contains(QPointF(self.mapFromGlobal(self.cursor().pos()))):
            self._remark_timer.start(3000)  # still being read
        elif self.remark:
            self.answer_remark("close")

    def set_phone(self, text: str) -> None:
        """A phone is watching or in control. That is always in sight at the PC."""
        self.phone = text
        self.phone_tag.setText(text)
        self.phone_tag.setVisible(bool(text))
        self._show_note()
        self.sync()

    def _show_note(self) -> None:
        note, color = self._note
        if self.phone:
            note, color = self.phone, WARN
        elif self.power:
            note, color = self.power, WARN
        elif self.waiting:
            note, color = f"{self.waiting} waiting", ACCENT_TEXT
        self.rest_note.setText(note)
        self.rest_note.setStyleSheet(f"color: {color};")
        self.rest_note.setVisible(bool(note))

    def set_suggestions(self, items: Sequence[Suggestion]) -> None:
        for row in self.rows:
            self._rows_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows = []
        for i, item in enumerate(items[:5]):
            row = SuggestionRow(item)
            row.clicked.connect(lambda i=i: self._run_row(i))
            row.hovered.connect(lambda i=i: self._select(i))
            self._rows_box.addWidget(row)
            self.rows.append(row)
        self._select(0)
        if self.state == "ask":
            self.sync()

    def set_asking(self, on: bool) -> None:
        self.asking = on
        if on:
            self.result = None
        self.sync()
        if on and self.state == "ask":
            self.activateWindow()
            self.input.setFocus(Qt.FocusReason.OtherFocusReason)
            self.input.selectAll()

    def set_listening(self, on: bool, text: str = "") -> None:
        self.listening = on
        if on and text:
            self.listen_label.setText(text)
        self.sync()

    def start_work(self, title: str, *, usual: float = 0.0) -> None:
        self.pace.start(usual)
        self._pace_timer.start()
        self.flight.reset()
        self.asking, self.result, self.running, self.expanded = False, None, True, False
        self.set_paused(False)
        self.work_title.setText(title)
        self.plan, self._last_step = None, ""
        self.time_label.setText("")
        self.set_step("Thinking", record=False)
        self._work_changed(instant=True)

    def _show_pace(self) -> None:
        # Quick tasks end before a clock would be of any use
        had = bool(self.time_label.text())
        self.time_label.setText(self.pace.text() if self.pace.elapsed() >= 8 or self.pace.total else "")
        if had != bool(self.time_label.text()):
            self.sync()  # make room for it
        self.update()

    def set_paused(self, on: bool, text: str = "") -> None:
        """The user has the mouse and keyboard, and the job waits."""
        changed, self.paused = on != self.paused, on
        self.resume_btn.setVisible(on)
        self.add_btn.setVisible(not on)  # what they say now is for this job
        if not changed:
            return
        self.ring.holding = self.formation.holding = on
        self.pace.hold(on)
        self.set_step(text or "Looking again", record=False)
        self.sync()  # it needs more room now

    def set_plan(self, progress: tuple[int, int, str] | None) -> None:
        """The plan's current step: (position, steps in all, text)."""
        self.plan = progress
        self.set_step(self._last_step, record=False)
        self._show_pace()

    def set_step(self, text: str, *, record: bool = True, warn: bool = False) -> None:
        self._last_step = text
        self.work_step.set_color(WARN if warn else SOFT)
        if self.plan is None or warn:
            self.work_step.setText(text)
        else:
            at, total, doing = self.plan
            self.work_step.setText(f"{at} of {total}: {doing}" + (f"  ·  {text}" if text else ""))
        if record:
            self.flight.step(text)
            self._work_changed()

    def send_helper(self, id: int, model: str, task: str) -> None:
        self.flight.send(id, model, task)
        self._work_changed()

    def finish_helper(self, id: int, ok: bool, text: str) -> None:
        self.flight.finish(id, ok, text)
        self._work_changed()

    def end_work(self, ok: bool, text: str, *, question: bool = False, checked: bool = False, undo: bool = False) -> None:
        self.set_paused(False)
        self.running = False
        self._pace_timer.stop()
        self.formation.active = False
        self.show_result(ok, text, question=question, checked=checked, undo=undo)

    def show_result(self, ok: bool, text: str, *, question: bool = False, checked: bool = False, undo: bool = False) -> None:
        """An answer or a problem gets a card. Nothing to say, or only "Stopped.", is a brief tick."""
        self.result = (ok, text)
        if self._brief():
            self.tick_label.setText(text.rstrip(".") or ("Done, checked" if checked else "Done"))
            self.tick_icon.setPixmap(pixmap("check" if ok else "close", 18, GOOD if ok else SOFT))
            self.undo_btn.setVisible(undo)
            self._result_timer.start(8000 if undo else TICK_MS)
            self.sync()
            return
        self.result_icon.setPixmap(pixmap("check" if ok else "alert", 24, GOOD if ok else WARN, 2.3))
        self.result_text.setText(text if len(text) <= 420 else text[:417].rstrip() + "…")
        self.result_text.setToolTip(text if len(text) > 420 else "")
        self._result_timer.start(45000 if question else min(14000, 3500 + 55 * len(text)))  # time to read it
        self.sync()

    def _brief(self) -> bool:
        return self.result is not None and self.result[1] in ("", "Stopped.")

    def clear_result(self) -> None:
        if self.result is not None and not self._brief() and self._panel.contains(QPointF(self.mapFromGlobal(self.cursor().pos()))) and (
            self.sender() is self._result_timer
        ):
            self._result_timer.start(2000)  # still being read
            return
        self.result = None
        self.sync()

    def ask_permission(
        self, text: str, reason: str, *, title: str = "Allow this step?", yes: str = "Allow once", no: str = "Don't allow",
        seconds: int = CONFIRM_S, silence: bool = False,
    ) -> None:
        """`silence` is what it means when nobody answers within `seconds`."""
        self.confirm_head.setText(title)
        self.allow_btn.setText(yes)
        self.deny_btn.setText(no)
        hidden = len(text) - 240
        self.confirm_text.setText(text if hidden <= 0 else f"{text[:240]}… ({hidden} more characters, point here to read them)")
        self.confirm_text.setToolTip(text if hidden > 0 else "")
        self.confirm_reason.setText(reason[:1].upper() + reason[1:])
        self.confirming, self.choosing = True, False
        self.timed_out = False
        self._on_silence = silence
        self._confirm_total = self._confirm_left = seconds * 10
        self._confirm_timer.start()
        self.ring.holding = self.formation.holding = True
        self.pace.hold(True)
        self.sync()

    def ask_choice(self, question: str, labels: Sequence[str], *, ringed: bool = True) -> None:
        """Which of these? `ringed`: they are numbered on the screen too. Without labels it is answered in words."""
        self.choose_head.setText(question)
        self.choose_hint.setText(
            "Say a number, or click one here or on the screen" if ringed
            else "Say or click one, or answer in your own words" if labels else "Say your answer, or type it here"
        )  # fmt: skip
        self.own_words.clear()
        self.own_words.setVisible(not ringed)
        self.own_words.setPlaceholderText("Or type what you meant" if labels else "Type your answer")
        self.none_btn.setText("None of these" if labels else "Never mind")
        most = 44 if ringed else 60
        for n, b in enumerate(self.choices):
            b.setVisible(n < len(labels))
            if n < len(labels):
                name = labels[n] or "This one"
                b.setText(f"{n + 1}    {name if len(name) <= most else name[:most - 1].rstrip() + '…'}")
                b.setToolTip(name)
                b.setAccessibleName(f"{n + 1}: {name}")
        self.offered, self.choosing = min(len(labels), len(self.choices)), True
        self.confirming = True
        self.timed_out = False
        self._confirm_total = self._confirm_left = CHOOSE_S * 10
        self._confirm_timer.start()
        self.ring.holding = self.formation.holding = True
        self.pace.hold(True)
        self.sync()

    def choose(self, n: int) -> None:
        """Answer a choice once."""
        if self.confirming and self.choosing:
            self.choosing = False
            self._settle()
            self.chosen.emit(n)

    def _settle(self) -> None:
        self.confirming = False
        self._confirm_timer.stop()
        if not self.paused:
            self.ring.holding = self.formation.holding = False
            self.pace.hold(False)
        self.sync()

    def make_room(self, avoid: Sequence[QRectF]) -> None:
        """Move away from things on the screen that the open question is about."""
        screen = QGuiApplication.screenAt(self.mapToGlobal(self._panel.center().toPoint())) or QGuiApplication.primaryScreen()
        if screen is None or not avoid:
            return
        goal = self.target()
        now = QPointF(self.pos()) + goal.topLeft()
        spot = clear_spot(goal, now, screen.availableGeometry(), avoid)
        if spot != now:
            if self._home is None:
                self._home = self.pos()
            self.move((spot - goal.topLeft()).toPoint())
            self._refresh_backdrop()

    def go_home(self) -> None:
        home, self._home = self._home, None
        if home is not None:
            self.move(home)
            self._refresh_backdrop()

    def restart_countdown(self, seconds: int) -> None:
        """The question was only just read out: give the full time to answer."""
        self._confirm_total = self._confirm_left = seconds * 10
        self.update()

    def decide(self, allowed: bool) -> None:
        """Answer once. Also called when a stop makes the question moot."""
        if not self.confirming:
            return
        if self.choosing:
            self.choose(NOBODY if self.timed_out else -1)
            return
        self._settle()
        self.decided.emit(allowed)

    def _confirm_tick(self) -> None:
        self._confirm_left -= 1
        self.update()
        if self._confirm_left <= 0:
            self.timed_out = True
            self.decide(self._on_silence and not self.choosing)

    def toggle_formation(self) -> None:
        self.expanded = not self.expanded
        self.expand_btn.setIcon(icon("up" if self.expanded else "down", 22, SOFT))
        self.expand_btn.setToolTip("Hide the flight path" if self.expanded else "Show the flight path")
        self._work_changed()

    def _work_changed(self, *, instant: bool = False) -> None:
        while item := self.cards_box.takeAt(0):
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        shown = self.flight.running()[:4]
        done = [h for h in self.flight.helpers if h.end is not None]
        shown = sorted((done[-(4 - len(shown)) :] if len(shown) < 4 else []) + shown, key=lambda h: h.id)[-3:]
        for helper in shown:
            self.cards_box.addWidget(HelperCard(helper), 1)
        self.cards.setVisible(bool(shown) and not self.expanded)
        self.formation_line.setVisible(self.expanded)
        self.formation.setVisible(self.expanded)
        self.formation.active = self.running
        self.formation.refresh(instant=instant)
        self.sync()

    # Rows ----------------------------------------------------------------------

    def _select(self, index: int) -> None:
        self.selected = index
        for i, row in enumerate(self.rows):
            row.set_selected(i == index)

    def _move_selection(self, by: int) -> None:
        if self.rows:
            self._select((self.selected + by) % len(self.rows))

    def _run_row(self, index: int) -> None:
        if 0 <= index < len(self.rows):
            self.rows[index].suggestion.run()

    def run_selected(self) -> None:
        self._run_row(self.selected)

    # Shape ---------------------------------------------------------------------

    def _pick_state(self) -> str:
        if self.confirming:
            return "choose" if self.choosing else "confirm"
        if self.watching:
            return "teach"
        if self.running and not self.asking:
            return "work"
        if self.asking:
            return "ask"
        if self.result is not None:
            return "tick" if self._brief() else "result"
        if self.remark:
            return "remark"
        return "listen" if self.listening else "rest"

    def _size_for(self, state: str) -> tuple[float, float, float]:
        """(width, height, corner radius) of the panel."""
        if state == "rest":
            note = self.rest_note.sizeHint().width() + 9 if not self.rest_note.isHidden() else 0
            return 98 + self.rest_label.natural_width() + note, 38, 19
        if state == "tick":
            return 62 + self.tick_label.natural_width() + (62 if not self.undo_btn.isHidden() else 0), 38, 19
        if state == "ask":
            return 680, 60 + 1 + len(self.rows) * 48 + (16 if self.rows else 0) + 1 + 41, 22
        if state == "teach":
            return max(400, min(620, 270 + self.teach_label.natural_width() + self.teach_count.sizeHint().width())), 56, 28
        if state == "listen":
            return max(380, min(640, 150 + self.listen_label.natural_width())), 52, 26
        if state == "work":
            if self.expanded:
                return 780, 74 + 1 + 240, 24
            return 780 if self.time_label.text() or self.phone or self.paused or self.waiting else 620, 74 + (70 if self.cards_box.count() else 0), 24
        if state == "confirm":
            lines = self.confirm_text.heightForWidth(420 - 44)
            more = max(0, min(self.confirm_head.heightForWidth(420 - 44), 170) - self.confirm_head.fontMetrics().height())  # a long question
            return 420, 164 + more + max(20, min(lines, 240)), 24
        if state == "remark":
            lines = self.remark_text.heightForWidth(480 - 100)
            return 480, 74 + max(24, min(lines, 120)), 22
        if state == "choose":
            words = not self.own_words.isHidden()
            w = 520 if words else 420
            lines = self.choose_head.heightForWidth(w - 44)
            return w, 112 + max(24, min(lines, 170)) + (self.offered + words) * 47, 24
        lines = self.result_text.heightForWidth(520 - 118)
        return 520, 32 + max(30, min(lines, 340)), 22

    def target(self) -> QRectF:
        w, h, _r = self._size_for(self.state)
        return QRectF((self.width() - w) / 2, TOP, w, h)

    def sync(self, *, animate: bool = True) -> None:
        """Move to the state the facts call for."""
        before = self.state
        self.state = self._pick_state()
        for name, page in self.pages.items():
            page.setVisible(name == self.state)
        goal = self.target()
        page = self.pages[self.state]
        page.setFixedSize(goal.size().toSize())
        page.layout().activate()  # now, so that no text is cut for a moment
        if before != self.state or self._backdrop is None:
            self._refresh_backdrop()
        self._blur_timer.start(1500 if self.state == "rest" else 450)
        if not animate or not self.isVisible() or self._anim.duration() == 0:
            self._anim.stop()
            self.panel = goal
        elif goal != (self._anim.endValue() if self._anim.state() == QPropertyAnimation.State.Running else self._panel):
            self._anim.stop()
            self._anim.setStartValue(self._panel)
            self._anim.setEndValue(goal)
            self._anim.start()

    @staticmethod
    def _animation_ms() -> int:
        """0 when the user turned animations off in Windows."""
        on = ctypes.c_int(1)
        if sys.platform == "win32":
            ctypes.WinDLL("user32").SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        return 240 if on.value else 0

    def _get_panel(self) -> QRectF:
        return self._panel

    def _set_panel(self, rect: QRectF) -> None:
        self._panel = rect
        self._clip.setGeometry(rect.toAlignedRect())
        page = self.pages[self.state]
        page.move(round((rect.width() - page.width()) / 2), 0)
        self._tell_area()
        self.update()

    panel = Property(QRectF, _get_panel, _set_panel)

    # Glass ---------------------------------------------------------------------

    def protect(self, on: bool) -> None:
        """Keep the island out of every recording. Some recorders then refuse to work, so it is off by default."""
        real = sys.platform == "win32" and QGuiApplication.platformName() == "windows"
        hidden = real and bool(ctypes.WinDLL("user32").SetWindowDisplayAffinity(wintypes.HWND(int(self.winId())), 0x11 if on else 0))
        self._protected = on and hidden
        self._can_blur = real
        self._behind = None
        self._refresh_backdrop()

    def _refresh_backdrop(self) -> None:
        """Look at what is behind the glass.

        The island is in the picture too. Where it covers the desktop, what was seen there before
        is kept, which is invisible under this much blur.
        """
        if not self._can_blur:
            return
        rect = wintypes.RECT()
        ctypes.WinDLL("user32").GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(rect))
        place = (rect.left, rect.top)
        try:
            import mss
            from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

            if self._grabber is None:
                self._grabber = mss.mss()
            shot = self._grabber.grab(
                {"left": rect.left, "top": rect.top, "width": rect.right - rect.left, "height": rect.bottom - rect.top}
            )
            small = (self.width() // CELL, self.height() // CELL)
            seen = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").resize(small, Image.Resampling.BOX)
            if self.isVisible() and not self._protected and not self._panel.isEmpty():
                p, edge = self._panel, 14  # with its shadow
                box = [(p.left() - edge) / CELL, (p.top() - edge) / CELL, (p.right() + edge) / CELL, (p.bottom() + edge) / CELL]
                own = Image.new("L", small, 0)
                ImageDraw.Draw(own).rectangle([int(box[0]), int(box[1]), int(box[2]) + 1, int(box[3]) + 1], fill=255)
                if self._behind is not None and self._behind[0] == place:
                    seen.paste(self._behind[1], (0, 0), own)
                else:  # moved: borrow from right next to it
                    row = min(small[1] - 1, int(box[3]) + 2)
                    seen.paste(seen.crop((0, row, small[0], row + 1)).resize(small), (0, 0), own)
            self._behind = (place, seen)
            glass = ImageEnhance.Color(seen.filter(ImageFilter.GaussianBlur(3))).enhance(1.6)
        except Exception:
            self._can_blur = False
            return
        q = QImage(glass.tobytes(), glass.width, glass.height, glass.width * 3, QImage.Format.Format_RGB888)
        self._backdrop = (self.rect(), QPixmap.fromImage(q))
        self.update()

    def _tell_area(self) -> None:
        """Let the engine know what part of the desktop the island covers."""
        if self.on_area is None:
            return
        if not self.isVisible():
            self.on_area(None)
            return
        ratio, p = self.devicePixelRatioF(), self._panel
        left, top = self.x() * ratio, self.y() * ratio
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            rect = wintypes.RECT()
            ctypes.WinDLL("user32").GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(rect))
            left, top = rect.left, rect.top
        self.on_area(
            (int(left + p.left() * ratio) - 2, int(top + p.top() * ratio) - 2, int(left + p.right() * ratio) + 3, int(top + p.bottom() * ratio) + 6)
        )

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._tell_area()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._tell_area()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._tell_area()

    def _radius(self) -> float:
        want = self._size_for(self.state)[2]
        return min(want, self._panel.height() / 2)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect, r = self._panel, self._radius()
        small = self.state == "rest"
        p.setPen(Qt.PenStyle.NoPen)
        spread = 10 if small else 24
        for i in range(spread, 0, -1):  # fades to nothing at the outer edge
            near = 1 - i / spread
            p.setBrush(QColor(10, 30, 54, 1 + round((5 if small else 3.2) * near * near)))
            p.drawRoundedRect(rect.adjusted(-i, -i * 0.5, i, i + (2 if small else 5)), r + i, r + i)
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, QColor("#eef4fa"))
        if self._backdrop is not None:
            p.drawPixmap(self._backdrop[0], self._backdrop[1])
        tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint.setColorAt(0, QColor(252, 253, 255, 236))
        tint.setColorAt(1, QColor(245, 249, 253, 226))
        p.fillPath(path, tint)
        if self.confirming:
            left = self._confirm_left / self._confirm_total
            p.fillRect(QRectF(rect.x(), rect.bottom() - 4, rect.width() * left, 4), QColor(10, 122, 255, 150))
        elif self.state == "work" and (share := self.pace.share()) is not None:
            p.fillRect(QRectF(rect.x(), rect.bottom() - 4, rect.width(), 4), QColor(14, 42, 72, 22))
            p.fillRect(QRectF(rect.x(), rect.bottom() - 4, rect.width() * share, 4), QColor(ACCENT))
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(14, 42, 72, 60), 1))
        p.drawRoundedRect(rect.adjusted(-0.5, -0.5, 0.5, 0.5), r + 0.5, r + 0.5)
        p.setPen(QPen(QColor(255, 255, 255, 210), 1))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), r - 0.5, r - 0.5)

    # Moving, clicking and focus --------------------------------------------------

    def place(self, pos: Sequence[int] = ()) -> None:
        """Put the panel's top centre at `pos`, or at the top centre of the main screen."""
        screen = None
        if len(pos) == 2:
            screen = QGuiApplication.screenAt(QPoint(int(pos[0]), int(pos[1])))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
            pos = ()
        if screen is None:
            return
        area = screen.availableGeometry()
        x, y = (int(pos[0]), int(pos[1])) if pos else (area.center().x(), area.top() + 8)
        half = 200
        x = max(area.left() + half, min(x, area.right() - half))
        y = max(area.top() + 2, min(y, area.bottom() - 60))
        self.move(x - self.width() // 2, y - TOP)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._panel.contains(event.position()):
            self._press = (event.globalPosition().toPoint(), self.pos())
            self._dragged = False

    def mouseMoveEvent(self, event) -> None:
        if self._press is None:
            return
        by = event.globalPosition().toPoint() - self._press[0]
        if self._dragged or by.manhattanLength() > 6:
            self._dragged = True
            self.move(self._press[1] + by)

    def mouseReleaseEvent(self, event) -> None:
        if self._press is None:
            return
        self._press = None
        if self._dragged:
            centre = self.pos() + QPoint(self.width() // 2, TOP)
            self.place((centre.x(), centre.y()))
            centre = self.pos() + QPoint(self.width() // 2, TOP)
            self._refresh_backdrop()
            self.moved.emit(centre.x(), centre.y())
        elif self.state in ("rest", "tick", "result", "listen"):  # always ready for the next request
            self.ask_requested.emit()
        elif self.state == "work":
            self.toggle_formation()

    def keyPressEvent(self, event) -> None:
        if self.choosing and event.text() and event.text() in "1234"[: self.offered]:
            self.choose(int(event.text()) - 1)
            return
        if event.key() == Qt.Key.Key_Escape:
            if self.confirming:
                self.decide(False)
            elif self.result is not None:
                self.clear_result()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and self.state == "ask":
            self.dismissed.emit()
