"""Settings window: everything that does not need to be in view while you work."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import languages
from .config import API_KEY_ENV_VARS, FREEFALL_EXE, FREEFALL_WINDOWS_EXE
from .theme import ACCENT, GOOD, INK, MEDIUM, SEMI, SOFT, Switch, font, icon, pixmap

STYLE = f"""
QWidget#window {{ background: #eef2f6; }}
QWidget {{ color: {INK}; }}
QToolTip {{ background: #ffffff; color: {INK}; border: 1px solid #c9d3dd; padding: 6px; }}
QListWidget#nav {{ background: transparent; border: none; outline: none; }}
QListWidget#nav::item {{ padding: 0 10px; border-radius: 9px; margin: 1px 0; }}
QListWidget#nav::item:hover {{ background: rgba(14, 42, 72, 16); }}
QListWidget#nav::item:selected {{ background: {ACCENT}; color: white; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QFrame#group {{ background: #ffffff; border: 1px solid #dbe2e9; border-radius: 13px; }}
QFrame#line {{ background: #e8edf2; border: none; }}
QComboBox, QLineEdit {{
    background: #f4f7fa; border: 1px solid #cfd8e1; border-radius: 8px; padding: 6px 10px; min-height: 20px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QComboBox:hover, QLineEdit:hover {{ border-color: #aebccb; }}
QComboBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox QAbstractItemView {{
    background: #ffffff; border: 1px solid #cfd8e1; outline: none; padding: 4px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QPushButton {{ background: #ffffff; border: 1px solid #cfd8e1; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ background: #f4f7fa; border-color: #aebccb; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #8b98a5; }}
QPushButton#go {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QPushButton#go:hover {{ background: #0067e0; }}
QTextEdit, QPlainTextEdit, QListWidget#items {{
    background: #ffffff; border: 1px solid #dbe2e9; border-radius: 13px; padding: 8px; outline: none;
}}
QListWidget#items::item {{ padding: 9px 8px; border-radius: 8px; }}
QListWidget#items::item:selected {{ background: #e3f0ff; color: {INK}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #c3cdd7; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
"""


class Combo(QComboBox):
    """A combo box with our own arrow, that ignores the scroll wheel unless it is open."""

    def __init__(self, name: str = "", width: int = 250) -> None:
        super().__init__()
        self.setFont(font(14))
        self.setAccessibleName(name)
        self.setFixedWidth(width)
        self._arrow = QLabel(self)
        self._arrow.setPixmap(pixmap("down", 16, SOFT))
        self._arrow.setFixedSize(16, 16)
        self._arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._arrow.setStyleSheet("background: transparent;")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrow.move(self.width() - 25, (self.height() - 16) // 2)

    def wheelEvent(self, event) -> None:
        event.ignore()

    def pick(self, data) -> bool:
        index = self.findData(data)
        if index >= 0:
            self.setCurrentIndex(index)
        return index >= 0


def button(text: str, name: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setFont(font(14, MEDIUM))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setAutoDefault(False)
    return b


class Page(QScrollArea):
    """A page that is as tall as its text needs at this width. Otherwise a small window cuts lines off."""

    def __init__(self, body: QWidget) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(body)
        body.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self._fit()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        body = self.widget()
        need = body.layout().heightForWidth(self.viewport().width())
        if need > 0 and need != body.minimumHeight():
            body.setMinimumHeight(need)


def note(text: str, px: float = 13) -> QLabel:
    label = QLabel(text)
    label.setFont(font(px))
    label.setStyleSheet(f"color: {SOFT};")
    label.setWordWrap(True)
    return label


class Group(QFrame):
    """A white card of settings rows."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("group")
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(16, 3, 16, 3)
        self._col.setSpacing(0)
        self._first = True

    def row(self, title: str, about: str = "", *controls: QWidget) -> QWidget:
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if not self._first:
            line = QFrame()
            line.setObjectName("line")
            line.setFixedHeight(1)
            outer.addWidget(line)
        self._first = False
        row = QHBoxLayout()
        row.setContentsMargins(0, 11, 0, 11)
        row.setSpacing(9)
        words = QVBoxLayout()
        words.setSpacing(2)
        name = QLabel(title)
        name.setFont(font(14.5, MEDIUM))
        words.addWidget(name)
        holder.about = note(about)  # type: ignore[attr-defined]
        holder.about.setVisible(bool(about))
        words.addWidget(holder.about)
        row.addLayout(words, 1)
        for control in controls:
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            if not control.accessibleName() and not isinstance(control, QPushButton):
                control.setAccessibleName(title)
            control.setAccessibleDescription(" ".join(filter(None, (title if isinstance(control, QPushButton) else "", about))))
        outer.addLayout(row)
        self._col.addWidget(holder)
        return holder


class SettingsWindow(QWidget):
    """Widgets only: `SkyHoverUI` fills them in and connects them."""

    shown = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setObjectName("window")
        self.setWindowTitle("SkyHover Settings")
        self.setStyleSheet(STYLE)
        self.resize(900, 660)
        self.setMinimumSize(780, 520)
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 16, 0, 0)
        root.setSpacing(14)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFont(font(14.5, MEDIUM))
        self.nav.setFixedWidth(186)
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setAccessibleName("Settings sections")
        root.addWidget(self.nav)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        self.sections: dict[str, int] = {}
        self._models()
        self._behaviour()
        self._jobs()
        self._watch()
        self._voice()
        self._phone()
        self._connectors()
        self._privacy()
        self._workflows()
        self._usage()
        self._activity()
        self._keys()
        self.nav.currentRowChanged.connect(self._show_page)
        self.nav.setCurrentRow(0)

    def open(self, section: str = "") -> None:
        if section in self.sections:
            self.nav.setCurrentRow(self.sections[section])
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.shown.emit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.shown.emit()

    def _show_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, name in enumerate(self._icons):
            self.nav.item(i).setIcon(icon(name, 18, "#ffffff" if i == index else SOFT))

    _icons: tuple[str, ...] = ("helper", "cursor", "clock", "eye", "mic", "phone", "plug", "brain", "replay", "chart", "list", "key")

    def _page(self, title: str, *, scroll: bool = True) -> QVBoxLayout:
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(8, 6, 26, 24)
        col.setSpacing(14)
        head = QLabel(title)
        head.setFont(font(24, SEMI, display=True))
        col.addWidget(head)
        self.sections[title] = self.stack.count()
        item = QListWidgetItem(title)
        item.setSizeHint(QSize(0, 40))
        self.nav.addItem(item)
        if scroll:
            self.stack.addWidget(Page(body))
        else:
            self.stack.addWidget(body)
        return col

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setFont(font(14.5, SEMI))
        label.setContentsMargins(4, 8, 0, 0)
        return label

    def _models(self) -> None:
        col = self._page("Models")
        g = Group()
        self.model_combo = Combo("Main model", 290)
        g.row("Main model", "Plans the work and controls your PC.", self.model_combo)
        self.hard_model_combo = Combo("Model for hard jobs", 290)
        g.row(
            "For hard jobs",
            "Takes over when a job is demanding or the main model gets stuck. Uses more of your plan.",
            self.hard_model_combo,
        )
        self.helpers_switch = Switch(name="Use helpers")
        g.row(
            "Use helpers",
            "The main model can send helpers to look things up online while it works. Quick tasks go straight to the helper model.",
            self.helpers_switch,
        )
        self.sub_model_combo = Combo("Helper model", 290)
        self.sub_model_row = g.row("Helper model", "", self.sub_model_combo)
        self.max_helpers_combo = Combo("Helpers at once", 90)
        for n in range(1, 5):
            self.max_helpers_combo.addItem(str(n), n)
        self.max_helpers_row = g.row("Helpers at once", "More helpers use more of your plan.", self.max_helpers_combo)
        col.addWidget(g)
        g = Group()
        self.context_btn = button("New conversation")
        self.context_row = g.row("Conversation", "", self.context_btn)
        col.addWidget(g)
        col.addWidget(self._heading("Connections"))
        g = Group()
        self.fusion_btn = button("Connect")
        self.fusion_row = g.row("Autodesk Fusion", "", self.fusion_btn)
        col.addWidget(g)
        col.addWidget(self._heading("Add a model"))
        g = Group()
        self.custom_label = QLineEdit()
        self.custom_label.setPlaceholderText("Name, e.g. Llama Vision")
        self.custom_spec = QLineEdit()
        self.custom_spec.setPlaceholderText("provider:model, e.g. ollama:llama3.2-vision")
        self.add_model_btn = button("Add")
        for edit in (self.custom_label, self.custom_spec):
            edit.setFont(font(14))
            edit.setFixedWidth(290)
        g.row("Name", "", self.custom_label)
        self.custom_row = g.row("Model", "", self.custom_spec, self.add_model_btn)
        col.addWidget(g)
        col.addWidget(self._heading("Installed apps SkyHover can use without a key"))
        self.cli_group = Group()
        self.accounts_btn = button("Set up")
        self.cli_group.row("Accounts", "Sign in, or switch between Google, Claude Code and an API key.", self.accounts_btn)
        col.addWidget(self.cli_group)
        g = Group()
        self.tour_btn = button("Show me")
        g.row("Tour of SkyHover", "What it can do, in six short pages.", self.tour_btn)
        col.addWidget(g)
        col.addStretch()

    def _behaviour(self) -> None:
        col = self._page("Behaviour")
        g = Group()
        self.mode_combo = Combo("What it does", 290)
        for label, mode in (
            ("Practice: show, don't click", "dry-run"),
            ("Control my PC", "drive"),
            ("Guide me: point things out", "guide"),
            ("Work in one app in the background", "background"),
        ):
            if mode != "background" or (FREEFALL_EXE.is_file() and FREEFALL_WINDOWS_EXE.is_file()):
                self.mode_combo.addItem(label, mode)
        g.row("What it does", "", self.mode_combo)
        self.app_edit = QLineEdit()
        self.app_edit.setFont(font(14))
        self.app_edit.setPlaceholderText("notepad")
        self.app_edit.setFixedWidth(290)
        self.app_row = g.row("Background app", "Experimental. Needs freefall-windows.exe.", self.app_edit)
        self.safety_switch = Switch(name="Ask before risky steps")
        g.row(
            "Ask before risky steps",
            "Asks before deleting, closing, sending and similar steps. When off, most of them just happen.",
            self.safety_switch,
        )
        self.screen_combo = Combo("Show me on the screen", 290)
        for label, value in (("When it isn't sure", "unsure"), ("Before every change", "always"), ("Never", "never")):
            self.screen_combo.addItem(label, value)
        g.row(
            "Show me on the screen",
            "Rings what it means and asks, for example when two things have the same name. Clicks still reach your program.",
            self.screen_combo,
        )
        self.hands_switch = Switch(name="Its own mouse and keyboard")
        g.row(
            "Its own mouse and keyboard",
            "Keep working in another window while it does a job. When a program needs the real mouse, it borrows yours for a moment.",
            self.hands_switch,
        )
        self.start_switch = Switch(name="Start with Windows")
        self.start_row = g.row("Start with Windows", "Opens quietly after you sign in, with the microphone off.", self.start_switch)
        col.addWidget(g)
        g = Group()
        self.vision_combo = Combo("How it reads the screen", 290)
        self.vision_combo.addItem("Text first, faster", "auto")
        self.vision_combo.addItem("Always use a screenshot", "always")
        g.row("How it reads the screen", "", self.vision_combo)
        self.check_combo = Combo("Check the result", 290)
        for label, value in (("After bigger jobs", "auto"), ("After every job", "always"), ("Never", "never")):
            self.check_combo.addItem(label, value)
        g.row("Check the result", "Looks at the screen once more before it says done. That takes a few seconds.", self.check_combo)
        self.display_combo = Combo("Monitor", 290)
        g.row("Monitor", "", self.display_combo)
        self.stay_switch = Switch(name="Stay on this monitor")
        self.stay_row = g.row(
            "Stay on this monitor",
            "It looks at and works on this monitor only. It asks before it moves a window over from another one.",
            self.stay_switch,
        )
        self.capture_switch = Switch(name="Hide SkyHover from recordings")
        g.row(
            "Hide SkyHover from recordings",
            "Keeps it out of all screenshots and videos. NVIDIA refuses to record at all while this is on.",
            self.capture_switch,
        )
        col.addWidget(g)
        g = Group()
        for keys, what in (
            ("Ctrl + Alt + Space", "Ask"),
            ("Ctrl + Shift + Space", "Speak"),
            ("Esc, Esc", "Stop"),
            ("Ctrl + Alt + 1 to 5", "Run a saved workflow"),
        ):
            label = QLabel(keys)
            label.setFont(font(14))
            label.setStyleSheet(f"color: {SOFT};")
            g.row(what, "", label)
            if what == "Ask":
                self.ask_keys = label
            elif what == "Speak":
                self.voice_keys = label
        col.addWidget(self._heading("Shortcuts"))
        col.addWidget(g)
        col.addStretch()

    @staticmethod
    def _rows_card() -> tuple[QFrame, QVBoxLayout]:
        """A white card whose rows change while the window is open."""
        card = QFrame()
        card.setObjectName("group")
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 3, 16, 3)
        box.setSpacing(0)
        return card, box

    def _jobs(self) -> None:
        col = self._page("Jobs")
        col.addWidget(self._heading("Waiting"))
        self.waiting_card, self.waiting_box = self._rows_card()
        col.addWidget(self.waiting_card)
        self.waiting_note = note("Ask for something while SkyHover is busy, and it waits its turn here.")
        col.addWidget(self.waiting_note)
        self.go_list_btn = button("Go on with the list", "go")
        row = QHBoxLayout()
        row.addWidget(self.go_list_btn)
        row.addStretch()
        col.addLayout(row)
        col.addWidget(self._heading("I'll tell you when"))
        self.waits_card, self.waits_box = self._rows_card()
        col.addWidget(self.waits_card)
        self.waits_note = note("Say \u201ctell me when the export is done\u201d with that window in front. Your PC checks every few seconds, without AI, until SkyHover is closed.")
        col.addWidget(self.waits_note)
        col.addWidget(self._heading("At a set time"))
        self.plans_card, self.plans_box = self._rows_card()
        col.addWidget(self.plans_card)
        g = Group()
        self.plan_edit = QLineEdit()
        self.plan_edit.setFont(font(14))
        self.plan_edit.setPlaceholderText("Every Friday at 4, make the weekly report")
        self.plan_edit.setMinimumWidth(330)
        self.add_plan_btn = button("Add", "go")
        self.plan_row = g.row("Add one", "Or just say it.", self.plan_edit, self.add_plan_btn)
        col.addWidget(g)
        col.addWidget(note(
            "Look-ups on the web run in the background. Everything else needs the mouse, so it waits until you have stepped away, or asks. "
            "The PC has to be on and unlocked. Risky steps still need your yes, and no answer means no."
        ))  # fmt: skip
        col.addStretch()

    def _watch(self) -> None:
        col = self._page("Watch")
        col.addWidget(note(
            "SkyHover can point out a mistake before you ask, such as a wrong label or a sum that is off. Your PC does the watching. "
            "Only when something changed and you pause does your AI service get one picture of that window.", 14
        ))  # fmt: skip
        g = Group()
        self.watch_switch = Switch(name="Watch my work")
        g.row("Watch my work", "Shows one quiet line on the pill. It changes nothing by itself.", self.watch_switch)
        self.watch_edit = QLineEdit()
        self.watch_edit.setFont(font(14))
        self.watch_edit.setPlaceholderText("qgis, excel")
        self.watch_edit.setFixedWidth(230)
        self.watch_add_btn = button("Add the last one I used")
        g.row("Only in these programs", "Password programs and private browser windows are never looked at.", self.watch_edit, self.watch_add_btn)
        self.watch_combo = Combo("Model that watches", 290)
        g.row("Model that watches", "Small models use less, but miss more.", self.watch_combo)
        col.addWidget(g)
        col.addWidget(self._heading("Power mode"))
        g = Group()
        self.power_switch = Switch(name="Power mode")
        self.power_row = g.row(
            "Power mode",
            "Answers sooner, because a picture goes along with every request. In the programs above, it looks within seconds and checks "
            "twice before it says something. Uses much more.",
            self.power_switch,
        )
        self.power_combo = Combo("Model in power mode", 290)
        g.row("Model in power mode", "", self.power_combo)
        self.power_time_combo = Combo("Ends after", 290)
        for minutes in (15, 30, 60, 120):
            self.power_time_combo.addItem(f"{minutes} minutes" if minutes < 60 else f"{minutes // 60} hour{'s' if minutes > 60 else ''}", minutes)
        g.row("Ends after", "Also at your daily limit, and when you step away for 5 minutes.", self.power_time_combo)
        col.addWidget(g)
        col.addStretch()

    def _usage(self) -> None:
        col = self._page("Usage")
        g = Group()
        self.today_row = g.row("Today", "Nothing yet")
        self.week_row = g.row("Last 7 days", "Nothing yet")
        self.limit_combo = Combo("Daily limit for what it does by itself", 230)
        for label, value in (("50 requests", 50), ("200 requests", 200), ("500 requests", 500), ("1,500 requests", 1500), ("No limit", 0)):
            self.limit_combo.addItem(label, value)
        self.limit_row = g.row("Daily limit for what it does by itself", "For watching, power mode and scheduled jobs. What you ask for always runs.", self.limit_combo)
        col.addWidget(g)
        col.addWidget(self._heading("Last 7 days, by model"))
        self.usage_card, self.usage_box = self._rows_card()
        col.addWidget(self.usage_card)
        col.addWidget(note(
            "Counted on this PC. Only numbers are kept, never what was asked. With a plan such as Claude Pro or Google AI, you don't pay the list "
            "price: requests count towards the plan's limits, and those services don't say by how much."
        ))  # fmt: skip
        self.clear_usage_btn = button("Start counting again")
        row = QHBoxLayout()
        row.addWidget(self.clear_usage_btn)
        row.addStretch()
        col.addLayout(row)
        col.addStretch()

    def _voice(self) -> None:
        col = self._page("Voice")
        g = Group()
        self.mic_combo = Combo("Microphone", 330)
        g.row("Microphone", "", self.mic_combo)
        self.hands_free_switch = Switch(name="Send when I pause")
        g.row(
            "Send when I pause",
            "Keeps listening and sends each request when you stop talking. When off, press the microphone again to send.",
            self.hands_free_switch,
        )
        self.ahead_switch = Switch(name="Start while I'm talking")
        self.ahead_row = g.row(
            "Start while I'm talking",
            "Thinks ahead at each short pause, but only acts once you finish. Opening an app or scrolling may happen "
            "sooner. Faster, and uses more of your plan.",
            self.ahead_switch,
        )
        self.cut_switch = Switch(name="Let me cut in")
        g.row(
            "Let me cut in",
            "While the microphone is open, talk over SkyHover and it stops to listen. Works best with headphones or on your phone, "
            "because loud speakers can drown you out.",
            self.cut_switch,
        )
        self.wake_switch = Switch(name="Wake it by name")
        self.wake_teach_btn = button("Teach it my voice")
        self.wake_row = g.row(
            "Wake it by name (trial)",
            "Say \u201cSkyHover\u201d and then what you want. It listens on this PC all the time, and sends nothing until it hears its name. "
            "Then keep talking: it takes one request after another until you say \u201cthat\u2019s all\u201d or are quiet for 20 seconds.",
            self.wake_teach_btn, self.wake_switch,
        )
        self.refresh_mic_btn = button("Refresh list")
        self.test_mic_btn = button("Test")
        self.language_combos = [Combo(name, 200) for name in ("The language you speak most", "Second language", "Third language")]
        for n, combo in enumerate(self.language_combos):
            combo.addItem("None" if n else "Any language", "")
            for code, (name, _letters) in languages.KNOWN.items():
                combo.addItem(name, code)
        g.row(
            "I speak",
            "So that what you say doesn't come out as Russian or Greek, for example. SkyHover can hear 25 languages.",
            self.language_combos[0],
        )
        self.more_languages_row = g.row("I also speak", "Only what you really use with SkyHover.", *self.language_combos[1:])
        self.names_edit = QLineEdit()
        self.names_edit.setFont(font(14))
        self.names_edit.setFixedWidth(330)
        self.names_edit.setPlaceholderText("Dana Smith, Harbour Studio")
        g.row("Names to listen for", "People, projects and programs you talk about. Separate them with commas.", self.names_edit)
        self.test_row = g.row("Test the microphone", "Records for 1.5 seconds.", self.refresh_mic_btn, self.test_mic_btn)
        col.addWidget(g)
        self.voice_status = note("Speech is recognised on this PC. Getting the speech model ready…")
        self.voice_status.setContentsMargins(4, 0, 0, 0)
        col.addWidget(self.voice_status)
        col.addWidget(self._heading("How it speaks"))
        g = Group()
        self.guide_switch = Switch(name="Voice guidance")
        g.row(
            "Voice guidance",
            "For using the PC without seeing the screen. Reads everything aloud, says what happened after each request, "
            "listens for your answers and asks before risky steps.",
            self.guide_switch,
        )
        self.tts_switch = Switch(name="Read answers and questions aloud")
        self.reader_switch = Switch(name="Speak through my screen reader")
        g.row(
            "Speak through my screen reader",
            "While NVDA or JAWS is running, it reads what SkyHover says, in its voice and on a braille display.",
            self.reader_switch,
        )
        g.row("Read answers and questions aloud", "Finished actions stay silent.", self.tts_switch)
        self.voice_combo, self.french_combo = Combo("English voice", 230), Combo("French voice", 230)
        for combo, warm in (
            (self.voice_combo, (("Anna, British, warm", "anna"), ("Vera, British, warm", "vera"))),
            (self.french_combo, (("Estelle, warm", "estelle"),)),
        ):
            for label, name in warm:
                combo.addItem(label, name)
            for kind, letter in (("Female", "F"), ("Male", "M")):
                for n in range(1, 6):
                    combo.addItem(f"{kind} {n}", f"{letter}{n}")
            combo.addItem("Windows voice", "windows")
        self.hear_btn, self.hear_french_btn = button("Hear it"), button("Hear it")
        g.row("English voice", "", self.hear_btn, self.voice_combo)
        g.row("French voice", "", self.hear_french_btn, self.french_combo)
        self.speed_combo = Combo("Speaking speed", 200)
        for label, speed in (("Slow", 0.85), ("Normal", 1.05), ("Fast", 1.35), ("Very fast", 1.7)):
            self.speed_combo.addItem(label, speed)
        g.row("Speed", "", self.speed_combo)
        col.addWidget(g)
        self.say_status = note("Both speaking and listening happen on this PC.")
        self.say_status.setContentsMargins(4, 0, 0, 0)
        col.addWidget(self.say_status)
        col.addStretch()

    def _connectors(self) -> None:
        col = self._page("Connectors")
        col.addWidget(note(
            "Connectors (MCP) let SkyHover do things in a program directly, without the mouse, so you can go on working meanwhile. "
            "They work with every model. Add only connectors you trust: they run on this PC with your rights.", 14
        ))  # fmt: skip
        self.connectors_group = QFrame()
        self.connectors_group.setObjectName("group")
        self.connectors_box = QVBoxLayout(self.connectors_group)
        self.connectors_box.setContentsMargins(16, 3, 16, 3)
        self.connectors_box.setSpacing(0)
        col.addWidget(self.connectors_group)
        g = Group()
        self.connector_name = QLineEdit()
        self.connector_name.setPlaceholderText("Blender")
        self.connector_text = QLineEdit()
        self.connector_text.setPlaceholderText("Its address, command or settings")
        for edit, width in ((self.connector_name, 150), (self.connector_text, 300)):
            edit.setFont(font(14))
            edit.setFixedWidth(width)
        self.connector_name.setAccessibleName("Name of the connector")
        self.connector_text.setAccessibleName("Address, command or settings of the connector")
        self.add_connector_btn = button("Add", "go")
        g.row("Add one", "Paste what its maker gives you.", self.connector_name, self.connector_text, self.add_connector_btn)
        self.import_connectors_btn = button("Import")
        g.row(
            "Import from other apps", "Takes over connectors set up in Claude, Claude Code, Codex, Gemini, Antigravity or Cursor.",
            self.import_connectors_btn,
        )  # fmt: skip
        col.addWidget(g)
        self.connector_note = note("")
        col.addWidget(self.connector_note)
        col.addWidget(note("Keys that a connector needs are stored unencrypted in .skyhover in your user folder."))
        col.addStretch()

    def _phone(self) -> None:
        col = self._page("Phone")
        g = Group()
        self.phone_switch = Switch(name="Phone control")
        g.row(
            "Phone control",
            "See this PC's screen, ask for things, answer questions and stop a job from your phone. It works over your own "
            "Tailscale network, which is free for personal use, and never over the open internet.",
            self.phone_switch,
        )
        self.phone_touch_switch = Switch(name="Let phones use the mouse and keyboard")
        self.phone_touch_row = g.row(
            "Let phones use the mouse and keyboard",
            "A touch pauses the job, and you hand it back when you're done.",
            self.phone_touch_switch,
        )
        self.add_phone_btn = button("Add a phone")
        self.phone_add_row = g.row("Add a phone", "Install Tailscale on the phone too, with the same sign-in.", self.add_phone_btn)
        col.addWidget(g)
        line = QHBoxLayout()
        line.setContentsMargins(4, 0, 0, 0)
        self.phone_status = note("")
        self.phone_link_btn = button("Try again")
        self.phone_link_btn.setVisible(False)
        line.addWidget(self.phone_status, 1)
        line.addWidget(self.phone_link_btn)
        col.addLayout(line)
        self.phone_code_box = QFrame()
        self.phone_code_box.setObjectName("group")
        row = QHBoxLayout(self.phone_code_box)
        row.setContentsMargins(16, 16, 16, 16)
        row.setSpacing(18)
        self.phone_code = QLabel()
        self.phone_code.setFixedSize(232, 232)
        self.phone_code.setAccessibleName("Code to scan with the phone's camera")
        row.addWidget(self.phone_code)
        row.addWidget(note(
            "Scan this with your phone's camera and open the page.\n\nThen say yes here on the PC, if both show the same number.\n\n"
            "The code works once, for 3 minutes."
        ), 1)  # fmt: skip
        self.phone_code_box.setVisible(False)
        col.addWidget(self.phone_code_box)
        self.phones_group = QFrame()
        self.phones_group.setObjectName("group")
        self.phones_box = QVBoxLayout(self.phones_group)
        self.phones_box.setContentsMargins(16, 3, 16, 3)
        self.phones_box.setSpacing(0)
        col.addWidget(self.phones_group)
        col.addWidget(self._heading("Safety"))
        g = Group()
        self.new_app_combo = Combo("Ask before a job uses another program", 220)
        for label, value in (("For jobs from a phone", "phone"), ("Always", "always"), ("Never", "never")):
            self.new_app_combo.addItem(label, value)
        g.row(
            "Ask before a job uses another program",
            "Once for each program and job. Programs that hold passwords are always asked about.",
            self.new_app_combo,
        )
        col.addWidget(g)
        col.addWidget(note(
            "The PC has to stay on and unlocked, so SkyHover keeps it from going to sleep while this is on. Password programs are "
            "covered in the picture. Tailscale lists this PC's name in a public register of secure addresses; rename the PC in "
            "Tailscale first if its name is private."
        ))  # fmt: skip
        col.addStretch()

    def _privacy(self) -> None:
        col = self._page("Memory and privacy")
        g = Group()
        self.memory_switch = Switch(name="Remember between tasks")
        g.row(
            "Remember between tasks",
            "Keeps short notes about past tasks and the job you are on, even after you close SkyHover. Stored on this "
            "PC, and sent to your model with each request.",
            self.memory_switch,
        )
        self.view_memory_btn = button("View")
        self.clear_memory_btn = button("Clear")
        self.memory_row = g.row("Saved notes", "", self.view_memory_btn, self.clear_memory_btn)
        col.addWidget(g)
        g = Group()
        self.back_switch = Switch(name="Keep a way back")
        g.row(
            "Keep a way back",
            "Notes where your files are before a job, and copies the document you have open, so you can say \u201cundo\u201d. Kept on this "
            "PC for up to 7 days.",
            self.back_switch,
        )
        self.undo_btn = button("Undo last job")
        self.clear_undo_btn = button("Clear")
        g.row("Earlier versions", "", self.undo_btn, self.clear_undo_btn)
        col.addWidget(g)
        g = Group()
        self.cache_switch = Switch(name="Screen cache")
        g.row(
            "Screen cache",
            "Keeps the text of your recent windows in memory so requests start faster. Never saved to disk, and sent "
            "only with a request. Password windows are skipped.",
            self.cache_switch,
        )
        self.view_cache_btn = button("View")
        self.clear_cache_btn = button("Clear")
        g.row("Recent screens", "", self.view_cache_btn, self.clear_cache_btn)
        self.blocked_edit = QLineEdit()
        self.blocked_edit.setFont(font(14))
        self.blocked_edit.setFixedWidth(330)
        g.row("Apps it never reads", "Separate names with commas.", self.blocked_edit)
        col.addWidget(g)
        col.addStretch()

    def _workflows(self) -> None:
        col = self._page("Workflows", scroll=False)
        col.addWidget(note(
            "A workflow replays saved steps without using a model. Show SkyHover a task once, or save one it has just done. Passwords, "
            "private windows and pictures are never kept.", 14
        ))
        self.wf_list = QListWidget()
        self.wf_list.setObjectName("items")
        self.wf_list.setFont(font(14.5))
        self.wf_list.setAccessibleName("Saved workflows")
        col.addWidget(self.wf_list, 1)
        self.wf_empty = note("Nothing saved yet. Run a task, then choose Save last task here or type /save and a name.", 14)
        col.addWidget(self.wf_empty)
        self.wf_steps = QPlainTextEdit()
        self.wf_steps.setFont(font(13.5))
        self.wf_steps.setAccessibleName("Steps of the selected workflow, one on each line")
        self.wf_steps.setFixedHeight(170)
        self.wf_steps.setVisible(False)
        col.addWidget(self.wf_steps)
        self.wf_note = note("")
        col.addWidget(self.wf_note)
        row = QHBoxLayout()
        self.run_wf_btn = button("Run", "go")
        self.teach_btn = button("Show it a task…")
        self.save_wf_btn = button("Save last task…")
        self.save_steps_btn = button("Save steps")
        self.save_steps_btn.setEnabled(False)
        self.del_wf_btn = button("Delete")
        row.addWidget(self.run_wf_btn)
        row.addWidget(self.teach_btn)
        row.addWidget(self.save_wf_btn)
        row.addWidget(self.save_steps_btn)
        row.addStretch()
        row.addWidget(self.del_wf_btn)
        col.addLayout(row)

    def _activity(self) -> None:
        col = self._page("Activity", scroll=False)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(font(13.5))
        self.log_view.setAccessibleName("Activity log")
        self.log_view.document().setMaximumBlockCount(2000)
        col.addWidget(self.log_view, 1)

    def _keys(self) -> None:
        col = self._page("Keys")
        col.addWidget(note("Only needed for direct API models. Stored unencrypted in .skyhover in your user folder.", 14))
        g = Group()
        self.key_edits: dict[str, QLineEdit] = {}
        names = {"ANTHROPIC": "Anthropic", "OPENAI": "OpenAI", "GEMINI": "Gemini", "OPENROUTER": "OpenRouter", "DEEPSEEK": "DeepSeek"}
        for var in API_KEY_ENV_VARS:
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("Not set")
            self.key_edits[var] = edit
            g.row(names.get(var.split("_")[0], var), "", edit)
        col.addWidget(g)
        col.addWidget(self._heading("Local models"))
        g = Group()
        self.local_url_edit = QLineEdit()
        self.ollama_url_edit = QLineEdit()
        g.row("Local server address", "llama.cpp, LM Studio or vLLM", self.local_url_edit)
        g.row("Ollama address", "", self.ollama_url_edit)
        col.addWidget(g)
        for edit in (*self.key_edits.values(), self.local_url_edit, self.ollama_url_edit):
            edit.setFont(font(14))
            edit.setFixedWidth(330)
        row = QHBoxLayout()
        self.keys_status = note("", 14)
        self.keys_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.save_keys_btn = button("Save", "go")
        row.addWidget(self.keys_status, 1)
        row.addWidget(self.save_keys_btn)
        col.addLayout(row)
        col.addStretch()

    def show_clis(self, found: dict[str, str | None]) -> None:
        for key, name in (("claude-code", "Claude Code"), ("antigravity", "Google Antigravity"), ("codex", "Codex")):
            path = found.get(key)
            state = QLabel("Installed" if path else "Not found")
            state.setFont(font(14, MEDIUM))
            state.setStyleSheet(f"color: {GOOD if path else SOFT};")
            state.setToolTip(path or "")
            self.cli_group.row(name, "", state)

