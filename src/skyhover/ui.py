"""Floating Windows pill bar, Approval Card, Workflows drawer, and tray icon."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import threading
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from freefall.capture.displays_win import list_displays

from .config import (
    API_KEY_ENV_VARS,
    KEYS_PATH,
    LOGO_ICO_PATH,
    LOGO_PNG_PATH,
    SkyHoverSettings,
    VALID_MODES,
    apply_api_keys_to_env,
    load_api_keys,
    save_api_keys,
)
from .engine import EngineCallbacks, OverlayShape, SkyHoverEngine
from .overlay import ScreenOverlay
from .providers import detect_installed_clis, is_warm_cli_provider
from .voice import ContinuousVoiceListener, VoiceRecorder, diagnose_recording, list_input_devices, test_microphone
from .workflows import WorkflowStore

_VOICE_STOP_PHRASES = frozenset({"stop", "cancel", "abort", "never mind", "nevermind", "pause", "shut up"})
MOD_ALT = 0x0001
WF_HOTKEY_BASE = 0x4300

WM_HOTKEY = 0x0312
HOTKEY_ID = 0x4242
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_SPACE = 0x20

BAR_STYLE = """
QWidget#pillBar, QWidget#approvalCard, QWidget#drawer {
    background-color: rgba(15, 20, 30, 240);
    border: 1px solid #2b3a55;
    border-radius: 14px;
    color: #e6eefc;
    font-family: "Segoe UI";
    font-size: 12px;
}
QLineEdit, QComboBox, QTextEdit, QListWidget {
    background-color: #161f30;
    border: 1px solid #2f405f;
    border-radius: 8px;
    color: #eef4ff;
    padding: 5px 8px;
    font-size: 12px;
}
QLineEdit:focus, QComboBox:focus {
    border-color: #38bdf8;
}
QPushButton {
    background-color: #1c273d;
    border: 1px solid #304261;
    border-radius: 8px;
    color: #e6eefc;
    padding: 5px 10px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #263552;
}
QPushButton#primaryBtn {
    background-color: #0ea5e9;
    border-color: #38bdf8;
    color: #07101d;
}
QPushButton#stopBtn {
    background-color: #dc2626;
    border-color: #f87171;
    color: #ffffff;
}
QPushButton#allowBtn {
    background-color: #10b981;
    border-color: #34d399;
    color: #05140e;
}
QPushButton#denyBtn {
    background-color: #b91c1c;
    border-color: #f87171;
    color: #ffffff;
}
QPushButton#yoloBtn {
    background-color: #b45309;
    border-color: #fbbf24;
    color: #fffbeb;
}
QPushButton#safetyBtn {
    background-color: #065f46;
    border-color: #34d399;
    color: #ecfdf5;
}
QPushButton#memOnBtn {
    background-color: #6d28d9;
    border-color: #a78bfa;
    color: #f5f3ff;
}
QPushButton#tiersOnBtn {
    background-color: #0f766e;
    border-color: #2dd4bf;
    color: #f0fdfa;
}
QPushButton#recBtn {
    background-color: #e11d48;
    border-color: #fb7185;
    color: #ffffff;
}
QProgressBar {
    background-color: #161f30;
    border: none;
    border-radius: 3px;
    height: 6px;
}
QProgressBar::chunk {
    background-color: #fbbf24;
    border-radius: 3px;
}
"""

_STATE_COLORS = {
    "idle": "#34d399",
    "listening": "#fb7185",
    "thinking": "#38bdf8",
    "acting": "#22d3ee",
    "confirm": "#fbbf24",
    "paused": "#f59e0b",
    "error": "#f87171",
}


def make_tray_icon() -> QIcon:
    for candidate in (LOGO_ICO_PATH, LOGO_PNG_PATH):
        if candidate.is_file():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    px = QPixmap(32, 32)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(14, 165, 233))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(3, 3, 26, 26)
    p.setBrush(QColor(255, 255, 255))
    p.drawEllipse(11, 11, 10, 10)
    p.end()
    return QIcon(px)


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id) -> None:
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, event_type, message):
        if sys.platform == "win32" and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    if self._on_hotkey_id(int(msg.wParam)):
                        return True, 0
            except Exception:
                pass
        return False, 0


class ApprovalCard(QWidget):
    """Floating confirmation card shown before risky actions in Safety mode."""

    decided = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("approvalCard")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setStyleSheet(BAR_STYLE)
        self.setFixedWidth(440)
        self._remaining = 300

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        title = QLabel("⚠ Confirm Sensitive Action")
        title.setStyleSheet("font-size: 13px; font-weight: 700; color: #fbbf24;")
        lay.addWidget(title)

        self.cmd_label = QLabel("")
        self.cmd_label.setWordWrap(True)
        self.cmd_label.setStyleSheet("font-family: Consolas; font-size: 12px; color: #f8fafc;")
        lay.addWidget(self.cmd_label)

        self.reason_label = QLabel("")
        self.reason_label.setWordWrap(True)
        self.reason_label.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay.addWidget(self.reason_label)

        self.bar = QProgressBar()
        self.bar.setRange(0, 300)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)

        btns = QHBoxLayout()
        btns.addStretch()
        self.deny_btn = QPushButton("Deny (Esc)")
        self.deny_btn.setObjectName("denyBtn")
        self.deny_btn.clicked.connect(lambda: self._finish(False))
        self.allow_btn = QPushButton("Allow Once (Enter)")
        self.allow_btn.setObjectName("allowBtn")
        self.allow_btn.clicked.connect(lambda: self._finish(True))
        btns.addWidget(self.deny_btn)
        btns.addWidget(self.allow_btn)
        lay.addLayout(btns)

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    def prompt(self, command_text: str, reason: str, anchor: QWidget) -> None:
        self.cmd_label.setText(command_text)
        self.reason_label.setText(f"Reason: {reason}")
        self._remaining = 300
        self.bar.setValue(300)
        self.adjustSize()
        pos = anchor.pos()
        self.move(pos.x() + max(0, (anchor.width() - self.width()) // 2), max(20, pos.y() - self.height() - 12))
        self.show()
        self.raise_()
        self.activateWindow()
        self._timer.start()

    def _tick(self) -> None:
        self._remaining -= 1
        self.bar.setValue(max(0, self._remaining))
        if self._remaining <= 0:
            self._finish(False)

    def _finish(self, allowed: bool) -> None:
        self._timer.stop()
        self.hide()
        self.decided.emit(allowed)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._finish(True)
        elif event.key() == Qt.Key.Key_Escape:
            self._finish(False)
        else:
            super().keyPressEvent(event)


class ModelsDialog(QDialog):
    """Settings modal for CLI detection, custom models, API keys, and local endpoints."""

    def __init__(self, settings: SkyHoverSettings, parent: QWidget | None = None, *, keys_path=KEYS_PATH) -> None:
        super().__init__(parent)
        self.settings = settings
        self.keys_path = keys_path
        self.setObjectName("pillBar")
        self.setWindowTitle("SkyHover — Models, CLIs & API Keys")
        self.setWindowIcon(make_tray_icon())
        self.setStyleSheet(BAR_STYLE)
        self.setMinimumWidth(520)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 1. Detected subscription CLIs
        cli_title = QLabel("Detected Subscription CLIs (no API key needed)")
        cli_title.setStyleSheet("font-weight: 700; color: #f8fafc; font-size: 12px;")
        lay.addWidget(cli_title)
        cli_row = QHBoxLayout()
        cli_row.setSpacing(12)
        detected = detect_installed_clis()
        for key, label in (
            ("claude-code", "Claude Code (claude)"),
            ("antigravity", "Antigravity (agy)"),
            ("codex", "Codex (codex)"),
        ):
            found = bool(detected.get(key))
            dot = "●" if found else "○"
            col = "#34d399" if found else "#64748b"
            lbl = QLabel(f'{dot} {label}')
            lbl.setStyleSheet(f"color: {col}; font-size: 11px; font-weight: 600;")
            lbl.setToolTip(detected.get(key) or "Not found in PATH")
            cli_row.addWidget(lbl)
        cli_row.addStretch()
        lay.addLayout(cli_row)

        # 2. Add custom model preset
        add_title = QLabel("Add Custom Model Preset")
        add_title.setStyleSheet("font-weight: 700; color: #f8fafc; font-size: 12px; margin-top: 4px;")
        lay.addWidget(add_title)
        add_row = QHBoxLayout()
        self.custom_label = QLineEdit()
        self.custom_label.setPlaceholderText("Display label (e.g. Ollama · Llama 3.2 Vision)")
        self.custom_spec = QLineEdit()
        self.custom_spec.setPlaceholderText("provider:model (e.g. ollama:llama3.2-vision)")
        add_btn = QPushButton("Add")
        add_btn.clicked.connect(self._add_preset)
        add_row.addWidget(self.custom_label, 1)
        add_row.addWidget(self.custom_spec, 1)
        add_row.addWidget(add_btn)
        lay.addLayout(add_row)
        self.preset_status = QLabel("")
        self.preset_status.setStyleSheet("color: #34d399; font-size: 11px;")
        lay.addWidget(self.preset_status)

        # 3. Optional API Keys (saved locally in ~/.skyhover/keys.json)
        keys_title = QLabel("API Keys (optional — stored locally in ~/.skyhover/keys.json)")
        keys_title.setStyleSheet("font-weight: 700; color: #f8fafc; font-size: 12px; margin-top: 4px;")
        lay.addWidget(keys_title)
        saved_keys = load_api_keys(self.keys_path)
        self.key_edits: dict[str, QLineEdit] = {}
        form = QFormLayout()
        form.setSpacing(6)
        for env_var in API_KEY_ENV_VARS:
            edit = QLineEdit(saved_keys.get(env_var, ""))
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("Not set")
            self.key_edits[env_var] = edit
            form.addRow(QLabel(env_var), edit)

        self.local_url_edit = QLineEdit(self.settings.local_qwen_url)
        form.addRow(QLabel("OpenAI-Compat URL"), self.local_url_edit)
        self.ollama_url_edit = QLineEdit(self.settings.ollama_url)
        form.addRow(QLabel("Ollama URL"), self.ollama_url_edit)
        lay.addLayout(form)

        # Buttons
        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._save)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        lay.addLayout(btns)

    def _add_preset(self) -> None:
        label = self.custom_label.text().strip()
        spec = self.custom_spec.text().strip()
        if not label or not spec or ":" not in spec:
            self.preset_status.setStyleSheet("color: #fbbf24; font-size: 11px;")
            self.preset_status.setText("Enter both a label and a provider:model spec.")
            return
        existing = [p for p in self.settings.model_presets if len(p) >= 2 and p[1] == spec]
        if not existing:
            self.settings.model_presets.append([label, spec])
            self.custom_label.clear()
            self.custom_spec.clear()
            self.preset_status.setStyleSheet("color: #34d399; font-size: 11px;")
            self.preset_status.setText(f"Added {label} ({spec}) — click Save to apply.")
        else:
            self.preset_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
            self.preset_status.setText(f"{spec} is already in your presets.")

    def _save(self) -> None:
        keys = {k: e.text().strip() for k, e in self.key_edits.items()}
        save_api_keys(keys, self.keys_path)
        apply_api_keys_to_env(self.keys_path, override=True)
        local_url = self.local_url_edit.text().strip()
        if local_url:
            self.settings.local_qwen_url = local_url
        ollama_url = self.ollama_url_edit.text().strip()
        if ollama_url:
            self.settings.ollama_url = ollama_url
        self.settings.save()
        self.accept()


class SkyHoverBar(QWidget):
    """Main floating desktop control pill."""

    _sig_state = Signal(str, str)
    _sig_log = Signal(str, str)
    _sig_overlay = Signal(object)
    _sig_toast = Signal(str, str)
    _sig_display = Signal(object)
    _sig_context = Signal(int, int)
    _sig_approval = Signal(str, str, object)
    _sig_finished = Signal(bool, list)
    _sig_voice_text = Signal(str)
    _sig_voice_started = Signal(str)
    _sig_voice_level = Signal(float)
    _sig_vad_level = Signal(float, bool)
    _sig_vad_transcribing = Signal()
    _sig_vad_transcript = Signal(str)
    _sig_voice_error = Signal(str)
    _sig_stt_status = Signal(bool, str)
    _sig_stt_progress = Signal(str)

    def __init__(
        self,
        settings: SkyHoverSettings,
        workflows: WorkflowStore,
        overlay: ScreenOverlay,
        engine: SkyHoverEngine,
        voice: VoiceRecorder | None = None,
        enable_hotkey: bool = True,
        enable_tray: bool = True,
    ) -> None:
        super().__init__(None)
        self.settings = settings
        self.workflows = workflows
        self.overlay = overlay
        self.engine = engine
        self.voice = voice or VoiceRecorder("parakeet:v3")
        self.listener = ContinuousVoiceListener("parakeet:v3", silence_ms=self.settings.vad_silence_ms)
        self.engine.speaker.set_speaking_callback(self.listener.set_muted)
        self._drag_offset: QPoint | None = None
        self._pending_approval: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None = None
        self._active_mic_label = ""
        self._mic_opening = False
        self._wf_hotkey_map: dict[int, str] = {}

        self.setObjectName("pillBar")
        self.setWindowTitle("SkyHover")
        self.setWindowIcon(make_tray_icon())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setStyleSheet(BAR_STYLE)
        self.setMinimumWidth(860)

        self._build_ui()
        self._wire_signals()

        self.approval_card = ApprovalCard()
        self.approval_card.decided.connect(self._on_approval_decided)

        self.tray: QSystemTrayIcon | None = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()

        self._hotkey_filter: _HotkeyFilter | None = None
        self._hotkey_registered = False
        if enable_hotkey and sys.platform == "win32":
            self._register_global_hotkey()

        self._position_bottom_center()
        try:
            self.engine.exclude_hwnds = [int(self.winId()), int(self.overlay.winId()), int(self.approval_card.winId())]
        except Exception:
            pass

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Row 1: main command bar
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #34d399; font-size: 16px;")
        self.status_dot.setToolTip("Idle — drag here to move")
        row1.addWidget(self.status_dot)

        if LOGO_PNG_PATH.is_file():
            logo_px = QPixmap(str(LOGO_PNG_PATH))
            if not logo_px.isNull():
                logo_lbl = QLabel()
                logo_lbl.setPixmap(
                    logo_px.scaled(18, 18, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
                logo_lbl.setFixedSize(18, 18)
                row1.addWidget(logo_lbl)

        self.brand = QLabel("SkyHover")
        self.brand.setStyleSheet("font-weight: 700; color: #f8fafc;")
        row1.addWidget(self.brand)

        self.mic_btn = QPushButton("🎙 Live Mic" if self.settings.hands_free_voice else "🎙 Speak")
        self.mic_btn.setToolTip(
            "Toggle open-ended hands-free mic (auto-sends when you pause) · Ctrl+Shift+Space"
            if self.settings.hands_free_voice
            else "Click to start/stop manual voice recording · Ctrl+Shift+Space"
        )
        self.mic_btn.clicked.connect(self.toggle_voice)
        row1.addWidget(self.mic_btn)

        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask SkyHover…  (or /save <name>, replay <workflow>, scroll down)")
        self.input.returnPressed.connect(self._on_submit)
        row1.addWidget(self.input, 1)

        self.run_btn = QPushButton("Run")
        self.run_btn.setObjectName("primaryBtn")
        self.run_btn.clicked.connect(self._on_run_or_stop)
        row1.addWidget(self.run_btn)

        root.addLayout(row1)

        # Row 2: model, mode, safety, TTS, workflows, log
        row2 = QHBoxLayout()
        row2.setSpacing(6)

        self.main_label = QLabel("Main:")
        self.main_label.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        row2.addWidget(self.main_label)

        self.model_combo = QComboBox()
        self.model_combo.setToolTip("Main / Orchestrator model (used alone when Sub-Agents OFF, and for complex tasks when ON)")
        for label, spec in self.settings.model_presets:
            self.model_combo.addItem(label, spec)
        idx = self.model_combo.findData(self.settings.provider)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        elif self.model_combo.count() > 0:
            self.model_combo.setCurrentIndex(0)
            self.settings.provider = str(self.model_combo.currentData())
            self.settings.save()
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        row2.addWidget(self.model_combo)

        self.sub_label = QLabel("Sub:")
        self.sub_label.setStyleSheet("color: #2dd4bf; font-size: 11px; font-weight: 600;")
        self.sub_label.setVisible(self.settings.subagents_enabled)
        row2.addWidget(self.sub_label)

        self.sub_model_combo = QComboBox()
        self.sub_model_combo.setToolTip("Sub-Agent model (fast UI tasks & parallel background research when Sub-Agents ON)")
        for label, spec in self.settings.model_presets:
            self.sub_model_combo.addItem(label, spec)
        sub_idx = self.sub_model_combo.findData(self.settings.subagent_provider)
        if sub_idx >= 0:
            self.sub_model_combo.setCurrentIndex(sub_idx)
        elif self.sub_model_combo.count() > 0:
            self.sub_model_combo.setCurrentIndex(0)
            self.settings.subagent_provider = str(self.sub_model_combo.currentData())
            self.settings.save()
        self.sub_model_combo.currentIndexChanged.connect(self._on_sub_model_changed)
        self.sub_model_combo.setVisible(self.settings.subagents_enabled)
        row2.addWidget(self.sub_model_combo)

        self.mode_combo = QComboBox()
        for m in VALID_MODES:
            self.mode_combo.addItem(m.title(), m)
        self.mode_combo.setCurrentIndex(max(0, VALID_MODES.index(self.settings.mode)))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        row2.addWidget(self.mode_combo)

        self.app_edit = QLineEdit(self.settings.background_app)
        self.app_edit.setPlaceholderText("target app (e.g. notepad)")
        self.app_edit.setFixedWidth(155)
        self.app_edit.setVisible(self.settings.mode == "background")
        self.app_edit.textChanged.connect(self._on_app_changed)
        row2.addWidget(self.app_edit)

        self.vision_btn = QPushButton("⚡ Fast" if self.settings.vision_mode == "auto" else "👁 Vision")
        self.vision_btn.setToolTip("Auto (UIA Fast Path + Vision fallback) vs Always Vision")
        self.vision_btn.clicked.connect(self._toggle_vision_mode)
        row2.addWidget(self.vision_btn)

        self.safety_btn = QPushButton()
        self.safety_btn.clicked.connect(self._toggle_safety)
        self._refresh_safety_btn()
        row2.addWidget(self.safety_btn)

        self.memory_btn = QPushButton()
        self.memory_btn.setToolTip(
            "Toggle persistent memory across tasks & restarts (right-click to view/clear). "
            "OFF = clean turn-based memory."
        )
        self.memory_btn.clicked.connect(self._toggle_memory)
        self.memory_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.memory_btn.customContextMenuRequested.connect(self._show_memory_menu)
        self._refresh_memory_btn()
        row2.addWidget(self.memory_btn)

        self.tiers_btn = QPushButton()
        self.subagents_btn = self.tiers_btn
        self.tiers_btn.setToolTip(
            "Toggle Sub-Agents routing (right-click to run a background research sub-agent). "
            "OFF = Main model only · ON = Main (orchestrator) + Sub (fast UI & background research)"
        )
        self.tiers_btn.clicked.connect(self._toggle_tiers)
        self.tiers_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tiers_btn.customContextMenuRequested.connect(self._show_tiers_menu)
        self._refresh_tiers_btn()
        row2.addWidget(self.tiers_btn)

        self.context_btn = QPushButton("💬 0/20")
        self.context_btn.setToolTip("Warm session turns used — click to reset context (New Chat)")
        self.context_btn.clicked.connect(lambda: self.engine.reset_session_context(rewarm=True))
        row2.addWidget(self.context_btn)

        self.display_combo = QComboBox()
        self.display_combo.setToolTip("Which monitor SkyHover captures and highlights")
        self._populate_displays()
        self.display_combo.currentIndexChanged.connect(self._on_display_changed)
        row2.addWidget(self.display_combo)

        self.tts_btn = QPushButton("🔇 TTS" if not self.settings.speak_replies else "🔊 TTS")
        self.tts_btn.setCheckable(True)
        self.tts_btn.setChecked(self.settings.speak_replies)
        self.tts_btn.clicked.connect(self._toggle_tts)
        row2.addWidget(self.tts_btn)

        self.wf_btn = QPushButton("Workflows")
        self.wf_btn.clicked.connect(self._toggle_workflows)
        row2.addWidget(self.wf_btn)

        self.log_btn = QPushButton("Log")
        self.log_btn.clicked.connect(self._toggle_log)
        row2.addWidget(self.log_btn)

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setFixedWidth(30)
        self.settings_btn.setToolTip("Models, API Keys & CLI Status")
        self.settings_btn.clicked.connect(self._open_models_dialog)
        row2.addWidget(self.settings_btn)

        hide_btn = QPushButton("—")
        hide_btn.setFixedWidth(28)
        hide_btn.setToolTip("Hide to tray")
        hide_btn.clicked.connect(self.hide)
        row2.addWidget(hide_btn)

        root.addLayout(row2)

        # Row 3: compact Audio / Mic controls
        row3 = QHBoxLayout()
        row3.setSpacing(6)
        mic_lbl = QLabel("Mic:")
        mic_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
        row3.addWidget(mic_lbl)
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(260)
        self._populate_mics()
        self.mic_combo.currentIndexChanged.connect(self._on_mic_changed)
        row3.addWidget(self.mic_combo, 1)
        self.hands_free_btn = QPushButton("Auto-Send" if self.settings.hands_free_voice else "Manual")
        self.hands_free_btn.setToolTip("Auto-Send: open mic auto-submits after a pause | Manual: click Stop to send")
        self.hands_free_btn.clicked.connect(self._toggle_hands_free)
        row3.addWidget(self.hands_free_btn)
        self.test_mic_btn = QPushButton("Test Mic")
        self.test_mic_btn.setToolTip("Record 1.5s from selected mic and report frame count + peak level")
        self.test_mic_btn.clicked.connect(self._on_test_mic)
        row3.addWidget(self.test_mic_btn)
        refresh_mic_btn = QPushButton("↻")
        refresh_mic_btn.setFixedWidth(28)
        refresh_mic_btn.setToolTip("Refresh audio input devices")
        refresh_mic_btn.clicked.connect(self._populate_mics)
        row3.addWidget(refresh_mic_btn)
        root.addLayout(row3)

        # Collapsible status strip
        self.status_label = QLabel("Ready · Model-Agnostic (⚡ UIA Fast) + Local Parakeet V3 · Esc×2 emergency stop")
        self.status_label.setStyleSheet("color: #94a3b8; font-size: 11px;")
        root.addWidget(self.status_label)

        # Collapsible Workflows drawer
        self.wf_frame = QFrame()
        self.wf_frame.setVisible(False)
        wf_lay = QVBoxLayout(self.wf_frame)
        wf_lay.setContentsMargins(0, 4, 0, 0)
        self.wf_list = QListWidget()
        self.wf_list.setMaximumHeight(120)
        wf_lay.addWidget(self.wf_list)
        wf_btns = QHBoxLayout()
        save_wf_btn = QPushButton("Save Last Run…")
        save_wf_btn.clicked.connect(self._save_last_workflow)
        run_wf_btn = QPushButton("Replay Selected")
        run_wf_btn.clicked.connect(self._replay_selected_workflow)
        del_wf_btn = QPushButton("Delete")
        del_wf_btn.clicked.connect(self._delete_selected_workflow)
        wf_btns.addWidget(save_wf_btn)
        wf_btns.addWidget(run_wf_btn)
        wf_btns.addWidget(del_wf_btn)
        wf_btns.addStretch()
        wf_lay.addLayout(wf_btns)
        root.addWidget(self.wf_frame)

        # Collapsible Log view
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(140)
        self.log_view.setVisible(False)
        root.addWidget(self.log_view)

    def _wire_signals(self) -> None:
        self._sig_state.connect(self._apply_state)
        self._sig_log.connect(self._append_log)
        self._sig_overlay.connect(self.overlay.show_shape)
        self._sig_toast.connect(lambda txt, col: self.overlay.show_toast(txt, col))
        self._sig_display.connect(self.overlay.set_target_display)
        self._sig_context.connect(self._on_context_update)
        self._sig_approval.connect(self._show_approval)
        self._sig_finished.connect(self._on_run_finished)
        self._sig_voice_text.connect(self._on_voice_transcribed)
        self._sig_voice_started.connect(self._on_voice_started)
        self._sig_voice_level.connect(self._on_voice_level)
        self._sig_vad_level.connect(self._on_vad_level)
        self._sig_vad_transcribing.connect(self._on_vad_transcribing)
        self._sig_vad_transcript.connect(self._on_vad_transcript)
        self._sig_voice_error.connect(self._on_voice_error)
        self._sig_stt_status.connect(self._on_stt_status)
        self._sig_stt_progress.connect(self._on_stt_progress)

        async def _approval_bridge(cmd_text: str, reason: str) -> bool:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._sig_approval.emit(cmd_text, reason, (loop, fut))
            return await fut

        self.engine.cb = EngineCallbacks(
            on_state=lambda s, d: self._sig_state.emit(s, d),
            on_log=lambda lvl, msg: self._sig_log.emit(lvl, msg),
            on_overlay=lambda shape: self._sig_overlay.emit(shape),
            on_toast=lambda txt, col: self._sig_toast.emit(txt, col),
            on_display_changed=lambda d: self._sig_display.emit(d),
            on_context_update=lambda used, limit: self._sig_context.emit(used, limit),
            on_approval=_approval_bridge,
            on_run_finished=lambda ok, cmds: self._sig_finished.emit(ok, cmds),
        )

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_tray_icon(), self)
        self.tray.setToolTip("SkyHover Desktop Agent")
        self._tray_menu = QMenu()
        self._rebuild_tray_menu()
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(lambda reason: self._toggle_visible() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def _rebuild_tray_menu(self) -> None:
        if self.tray is None:
            return
        menu = self._tray_menu
        menu.clear()
        show_act = QAction("Show / Hide Bar", self)
        show_act.triggered.connect(self._toggle_visible)
        stop_act = QAction("Emergency Stop", self)
        stop_act.triggered.connect(lambda: self.engine.stop("Stopped from tray"))
        new_chat_act = QAction("New Chat (Reset Context)", self)
        new_chat_act.triggered.connect(lambda: self.engine.reset_session_context(rewarm=True))
        menu.addAction(show_act)
        menu.addAction(stop_act)
        menu.addAction(new_chat_act)
        wfs = self.workflows.list_workflows()[:5]
        if wfs:
            menu.addSeparator()
            for idx, wf in enumerate(wfs, 1):
                hk = f"  [Ctrl+Alt+{idx}]" if idx <= 5 else ""
                act = QAction(f"▶ {wf.name}{hk}", self)
                act.triggered.connect(lambda _c=False, n=wf.name: self.engine.submit_task(f"run workflow {n}"))
                menu.addAction(act)
        menu.addSeparator()
        quit_act = QAction("Quit SkyHover", self)
        quit_act.triggered.connect(self._quit)
        menu.addAction(quit_act)

    def _register_global_hotkey(self) -> None:
        from PySide6.QtWidgets import QApplication

        user32 = ctypes.WinDLL("user32", use_last_error=True)

        def _dispatch(hk_id: int) -> bool:
            if hk_id == HOTKEY_ID:
                self.toggle_voice()
                return True
            wf_name = self._wf_hotkey_map.get(hk_id)
            if wf_name:
                self.engine.submit_task(f"run workflow {wf_name}")
                return True
            return False

        self._hotkey_filter = _HotkeyFilter(_dispatch)
        QApplication.instance().installNativeEventFilter(self._hotkey_filter)
        if user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT, VK_SPACE):
            self._hotkey_registered = True
        self._register_workflow_hotkeys()

    def _register_workflow_hotkeys(self) -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        for hk_id in list(self._wf_hotkey_map.keys()):
            user32.UnregisterHotKey(None, hk_id)
        self._wf_hotkey_map.clear()
        for idx, wf in enumerate(self.workflows.list_workflows()[:5], 1):
            hk_id = WF_HOTKEY_BASE + idx
            vk = ord(str(idx))
            if user32.RegisterHotKey(None, hk_id, MOD_CONTROL | MOD_ALT, vk):
                self._wf_hotkey_map[hk_id] = wf.name

    def _position_bottom_center(self) -> None:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.adjustSize()
            x = geo.center().x() - self.width() // 2
            y = geo.bottom() - self.height() - 18
            self.move(x, y)

    def _toggle_visible(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    def _quit(self) -> None:
        if sys.platform == "win32":
            user32 = ctypes.WinDLL("user32")
            if self._hotkey_registered:
                user32.UnregisterHotKey(None, HOTKEY_ID)
            for hk_id in list(self._wf_hotkey_map.keys()):
                user32.UnregisterHotKey(None, hk_id)
        if self.listener.is_running:
            self.listener.stop()
        self.engine.shutdown()
        self.overlay.close()
        self.approval_card.close()
        if self.tray:
            self.tray.hide()
        from PySide6.QtWidgets import QApplication

        QApplication.quit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _on_model_changed(self, _idx: int) -> None:
        spec = self.model_combo.currentData()
        if spec:
            self.settings.provider = str(spec)
            self.settings.save()
            self._append_log("info", f"Main model set to {spec}")
            self.engine.warm_up_provider()

    def _refresh_model_combos(self) -> None:
        self.model_combo.blockSignals(True)
        self.sub_model_combo.blockSignals(True)
        self.model_combo.clear()
        self.sub_model_combo.clear()
        for label, spec in self.settings.model_presets:
            self.model_combo.addItem(label, spec)
            self.sub_model_combo.addItem(label, spec)
        idx = self.model_combo.findData(self.settings.provider)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        elif self.model_combo.count() > 0:
            self.model_combo.setCurrentIndex(0)
        sub_idx = self.sub_model_combo.findData(self.settings.subagent_provider)
        if sub_idx >= 0:
            self.sub_model_combo.setCurrentIndex(sub_idx)
        elif self.sub_model_combo.count() > 0:
            self.sub_model_combo.setCurrentIndex(0)
        self.model_combo.blockSignals(False)
        self.sub_model_combo.blockSignals(False)

    def _open_models_dialog(self) -> None:
        dlg = ModelsDialog(self.settings, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_model_combos()
            self._append_log("info", "Updated models, API keys, and local server URLs.")
            self.engine.warm_up_provider()

    def _on_sub_model_changed(self, _idx: int) -> None:
        spec = self.sub_model_combo.currentData()
        if spec:
            spec_str = str(spec)
            self.settings.subagent_provider = spec_str
            self.settings.save()
            self._append_log("info", f"Sub-Agent model set to {spec_str}")
            if is_warm_cli_provider(spec_str):
                self.engine.warm_up_provider(spec_str)

    def _populate_displays(self) -> None:
        self.display_combo.blockSignals(True)
        self.display_combo.clear()
        self.display_combo.addItem("Monitor: Active", "active")
        if sys.platform == "win32":
            try:
                for d in list_displays():
                    tag = " (main)" if d.is_main else ""
                    self.display_combo.addItem(f"Display {d.display_id} ({int(d.width_pt)}×{int(d.height_pt)}){tag}", str(d.display_id))
            except Exception:
                pass
        idx = self.display_combo.findData(self.settings.display_mode)
        if idx >= 0:
            self.display_combo.setCurrentIndex(idx)
        self.display_combo.blockSignals(False)

    def _on_display_changed(self, _idx: int) -> None:
        self.settings.display_mode = str(self.display_combo.currentData() or "active")
        self.settings.save()
        self._append_log("info", f"Target monitor: {self.display_combo.currentText()}")

    def _on_context_update(self, used: int, limit: int) -> None:
        if limit > 0:
            self.context_btn.setText(f"💬 {used}/{limit}")
            self.context_btn.setVisible(True)
        elif self.settings.provider.lower().startswith(("ollama:", "lmstudio:", "vllm:", "openai-compatible:")):
            self.context_btn.setText("💬 Local")
        else:
            self.context_btn.setText("💬 API")

    def _toggle_vision_mode(self) -> None:
        self.settings.vision_mode = "always" if self.settings.vision_mode == "auto" else "auto"
        self.settings.save()
        self.vision_btn.setText("⚡ Fast" if self.settings.vision_mode == "auto" else "👁 Vision")
        self._append_log("info", f"Vision mode: {self.settings.vision_mode}")

    def _populate_mics(self) -> None:
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        self.mic_combo.addItem("Auto (Windows WASAPI Default)", "")
        for dev in list_input_devices():
            suffix = " (default)" if dev.is_default else ""
            self.mic_combo.addItem(f"{dev.label}{suffix} · {dev.sample_rate // 1000} kHz", dev.name)
        idx = self.mic_combo.findData(self.settings.mic_device)
        if idx >= 0:
            self.mic_combo.setCurrentIndex(idx)
        self.mic_combo.blockSignals(False)

    def _toggle_hands_free(self) -> None:
        if self.listener.is_running:
            self.listener.stop()
            self._reset_mic_button()
        self.settings.hands_free_voice = not self.settings.hands_free_voice
        self.settings.save()
        self.hands_free_btn.setText("Auto-Send" if self.settings.hands_free_voice else "Manual")
        self._reset_mic_button()
        mode_lbl = "open-ended Auto-Send" if self.settings.hands_free_voice else "Manual start/stop"
        self._append_log("info", f"Voice mode: {mode_lbl}")

    def _reset_mic_button(self) -> None:
        self.mic_btn.setEnabled(True)
        self.mic_btn.setText("🎙 Live Mic" if self.settings.hands_free_voice else "🎙 Speak")
        self.mic_btn.setObjectName("")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)

    def _on_mic_changed(self, _idx: int) -> None:
        self.settings.mic_device = str(self.mic_combo.currentData() or "")
        self.settings.save()
        label = self.mic_combo.currentText()
        self._append_log("info", f"Selected mic: {label}")

    def _on_test_mic(self) -> None:
        self.test_mic_btn.setEnabled(False)
        self._apply_state("listening", "Testing mic (1.5s)…")
        dev_name = self.settings.mic_device

        def _worker() -> None:
            ok, msg = test_microphone(device_name=dev_name, duration_s=1.5)
            self._sig_log.emit("act" if ok else "error", f"Mic test: {msg}")
            self._sig_state.emit("idle" if ok else "error", msg[:85])
            if not ok:
                self._sig_voice_error.emit(msg)
            else:
                self._sig_stt_status.emit(True, "Mic test passed")

        threading.Thread(target=_worker, name="skyhover-mic-test", daemon=True).start()

    def _on_mode_changed(self, _idx: int) -> None:
        mode = str(self.mode_combo.currentData())
        self.settings.mode = mode
        self.app_edit.setVisible(mode == "background")
        self.settings.save()
        self.adjustSize()
        self._append_log("info", f"Switched mode to {mode}")

    def _on_app_changed(self, text: str) -> None:
        self.settings.background_app = text.strip()
        self.settings.save()

    def _toggle_safety(self) -> None:
        self.settings.safety_mode = "yolo" if self.settings.safety_mode == "safety" else "safety"
        self.settings.save()
        self._refresh_safety_btn()
        self._append_log("warn", f"Safety mode: {self.settings.safety_mode.upper()}")

    def _refresh_safety_btn(self) -> None:
        if self.settings.safety_mode == "yolo":
            self.safety_btn.setText("⚡ YOLO")
            self.safety_btn.setObjectName("yoloBtn")
        else:
            self.safety_btn.setText("🛡 Safety")
            self.safety_btn.setObjectName("safetyBtn")
        self.safety_btn.style().unpolish(self.safety_btn)
        self.safety_btn.style().polish(self.safety_btn)

    def _toggle_memory(self) -> None:
        self.settings.persistent_memory = not self.settings.persistent_memory
        self.settings.save()
        self._refresh_memory_btn()
        if self.settings.persistent_memory:
            count = len(self.engine.memory.list_entries())
            self._append_log("info", f"Persistent memory ON ({count} saved entries in ~/.skyhover/memory.json)")
        else:
            self._append_log("info", "Persistent memory OFF — switched back to turn-based memory")
            self.engine.reset_session_context(rewarm=False)

    def _refresh_memory_btn(self) -> None:
        if self.settings.persistent_memory:
            self.memory_btn.setText("🧠 Mem: ON")
            self.memory_btn.setObjectName("memOnBtn")
        else:
            self.memory_btn.setText("🧠 Mem: OFF")
            self.memory_btn.setObjectName("")
        self.memory_btn.style().unpolish(self.memory_btn)
        self.memory_btn.style().polish(self.memory_btn)

    def _show_memory_menu(self, pos) -> None:
        menu = QMenu(self)
        view_act = QAction("View Saved Memory", self)
        view_act.triggered.connect(self._print_memory_to_log)
        clear_act = QAction("Clear Saved Memory", self)
        clear_act.triggered.connect(self._clear_memory)
        menu.addAction(view_act)
        menu.addAction(clear_act)
        menu.exec(self.memory_btn.mapToGlobal(pos))

    def _print_memory_to_log(self) -> None:
        self.log_view.setVisible(True)
        block = self.engine.memory.format_prompt_block(max_chars=4000)
        if block:
            self._append_log("info", block)
        else:
            self._append_log("info", "No persistent memory entries saved yet. Use /remember <fact> or turn Mem ON.")
        self.adjustSize()

    def _clear_memory(self) -> None:
        self.engine.memory.clear(include_pinned=True)
        self.engine.reset_session_context(rewarm=False)
        self._append_log("warn", "Cleared persistent memory and reset session context.")

    def _toggle_tiers(self) -> None:
        self.settings.subagents_enabled = not self.settings.subagents_enabled
        self.settings.save()
        self._refresh_tiers_btn()
        self.sub_label.setVisible(self.settings.subagents_enabled)
        self.sub_model_combo.setVisible(self.settings.subagents_enabled)
        self.adjustSize()
        if self.settings.subagents_enabled:
            self._append_log(
                "info",
                f"Sub-Agents ON — Main: {self.settings.provider} | Sub: {self.settings.subagent_provider}",
            )
            if is_warm_cli_provider(self.settings.subagent_provider):
                self.engine.warm_up_provider(self.settings.subagent_provider)
        else:
            self._append_log("info", f"Sub-Agents OFF — using Main model ({self.settings.provider})")

    def _refresh_tiers_btn(self) -> None:
        if self.settings.subagents_enabled:
            self.tiers_btn.setText("🤖 Sub-Agents: ON")
            self.tiers_btn.setObjectName("tiersOnBtn")
        else:
            self.tiers_btn.setText("🤖 Sub-Agents: OFF")
            self.tiers_btn.setObjectName("")
        self.tiers_btn.style().unpolish(self.tiers_btn)
        self.tiers_btn.style().polish(self.tiers_btn)

    def _show_tiers_menu(self, pos) -> None:
        menu = QMenu(self)
        bg_act = QAction("Run Background Sub-Agent…", self)
        bg_act.triggered.connect(self._prompt_bg_subagent)
        menu.addAction(bg_act)
        menu.exec(self.tiers_btn.mapToGlobal(pos))

    def _prompt_bg_subagent(self) -> None:
        text, ok = QInputDialog.getText(self, "Background Sub-Agent", "Non-GUI research / Q&A task:")
        if ok and text.strip():
            self.engine.spawn_background_subagent(text.strip())

    def _toggle_tts(self) -> None:
        self.settings.speak_replies = self.tts_btn.isChecked()
        self.tts_btn.setText("🔊 TTS" if self.settings.speak_replies else "🔇 TTS")
        self.settings.save()

    def _toggle_workflows(self) -> None:
        vis = not self.wf_frame.isVisible()
        self.wf_frame.setVisible(vis)
        if vis:
            self._refresh_workflows()
        self.adjustSize()

    def _toggle_log(self) -> None:
        self.log_view.setVisible(not self.log_view.isVisible())
        self.adjustSize()

    def _refresh_workflows(self) -> None:
        self.wf_list.clear()
        for idx, wf in enumerate(self.workflows.list_workflows(), 1):
            hk = f" · Ctrl+Alt+{idx}" if idx <= 5 else ""
            item = QListWidgetItem(f"{wf.name}  ({len(wf.commands)} steps · {wf.mode}{hk})")
            item.setData(Qt.ItemDataRole.UserRole, wf.name)
            self.wf_list.addItem(item)
        self._rebuild_tray_menu()
        self._register_workflow_hotkeys()

    def _save_last_workflow(self) -> None:
        if not self.engine.last_run_commands:
            self._append_log("warn", "No recent commands to save yet.")
            return
        name, ok = QInputDialog.getText(self, "Save Workflow", "Workflow name:")
        if ok and name.strip():
            self.workflows.save_workflow(
                name.strip(),
                self.engine.last_run_commands,
                mode=self.settings.mode,
                app=self.settings.background_app,
            )
            self._refresh_workflows()
            self._append_log("info", f"Saved workflow '{name.strip()}' ({len(self.engine.last_run_commands)} steps)")

    def _replay_selected_workflow(self) -> None:
        item = self.wf_list.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        self.engine.submit_task(f"run workflow {name}")

    def _delete_selected_workflow(self) -> None:
        item = self.wf_list.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        if self.workflows.delete_workflow(name):
            self._refresh_workflows()
            self._append_log("info", f"Deleted workflow '{name}'")

    def _on_run_or_stop(self) -> None:
        if self.engine.is_running:
            self.engine.stop("Stopped by button")
        else:
            self._on_submit()

    def _on_submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        if text.lower().startswith("/save "):
            wf_name = text[6:].strip()
            if self.engine.last_run_commands:
                self.workflows.save_workflow(wf_name, self.engine.last_run_commands, mode=self.settings.mode)
                self._refresh_workflows()
                self._append_log("info", f"Saved workflow '{wf_name}'")
            else:
                self._append_log("warn", "No recent run to save.")
            return
        if text.lower() == "/workflows":
            self._toggle_workflows()
            return
        if text.lower() == "/memory":
            self._print_memory_to_log()
            return
        if text.lower().startswith("/remember "):
            fact = text[10:].strip()
            if fact:
                self.engine.memory.add_note(fact)
                self._append_log("info", f"Remembered: {fact}")
            return
        if text.lower() == "/clear-memory":
            self._clear_memory()
            return
        if text.lower().startswith("/hermes "):
            self.engine.run_hermes_prompt(text[8:].strip())
            return
        if text.lower().startswith("/bg "):
            self.engine.spawn_background_subagent(text[4:].strip())
            return
        if text.lower() == "/stop":
            self.engine.stop("Stopped by command")
            return
        self.run_btn.setText("Stop (Esc×2)")
        self.run_btn.setObjectName("stopBtn")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        self.engine.submit_task(text)

    def toggle_voice(self) -> None:
        if self._mic_opening:
            return
        if self.settings.hands_free_voice:
            if not self.listener.is_running:
                self._mic_opening = True
                self.mic_btn.setText("⏳ Opening…")
                self.mic_btn.setEnabled(False)
                self._apply_state("listening", "Opening open-ended mic…")
                dev_name = self.settings.mic_device
                silence_ms = self.settings.vad_silence_ms

                def _open_vad() -> None:
                    try:
                        label = self.listener.start(
                            device_name=dev_name,
                            silence_ms=silence_ms,
                            on_level=lambda lvl, spk: self._sig_vad_level.emit(lvl, spk),
                            on_transcribing=lambda: self._sig_vad_transcribing.emit(),
                            on_transcript=lambda txt: self._sig_vad_transcript.emit(txt),
                            on_error=lambda err: self._sig_voice_error.emit(err),
                        )
                        self._sig_voice_started.emit(label)
                    except Exception as exc:
                        self._sig_voice_error.emit(f"Mic error: {exc}")

                threading.Thread(target=_open_vad, name="skyhover-vad-open", daemon=True).start()
            else:
                self.listener.stop()
                self._reset_mic_button()
                self._apply_state("idle", "Open mic turned off")
            return

        if not self.voice.is_recording:
            self._mic_opening = True
            self.mic_btn.setText("⏳ Opening…")
            self.mic_btn.setEnabled(False)
            self._apply_state("listening", "Opening microphone…")
            dev_name = self.settings.mic_device

            def _open_worker() -> None:
                try:
                    label = self.voice.start(
                        device_name=dev_name,
                        on_level=lambda lvl: self._sig_voice_level.emit(lvl),
                    )
                    self._sig_voice_started.emit(label)
                except Exception as exc:
                    self._sig_voice_error.emit(f"Mic error: {exc}")

            threading.Thread(target=_open_worker, name="skyhover-mic-open", daemon=True).start()
        else:
            pcm, sr, frames, peak, name = self.voice.stop_and_get_pcm()
            self._reset_mic_button()

            if diag := diagnose_recording(name or self._active_mic_label, frames, peak):
                self._append_log("error", diag)
                self.log_view.setVisible(True)
                self.adjustSize()
                self._apply_state("error", diag[:90])
                return

            self._apply_state("thinking", "Transcribing locally (Parakeet V3)…")

            def _stt_worker() -> None:
                try:
                    txt = self.voice.transcribe(pcm, sample_rate=sr)
                    self._sig_voice_text.emit(txt)
                except Exception as exc:
                    self._sig_log.emit("error", f"STT error: {exc}")
                    self._sig_state.emit("idle", "Ready")

            threading.Thread(target=_stt_worker, name="skyhover-stt", daemon=True).start()

    def _on_voice_started(self, label: str) -> None:
        self._mic_opening = False
        self._active_mic_label = label
        self.mic_btn.setEnabled(True)
        self.mic_btn.setText("🔴 Live Mic" if self.settings.hands_free_voice else "⏹ Stop Mic")
        self.mic_btn.setObjectName("recBtn")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        if self.settings.hands_free_voice:
            self._apply_state("listening", f"🎙 Open Mic [░░░░░░░░] — speak anytime ({label})")
        else:
            self._apply_state("listening", f"🎙 Listening [░░░░░░░░] — {label}")

    def _on_voice_level(self, level: float) -> None:
        filled = max(0, min(8, int(round(level * 8))))
        meter = "█" * filled + "░" * (8 - filled)
        self._apply_state("listening", f"🎙 Listening [{meter}] — {self._active_mic_label}")

    def _on_vad_level(self, level: float, is_speaking: bool) -> None:
        if self.engine.is_running:
            return
        filled = max(0, min(8, int(round(level * 8))))
        meter = "█" * filled + "░" * (8 - filled)
        if is_speaking:
            self._apply_state("listening", f"🗣 Hearing you [{meter}] — pause to send")
        else:
            self._apply_state("listening", f"🎙 Open Mic [{meter}] — speak anytime")

    def _on_vad_transcribing(self) -> None:
        if not self.engine.is_running:
            self._apply_state("thinking", "⏳ Transcribing locally…")

    def _on_vad_transcript(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            return
        normalized = clean.lower().strip(" .,!?")
        if self.engine.is_running:
            if normalized in _VOICE_STOP_PHRASES:
                self._append_log("warn", f"Voice interrupt: '{clean}'")
                self.engine.stop("Stopped by voice")
            else:
                self._append_log("warn", f"Busy — say 'stop' to cancel current task (heard: {clean})")
            return
        if self.settings.show_toast:
            self.overlay.show_toast(f"🗣 {clean}", "violet", duration_ms=1800)
        self.input.setText(clean)
        self._on_submit()

    def _on_voice_error(self, message: str) -> None:
        self._mic_opening = False
        if self.listener.is_running:
            self.listener.stop()
        self.test_mic_btn.setEnabled(True)
        self._reset_mic_button()
        self._append_log("error", message)
        self.log_view.setVisible(True)
        self.adjustSize()
        self._apply_state("error", message[:95])

    def _on_voice_transcribed(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            self._apply_state("idle", "No speech heard")
            return
        if self.settings.show_toast:
            self.overlay.show_toast(f"🗣 {clean}", "violet", duration_ms=1800)
        self.input.setText(clean)
        self._on_submit()

    def _on_stt_progress(self, msg: str) -> None:
        if not self.engine.is_running:
            self._apply_state("listening", msg)

    def _on_stt_status(self, ok: bool, msg: str) -> None:
        self.test_mic_btn.setEnabled(True)
        self._append_log("info" if ok else "warn", f"Voice: {msg}")
        if ok and not self.engine.is_running:
            self._apply_state("idle", f"Ready · Voice: {msg}")

    def _apply_state(self, state: str, detail: str) -> None:
        color = _STATE_COLORS.get(state, "#94a3b8")
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 16px;")
        self.status_label.setText(detail)

    def _append_log(self, level: str, message: str) -> None:
        colors = {"user": "#38bdf8", "act": "#34d399", "say": "#e2e8f0", "warn": "#fbbf24", "error": "#f87171"}
        col = colors.get(level, "#94a3b8")
        escaped = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.log_view.append(f'<span style="color:{col}">{escaped}</span>')

    def _show_approval(self, cmd_text: str, reason: str, payload: object) -> None:
        self._pending_approval = payload  # type: ignore[assignment]
        self.approval_card.prompt(cmd_text, reason, self)

    def _on_approval_decided(self, allowed: bool) -> None:
        if self._pending_approval is not None:
            loop, fut = self._pending_approval
            self._pending_approval = None
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_result, allowed)

    def _on_run_finished(self, _ok: bool, _cmds: list) -> None:
        self.run_btn.setText("Run")
        self.run_btn.setObjectName("primaryBtn")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
