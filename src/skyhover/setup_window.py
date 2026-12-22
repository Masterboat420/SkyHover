"""The first thing a new user sees: choose an account, then start."""

from __future__ import annotations

import threading

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from . import accounts
from .settings_window import STYLE, button, note
from .theme import GOOD, INK, SEMI, SOFT, WARN, font, pixmap


class _Card(QFrame):
    def __init__(self, title: str, about: str, *buttons) -> None:
        super().__init__()
        self.setObjectName("group")
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 16, 20, 18)
        col.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(4)
        name = QLabel(title)
        name.setFont(font(17, SEMI, display=True))
        words.addWidget(name)
        self.about = note(about, 14)
        words.addWidget(self.about)
        self.status = note("", 14)
        self.status.hide()
        words.addWidget(self.status)
        row.addLayout(words, 1)
        for b in buttons:
            b.setAccessibleDescription(f"{title}. {about}")
            row.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addLayout(row)

    def say(self, text: str, color: str = SOFT) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {color};")
        self.status.setVisible(bool(text))


class SetupWindow(QWidget):
    """Emits `chosen` with "google", "claude" or "key", then `finished` with whether to control the PC."""

    chosen = Signal(str)
    finished = Signal(bool)
    keys_wanted = Signal()
    voice_wanted = Signal()
    announce = Signal(str)
    _states = Signal(str, str)
    _progress = Signal(str)
    _google_done = Signal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self.setObjectName("window")
        self.setWindowTitle("Welcome to SkyHover")
        self.setStyleSheet(STYLE)
        self.setFixedSize(QSize(660, 600))
        self._busy = False
        self._claude = "missing"
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        root.addWidget(self.pages)
        self.pages.addWidget(self._build_accounts())
        self.pages.addWidget(self._build_ready())
        self._states.connect(self._show_states)
        self._progress.connect(lambda text: (self.google.say(text), self.announce.emit(text)))
        self._google_done.connect(self._on_google_done)

    @staticmethod
    def _heading(text: str, about: str) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)
        logo = QLabel()
        logo.setPixmap(pixmap("logo", 44))
        col.addWidget(logo)
        head = QLabel(text)
        head.setFont(font(27, SEMI, display=True))
        head.setStyleSheet(f"color: {INK};")
        col.addWidget(head)
        col.addWidget(note(about, 15))
        return col

    def _build_accounts(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(34, 28, 34, 28)
        col.setSpacing(12)
        col.addLayout(self._heading("Welcome to SkyHover", "It needs an AI model to think with. Choose one to start."))
        col.addSpacing(4)
        self.google_btn = button("Continue with Google", "go")
        self.google = _Card(
            "Google",
            "Sign in with your Google account; there is a free tier. This also installs Google's Antigravity app. 18 and over.",
            self.google_btn,
        )
        self.claude_btn = button("Set up")
        self.claude = _Card("Claude", "", self.claude_btn)
        self.key_btn = button("Add a key")
        self.key = _Card("API key or a model on this PC", "Claude, Gemini, OpenAI and others, paid by use. Or Ollama and similar.", self.key_btn)
        for card in (self.google, self.claude, self.key):
            col.addWidget(card)
        col.addStretch()
        col.addWidget(note("You sign in on Google's own page. SkyHover never sees your password. Can't see the screen? Press F2 for voice guidance."))
        self.google_btn.clicked.connect(self._connect_google)
        self.claude_btn.clicked.connect(self._use_claude)
        self.key_btn.clicked.connect(self.keys_wanted)
        self._show_states("", "missing")
        return page

    def _build_ready(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(34, 28, 34, 28)
        col.setSpacing(12)
        col.addLayout(self._heading("You're connected", "SkyHover waits in the small capsule at the top of your screen."))
        col.addSpacing(4)
        self.tips = QFrame()
        self.tips.setObjectName("group")
        inner = QVBoxLayout(self.tips)
        inner.setContentsMargins(20, 14, 20, 14)
        inner.setSpacing(9)
        for text in (
            "Click the capsule and type, or press the microphone and speak.",
            "Press Esc twice at any time to stop it.",
            "Listening and speaking happen on this PC. The first start downloads about 1 GB for that; you can type meanwhile.",
        ):
            label = note(text, 14.5)
            label.setStyleSheet(f"color: {INK};")
            inner.addWidget(label)
        col.addWidget(self.tips)
        how = QLabel("How should it start?")
        how.setFont(font(16, SEMI, display=True))
        col.addSpacing(6)
        col.addWidget(how)
        self.practice_btn = button("Practice first")
        self.control_btn = button("Let it use my PC", "go")
        col.addWidget(note("Practice shows what it would do and clicks nothing. If you let it use your PC, it still asks before risky steps.", 14.5))
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.practice_btn)
        row.addWidget(self.control_btn)
        row.addStretch()
        col.addLayout(row)
        col.addStretch()
        col.addWidget(note("You can change all of this later in Settings."))
        self.practice_btn.clicked.connect(lambda: self.finished.emit(False))
        self.control_btn.clicked.connect(lambda: self.finished.emit(True))
        return page

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F2:
            self.voice_wanted.emit()
            return
        super().keyPressEvent(event)

    # What is there already -------------------------------------------------------------

    def open(self) -> None:
        self.pages.setCurrentIndex(0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.check()

    def check(self) -> None:
        """Look for accounts in the background; asking the programs takes a second."""
        threading.Thread(
            target=lambda: self._states.emit(accounts.google_state(), accounts.claude_state()), name="skyhover-accounts", daemon=True
        ).start()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and self.isActiveWindow() and self.isVisible() and not self._busy:
            self.check()  # back from a sign-in page or an installer

    def _show_states(self, google: str, claude: str) -> None:
        self._claude = claude
        if not self._busy and google:
            self.google_btn.setText("Use Google" if google == "ready" else "Continue with Google")
            self.google.say("Signed in on this PC." if google == "ready" else "", GOOD)
        self.claude_btn.setText("Use Claude Code" if claude == "ready" else "Open Claude's page")
        self.claude.about.setText(
            "For people who use Claude Code: SkyHover works with the copy you installed and signed in to yourself."
        )
        self.claude.say(
            {"ready": "Claude Code is set up on this PC.", "signed_out": "Claude Code is installed. Sign in there, then come back."}.get(claude, ""),
            GOOD if claude == "ready" else SOFT,
        )

    # Choosing ----------------------------------------------------------------------------

    def _use_claude(self) -> None:
        if self._claude == "ready":
            self.connected("claude")
        else:
            QDesktopServices.openUrl(QUrl(accounts.CLAUDE_CODE_PAGE))

    def _connect_google(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.google_btn.setEnabled(False)
        self.google.say("One moment…")

        def _work() -> None:
            try:
                accounts.connect_google(self._progress.emit)
                self._google_done.emit("")
            except accounts.SetupError as exc:
                self._google_done.emit(str(exc))
            except Exception as exc:
                self._google_done.emit(f"Something went wrong: {exc}")

        threading.Thread(target=_work, name="skyhover-google", daemon=True).start()

    def _on_google_done(self, problem: str) -> None:
        self._busy = False
        self.google_btn.setEnabled(True)
        if problem:
            self.google_btn.setText("Try again")
            self.google.say(problem, WARN)
            self.announce.emit(problem)
            return
        self.google.say("Connected.", GOOD)
        self.connected("google")
        self.raise_()
        self.activateWindow()

    def connected(self, account: str) -> None:
        self.chosen.emit(account)
        self.pages.setCurrentIndex(1)
        self.show()
        self.announce.emit("You're connected. How should it start? Use Tab to choose between practising and letting it use your PC, then press Space.")

