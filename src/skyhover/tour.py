"""A short tour of what SkyHover can do: at the first start, and whenever the user asks for it again.

Every page is a few words and something to try. "Try it" only fills in a request; the user sends it.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from . import languages
from .settings_window import STYLE, Combo, button, note
from .theme import ACCENT, ACCENT_TEXT, INK, MEDIUM, SEMI, SOFT, font, pixmap

_ASKED = re.compile(
    r"^\W*(?:(?:please|can you|could you|s'il te pla[iî]t|peux-tu|tu peux)\W+)?(?:(?:show|give|start|open|take)\s+(?:me\s+)?(?:(?:on|through)\s+)?(?:the|a|your)?\s*"
    r"(?:skyhover\s+)?(?:tour|tutorial)|(?:montre|lance|ouvre|fais)(?:-moi)?\s+(?:la|le|une|un)\s+(?:visite(?: guid[ée]e)?|tutoriel))"
    r"(?:\s+again|\s+encore)?(?:\W+(?:please|s'il te pla[iî]t))?\W*$",
    re.I,
)


def asked(text: str) -> bool:
    """Whether they want to see the tour, and nothing else."""
    return bool(_ASKED.match(text.replace("\u2019", "'")))


def _label(text: str, size: float = 14.5, color: str = INK, weight=None) -> QLabel:
    label = QLabel(text)
    label.setFont(font(size, weight) if weight is not None else font(size))
    label.setStyleSheet(f"color: {color};")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _keys(text: str) -> QLabel:
    label = QLabel(text)
    label.setFont(font(13.5, MEDIUM))
    label.setStyleSheet("background: #f4f7fa; border: 1px solid #cfd8e1; border-radius: 7px; padding: 4px 9px;")
    return label


class _Card(QFrame):
    """White card with rows: a picture, what it is, and something on the right."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("group")
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(20, 14, 16, 14)
        self.col.setSpacing(12)

    def row(self, picture: str, title: str, about: str = "", *right: QWidget) -> None:
        line = QHBoxLayout()
        line.setSpacing(13)
        sign = QLabel()
        sign.setPixmap(pixmap(picture, 22, ACCENT_TEXT))
        line.addWidget(sign, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(_label(title, 14.5, INK, MEDIUM))
        if about:
            words.addWidget(_label(about, 13.5, SOFT))
        line.addLayout(words, 1)
        for widget in right:
            line.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        self.col.addLayout(line)


class TourWindow(QWidget):
    """Emits `tried` with a request to fill in, `wanted` with a part of the settings, and `over` once it is closed."""

    tried = Signal(str)
    wanted = Signal(str)
    spoken = Signal(list)  # the languages the user picked
    announce = Signal(str)
    over = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setObjectName("window")
        self.setWindowTitle("A tour of SkyHover")
        self.setStyleSheet(STYLE)
        self.setFixedSize(QSize(660, 600))
        self._open = False
        root = QVBoxLayout(self)
        root.setContentsMargins(34, 28, 34, 22)
        root.setSpacing(14)
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        self.texts: list[str] = []  # each page, to be read aloud
        self.ask_keys, self.voice_keys = _keys("Ctrl + Alt + Space"), _keys("Ctrl + Shift + Space")
        for build in (self._ask, self._talk, self._control, self._unsure, self._meanwhile, self._more):
            build()
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.skip_btn = button("Skip the tour")
        foot.addWidget(self.skip_btn)
        foot.addStretch()
        self.dots = QLabel()
        self.dots.setTextFormat(Qt.TextFormat.RichText)
        foot.addWidget(self.dots)
        foot.addStretch()
        self.back_btn, self.next_btn = button("Back"), button("Next", "go")
        foot.addWidget(self.back_btn)
        foot.addWidget(self.next_btn)
        root.addLayout(foot)
        self.skip_btn.clicked.connect(self.close)
        self.back_btn.clicked.connect(lambda: self.turn(-1))
        self.next_btn.clicked.connect(lambda: self.turn(1))
        self._show(0)

    # Pages -----------------------------------------------------------------------------------

    def _page(self, picture: str, title: str, about: str) -> QVBoxLayout:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        sign = QLabel()
        sign.setPixmap(pixmap(picture, 40, ACCENT))
        col.addWidget(sign)
        head = QLabel(title)
        head.setFont(font(27, SEMI, display=True))
        head.setStyleSheet(f"color: {INK};")
        col.addWidget(head)
        col.addWidget(note(about, 15))
        self.pages.addWidget(page)
        self.texts.append(f"{title}. {about}")
        return col

    def _try(self, words: str) -> QWidget:
        b = button("Try it")
        b.setAccessibleName(f"Try it: {words}")
        b.clicked.connect(lambda: self.tried.emit(words))
        return b

    def _ask(self) -> None:
        col = self._page("logo", "Ask in your own words", "SkyHover waits in the small capsule at the top of your screen. Click it, or use these keys anywhere.")
        card = _Card()
        card.row("slash", "Type a request", "", self.ask_keys)
        card.row("mic", "Say a request", "", self.voice_keys)
        col.addWidget(card)
        card = _Card()
        for words in ("Open the calculator", "What is on my screen?", "Find a photo of a red fox in my browser"):
            card.row("go", words, "", self._try(words))
        col.addWidget(card)
        col.addWidget(note("\u201cTry it\u201d fills in the request. Nothing happens until you press Enter."))
        col.addStretch()

    def _talk(self) -> None:
        col = self._page("mic", "Just talk", "Speak normally and pause when you're done. You can keep going with the next request, and say \u201cthat's all\u201d to close the microphone.")
        card = _Card()
        self.language_combos = [Combo(name, 170) for name in ("The language you speak most", "Second language", "Third language")]
        for n, combo in enumerate(self.language_combos):
            combo.addItem("None" if n else "Any language", "")
            for code, (name, _letters) in languages.KNOWN.items():
                combo.addItem(name, code)
            combo.currentIndexChanged.connect(lambda: self.spoken.emit([str(c.currentData() or "") for c in self.language_combos]))
        card.row("mic", "I speak", "So that what you say doesn't come out as Russian or Greek, for example.", self.language_combos[0])
        card.row("plus", "I also speak", "", *self.language_combos[1:])
        col.addWidget(card)
        col.addWidget(note("Your voice is turned into text on this PC. The recording is not sent to the AI model."))
        col.addStretch()

    def _control(self) -> None:
        col = self._page("cursor", "You stay in charge", "SkyHover uses your mouse and keyboard, and you can take them back at any moment.")
        card = _Card()
        card.row("close", "Stop it", "Works everywhere, whatever it is doing.", _keys("Esc, Esc"))
        card.row("cursor", "Take over", "Use your mouse or keyboard in its window and the job waits. Press Carry on when you're done.")
        card.row("replay", "Undo", "Say \u201cundo that\u201d after a job to put files back the way they were.")
        card.row("alert", "It asks before risky steps", "Sending, deleting or closing without saving, for example.")
        col.addWidget(card)
        col.addWidget(note("AI makes mistakes. Don't use it for banking, passwords or anything you can't undo."))
        col.addStretch()

    def _unsure(self) -> None:
        col = self._page("eye", "When it isn't sure, it asks", "It shows what it could mean, sometimes with numbered rings on your screen. Answer the way you like.")
        card = _Card()
        card.col.addWidget(_label("I heard \u201cannounce the video\u201d. What should I do?", 16, INK, SEMI))
        for n, words in enumerate(("Pause the video", "Read out its title"), 1):
            line = _label(f"{n}    {words}", 14.5)
            line.setStyleSheet(f"color: {INK}; background: #f4f7fa; border: 1px solid #cfd8e1; border-radius: 9px; padding: 8px 12px;")
            card.col.addWidget(line)
        col.addWidget(card)
        card = _Card()
        card.row("mic", "Say it", "\u201cThe first one\u201d, \u201cpause\u201d, or something else in your own words.")
        card.row("cursor", "Or click or type it", "On the card, on the screen, or on your phone.")
        col.addWidget(card)
        col.addStretch()

    def _meanwhile(self) -> None:
        col = self._page("list", "Keep talking while it works", "You don't have to wait for a job to end.")
        card = _Card()
        card.row("replay", "\u201cNo, the other one\u201d", "Changes the job it is doing now.")
        card.row("list", "\u201cAfter that, close the window\u201d", "Goes on the list and comes next.")
        card.row("clock", "\u201cEvery Friday at 4, make the weekly report\u201d", "Does a job at a set time. It repeats the plan back to you first.")
        card.row("eye", "\u201cTell me when the download is done\u201d", "Watches for you, on this PC and without AI.")
        col.addWidget(card)
        col.addStretch()

    def _more(self) -> None:
        col = self._page("bolt", "There is more when you want it", "None of this is needed to start. You find it all in Settings.")
        card = _Card()
        for picture, title, about, section in (
            ("phone", "Use it from your phone", "See this PC and ask for things from the sofa.", "Phone"),
            ("eye", "Show it a task", "Do something once while it watches, and it can do it again.", "Workflows"),
            ("plug", "Connect your apps", "It works inside them directly, without the mouse.", "Connectors"),
            ("brain", "Choose the AI model", "Faster, stronger, or one that runs on your own PC.", "Models"),
        ):
            b = button("Show me")
            b.setAccessibleName(f"Show me: {title}")
            b.clicked.connect(lambda _c=False, s=section: self.wanted.emit(s))
            card.row(picture, title, about, b)
        col.addWidget(card)
        col.addWidget(note("To see this again, say \u201cshow me the tour\u201d, or open it in Settings, Models."))
        col.addStretch()

    # Going through it --------------------------------------------------------------------------

    def open(self, *, ask_keys: str = "", voice_keys: str = "", spoken: list[str] | None = None) -> None:
        for label, keys in ((self.ask_keys, ask_keys), (self.voice_keys, voice_keys)):
            if keys:
                label.setText(keys)
        self.show_languages(spoken or [])
        self._open = True
        self._show(0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.next_btn.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_languages(self, mine: list[str]) -> None:
        for n, combo in enumerate(self.language_combos):
            combo.blockSignals(True)
            combo.pick(mine[n] if n < len(mine) else "")
            combo.setEnabled(n <= len(mine))
            combo.blockSignals(False)

    def turn(self, by: int) -> None:
        at = self.pages.currentIndex() + by
        if at >= self.pages.count():
            self.close()
        elif at >= 0:
            self._show(at)

    def _show(self, at: int) -> None:
        last = self.pages.count() - 1
        self.pages.setCurrentIndex(at)
        self.back_btn.setEnabled(at > 0)
        self.next_btn.setText("Start using SkyHover" if at == last else "Next")
        self.skip_btn.setVisible(at < last)
        self.dots.setText("&nbsp;".join(f'<span style="color:{ACCENT if n == at else "#c3ced9"}; font-size:17px;">\u25cf</span>' for n in range(last + 1)))
        self.dots.setAccessibleName(f"Page {at + 1} of {last + 1}")
        if self._open:
            self.announce.emit(self.reading(at))

    def reading(self, at: int) -> str:
        """The page in words, for people who hear it instead."""
        rows = [w.text() for w in self.pages.widget(at).findChildren(QLabel) if w.text() and w is not self.dots]
        words = " ".join(t if t[-1] in ".!?\u201d" else f"{t}." for t in rows)
        return f"Page {at + 1} of {self.pages.count()}. {words}"

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self.turn(1)
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.turn(-1)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and isinstance(self.focusWidget(), type(self.next_btn)):
            self.focusWidget().click()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if self._open:
            self._open = False
            self.over.emit()
