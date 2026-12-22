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
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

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
QTextEdit, QListWidget#items {{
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
        self._voice()
        self._privacy()
        self._workflows()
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

    _icons: tuple[str, ...] = ("helper", "cursor", "mic", "brain", "replay", "list", "key")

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
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(body)
            self.stack.addWidget(area)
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
        col.addWidget(g)
        g = Group()
        self.vision_combo = Combo("How it reads the screen", 290)
        self.vision_combo.addItem("Text first, faster", "auto")
        self.vision_combo.addItem("Always use a screenshot", "always")
        g.row("How it reads the screen", "", self.vision_combo)
        self.display_combo = Combo("Monitor", 290)
        g.row("Monitor", "", self.display_combo)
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
        self.refresh_mic_btn = button("Refresh list")
        self.test_mic_btn = button("Test")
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
        g.row("Read answers and questions aloud", "Finished actions stay silent.", self.tts_switch)
        self.voice_combo = Combo("Voice", 200)
        for kind, letter in (("Female", "F"), ("Male", "M")):
            for n in range(1, 6):
                self.voice_combo.addItem(f"{kind} {n}", f"{letter}{n}")
        self.voice_combo.addItem("Windows voice", "windows")
        self.hear_btn = button("Hear it")
        g.row("Voice", "Speaks English and French.", self.hear_btn, self.voice_combo)
        self.speed_combo = Combo("Speaking speed", 200)
        for label, speed in (("Slow", 0.85), ("Normal", 1.05), ("Fast", 1.35), ("Very fast", 1.7)):
            self.speed_combo.addItem(label, speed)
        g.row("Speed", "", self.speed_combo)
        col.addWidget(g)
        self.say_status = note("Both speaking and listening happen on this PC.")
        self.say_status.setContentsMargins(4, 0, 0, 0)
        col.addWidget(self.say_status)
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
        col.addWidget(note("A workflow replays saved steps without using a model.", 14))
        self.wf_list = QListWidget()
        self.wf_list.setObjectName("items")
        self.wf_list.setFont(font(14.5))
        self.wf_list.setAccessibleName("Saved workflows")
        col.addWidget(self.wf_list, 1)
        self.wf_empty = note("Nothing saved yet. Run a task, then choose Save last task here or type /save and a name.", 14)
        col.addWidget(self.wf_empty)
        row = QHBoxLayout()
        self.run_wf_btn = button("Run", "go")
        self.save_wf_btn = button("Save last task…")
        self.del_wf_btn = button("Delete")
        row.addWidget(self.run_wf_btn)
        row.addWidget(self.save_wf_btn)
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

