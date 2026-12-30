"""Connects the engine and voice input to the island, the settings window and the tray."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import re
import sys
import threading
from collections.abc import Callable, Sequence
from ctypes import wintypes
from functools import partial

from PySide6.QtCore import QAbstractNativeEventFilter, QDate, QLocale, QObject, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLabel, QListWidgetItem, QMenu, QSystemTrayIcon, QWidget

from freefall.capture.displays_win import list_displays

from . import accounts, connectors, correct, fusion, languages, natural_voice, warm_voice
from .config import (
    KEYS_PATH,
    LOGO_ICO_PATH,
    LOGO_PNG_PATH,
    SkyHoverSettings,
    apply_api_keys_to_env,
    load_api_keys,
    save_api_keys,
    short_model,
)
from .engine import EngineCallbacks, SkyHoverEngine, is_hard, valid_step
from .island import NOBODY, Island, Suggestion
from .screen_cache import is_blocked
from . import marks, startup
from .overlay import ScreenOverlay
from .pointer import Pointer
from .rings import Rings
from .phone import PhoneLink
from .routine import Routine
from .providers import detect_installed_clis, is_warm_cli_provider
from .settings_window import Combo, SettingsWindow, button
from .setup_window import SetupWindow
from .theme import Switch, pixmap
from .tour import TourWindow, asked as asks_for_tour
from .undo import wants_undo
from . import screenreader, teach, whereabouts
from .uia import extract_foreground_uia
from .whereabouts import Whereabouts
from .voice import ContinuousVoiceListener, VoiceRecorder, diagnose_recording, list_input_devices, test_microphone
from .wording import closes_mic, end_message, guidance_switch, say, spoken_time, wants_repeat, yes_or_no
from .workflows import WorkflowStore

_VOICE_STOP_PHRASES = frozenset({"stop", "cancel", "abort", "never mind", "nevermind", "pause", "shut up",
    "arrête", "arrete", "arrête-toi", "arrêter", "arrêtez", "annule", "annuler", "laisse tomber", "stoppe"})
_HUM = re.compile(r"^\W*(?:u+[hm]+|h+m+|e+r+m?|a+h+|euh+|m+h*m+|heu+)?\W*$", re.I)  # no answer yet
WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT = 0x0001, 0x0002, 0x0004
VK_SPACE = 0x20
CHAT_QUIET_MS = 20_000  # a microphone opened by name closes after this long without a word
HOTKEY_VOICE = 0x4242
HOTKEY_ASK = 0x4243
WF_HOTKEY_BASE = 0x4300
ASK_KEYS = (
    ("Ctrl + Alt + Space", MOD_CONTROL | MOD_ALT),
    ("Alt + Shift + Space", MOD_ALT | MOD_SHIFT),
    ("Ctrl + Alt + Shift + Space", MOD_CONTROL | MOD_ALT | MOD_SHIFT),
)
VOICE_KEYS = (("Ctrl + Shift + Space", MOD_CONTROL | MOD_SHIFT), ASK_KEYS[2])
ORANGE, SLATE = "#d9730d", "#64748a"

# "SkyHover" is often heard as "sky over" or "sky hover".
_OWN_SETTINGS_RE = re.compile(
    r"^\W*(?:(?:hey|ok|okay|please|can you|could you)\W+)*(?:(?:open|show|go to|launch)\s+(?:me\s+)?)?(?:up\s+)?(?:the\s+)?"
    r"(?:(?:sky\s*h?over|skyhover)(?:['\u2019]?s)?|your)\s+(?:settings?|preferences|options)\W*$",
    re.I,
)
COMMANDS = (
    ("/bg ", "Look something up with a helper", "/bg question"),
    ("/save ", "Save the last task as a workflow", "/save name"),
    ("/workflows", "Show saved workflows", "/workflows"),
    ("/watch ", "Show SkyHover how you do something", "/watch what you do"),
    ("/remember ", "Remember a fact", "/remember fact"),
    ("/memory", "Show what is remembered", "/memory"),
    ("/clear-memory", "Forget everything", "/clear-memory"),
)


def screen_reader_running() -> bool:
    """Whether Narrator, NVDA, JAWS or similar is on: then it reads SkyHover's windows, and we should not."""
    on = ctypes.c_int(0)
    if sys.platform == "win32":
        ctypes.WinDLL("user32").SystemParametersInfoW(0x46, 0, ctypes.byref(on), 0)
    return bool(on.value)


def make_tray_icon() -> QIcon:
    for candidate in (LOGO_ICO_PATH, LOGO_PNG_PATH):
        if candidate.is_file() and not (found := QIcon(str(candidate))).isNull():
            return found
    return QIcon(QPixmap(pixmap("logo", 32)))


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id) -> None:
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, event_type, message):
        if sys.platform == "win32" and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and self._on_hotkey_id(int(msg.wParam)):
                    return True, 0
            except Exception:
                pass
        return False, 0


class SkyHoverUI(QObject):
    """The app's controller. Engine and voice threads reach it only through signals."""

    _sig_state = Signal(str, str)
    _sig_log = Signal(str, str)
    _sig_activity = Signal(str, object)
    _sig_overlay = Signal(object)
    _sig_toast = Signal(str, str)
    _sig_display = Signal(object)
    _sig_context = Signal(int, int)
    _sig_approval = Signal(str, str, object)
    _sig_choice = Signal(str, list, object)
    _sig_marks = Signal(list, int)
    _sig_pointer = Signal(int, int, str)
    _sig_finished = Signal(bool, list)
    _sig_whereabouts = Signal(str)
    _sig_lesson = Signal(int)
    _sig_connectors = Signal()
    _sig_voice_text = Signal(str)
    _sig_voice_started = Signal(str)
    _sig_voice_level = Signal(float)
    _sig_vad_level = Signal(float, bool)
    _sig_vad_transcribing = Signal()
    _sig_vad_begin = Signal()
    _sig_speaking = Signal(bool)
    _sig_voice_model = Signal(str)
    _sig_voice_wanted = Signal(str)
    _sig_vad_partial = Signal(str)
    _sig_vad_pause = Signal(str)
    _sig_vad_resume = Signal()
    _sig_vad_transcript = Signal(str)
    _sig_vad_goes_on = Signal(str)
    _sig_vad_over = Signal(str)
    _sig_voice_error = Signal(str)
    _sig_mic_test = Signal(bool, str)
    _sig_stt_status = Signal(bool, str)
    _sig_stt_progress = Signal(str)
    reopened = Signal()  # SkyHover was started again while running

    def __init__(
        self,
        settings: SkyHoverSettings,
        workflows: WorkflowStore,
        overlay: ScreenOverlay,
        engine: SkyHoverEngine,
        voice: VoiceRecorder | None = None,
        enable_hotkey: bool = True,
        enable_tray: bool = True,
        keys_path=KEYS_PATH,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.workflows = workflows
        self.overlay = overlay
        self.engine = engine
        self.keys_path = keys_path
        self.voice = voice or VoiceRecorder()
        self.listener = ContinuousVoiceListener(silence_ms=settings.vad_silence_ms)
        self.speaker = self.engine.speaker
        self.speaker.set_speaking_callback(self._speaking_changed)
        self._voices_asked: set[str] = set()
        self._set_voices()
        self.speaker.on_missing = self._sig_voice_wanted.emit
        self.speaker.use_reader = settings.use_screen_reader
        self._places = Whereabouts()
        self.island = Island()
        self.rings = Rings()
        self.pointer = Pointer()
        self._labels: list[str] = []  # what there is to choose from, while a question about the screen is open
        self._chosen: marks.Answer | None = None
        self._ringed = False  # the open question is about things ringed on the screen
        self._takes_words = False  # a yes or no that may also be answered in other words
        self.window = SettingsWindow()
        self.window.setWindowIcon(make_tray_icon())
        self._pending_approval: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None = None
        self._pending_choice: tuple[asyncio.AbstractEventLoop, asyncio.Future] | None = None
        self._lead = ""  # the model doing the current job
        self.setup: SetupWindow | None = None
        self.tour: TourWindow | None = None
        self.speech_ready = True  # the app sets this to False while the speech model loads
        self._speech_note = ""
        self._by_voice = False  # the last request was spoken, so an answer probably is too
        self._spoken_answer = False
        self._fetching = False
        self._last_words = ""
        self.last_put: str | int | None = None  # where the last request went: "job", or its number in the list
        self._spoke_until = float("-inf")
        self._watcher: teach.Watcher | None = None  # while the user shows how something is done
        self._remote = False  # the last request came from a phone, so nobody may be at the PC
        self._wants_answer = False  # a question was asked; listen once it has been read
        self._answer_mic = False  # the microphone was opened only for that answer
        self._chat_mic = False  # it was opened by name, and stays open until nothing is said for a while
        self._careful_mic = False  # that one was the last to open: also true for words that arrive as it closes
        self._question = ""  # the open yes-or-no question, as it was read
        self._told_at = 0  # seconds of thinking at the last spoken update
        self._told_step = ""
        self.may_download = False  # the app allows fetching the voice model
        self._answer_timer = QTimer(self)
        self._answer_timer.setSingleShot(True)
        self._answer_timer.timeout.connect(self._stop_waiting_for_answer)
        self._choice = None  # what to do with the answer to our own question
        self._fusion_offered = False
        self._mic_label = ""
        self._mic_opening = False
        self._recent: list[str] = []  # this session only
        self._solo_helpers: dict[int, str] = {}
        self._return_to = 0  # window to give the keyboard back to
        self._wf_hotkeys: dict[int, str] = {}
        self._hotkeys: list[int] = []
        self._hotkey_filter: _HotkeyFilter | None = None
        self.tray: QSystemTrayIcon | None = None

        self._fill_settings()
        self._connect_settings()
        self._connect_island()
        self._connect_engine()
        QApplication.instance().focusChanged.connect(self._read_focus)
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()
        if enable_hotkey and sys.platform == "win32":
            self._register_hotkeys()
        self.refresh_workflows()
        self.phone = PhoneLink(self)
        self.routine = Routine(self)
        self._sig_connectors.connect(self._show_connectors)
        self.engine.connectors.on_change = self._sig_connectors.emit
        self._show_connectors()
        self._refresh_status()
        self.engine.exclude_hwnds = [int(w.winId()) for w in (self.island, self.overlay, self.window, self.pointer)]
        self._apply_capture()
        self.island.place(settings.island_pos)

    def show(self) -> None:
        self.island.show()
        self.island.sync(animate=False)

    def close(self) -> None:
        with contextlib.suppress(RuntimeError, TypeError):
            QApplication.instance().focusChanged.disconnect(self._read_focus)
        if self._watcher is not None:
            self._watcher.stop()
        self.phone.close()
        self.routine.close()
        self.rings.clear()
        self.pointer.close()
        self._release_hotkeys()
        if self.listener.is_running:
            self.listener.stop()
        if self.tray:
            self.tray.hide()
        self.window.close()
        if self.setup:
            self.setup.close()
        if self.tour:
            self.tour.blockSignals(True)  # closing SkyHover is not the end of the tour
            self.tour.close()
        self.island.close()

    # Wiring --------------------------------------------------------------------

    def _connect_island(self) -> None:
        i = self.island
        i.ask_requested.connect(self.open_ask)
        self.reopened.connect(self._on_reopened)
        i.text_changed.connect(lambda _t: self._refresh_suggestions())
        i.dismissed.connect(self.close_ask)
        i.mic_clicked.connect(self.toggle_voice)
        i.stop_clicked.connect(lambda: self.engine.stop("Stopped"))
        i.undo_clicked.connect(self.offer_undo)
        i.lesson_over.connect(self.end_lesson)
        i.resume_clicked.connect(lambda: self.engine.give_back())
        i.memory_clicked.connect(lambda: self.window.memory_switch.setChecked(not self.settings.persistent_memory))
        i.settings_clicked.connect(lambda: self._open_settings("Models"))
        i.decided.connect(self._on_decided)
        i.chosen.connect(self._on_chosen)
        i.worded.connect(self._on_worded)
        self.rings.picked.connect(i.choose)
        self.rings.on_windows = self._own_rings
        i.moved.connect(self._on_moved)
        i.on_area = lambda area: setattr(self.engine, "own_area", area)

    def _connect_engine(self) -> None:
        self._sig_state.connect(self._on_state)
        self._sig_log.connect(self._append_log)
        self._sig_activity.connect(self._on_activity)
        self._sig_overlay.connect(self._on_overlay)
        self._sig_toast.connect(self._on_toast)
        self._sig_display.connect(self.overlay.set_target_display)
        self._sig_context.connect(self._on_context)
        self._sig_approval.connect(self._on_approval)
        self._sig_choice.connect(self._on_choice)
        self._sig_marks.connect(self._on_marks)
        self._sig_pointer.connect(self.pointer.show_at)
        self._sig_finished.connect(self._on_finished)
        self._sig_whereabouts.connect(self._on_whereabouts)
        self._sig_lesson.connect(lambda n: self._watcher and self.island.set_watching(True, self._watcher.lesson.goal, n))
        self._sig_voice_text.connect(self._on_voice_text)
        self._sig_voice_started.connect(self._on_voice_started)
        self._sig_voice_level.connect(lambda level: self._on_level(level))
        self._sig_vad_level.connect(self._on_level)
        self._sig_vad_transcribing.connect(lambda: self._listening_text("One moment"))
        self._sig_vad_transcript.connect(self._on_vad_transcript)
        self._sig_vad_goes_on.connect(self._on_goes_on)
        self._sig_vad_over.connect(self._on_over)
        self._sig_vad_goes_on.connect(lambda _t: self._chat_mic and self._answer_timer.start(CHAT_QUIET_MS))
        self._sig_vad_begin.connect(self.engine.begin_speech)
        # A noise can begin like speech and never become words, so an open microphone always has an end
        self._sig_vad_begin.connect(lambda: self._answer_timer.start(60_000) if self._chat_mic else self._answer_timer.stop())
        self._sig_vad_transcript.connect(lambda _t: self._chat_mic and self._answer_timer.start(CHAT_QUIET_MS))
        self._sig_speaking.connect(self._on_speaking)
        self._sig_voice_model.connect(self.window.say_status.setText)
        self._sig_voice_wanted.connect(self.fetch_voice)
        self._sig_vad_partial.connect(self._on_words)
        self._sig_vad_pause.connect(self._on_pause)
        self._sig_vad_resume.connect(self.engine.drop_prepared)
        self._sig_voice_error.connect(self._on_voice_error)
        self._sig_mic_test.connect(self._on_mic_tested)
        self._sig_stt_status.connect(self._on_stt_status)
        self._sig_stt_progress.connect(self._on_stt_progress)

        async def _approval(cmd_text: str, reason: str) -> bool:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._sig_approval.emit(cmd_text, reason, (loop, fut))
            return await fut

        async def _choice(question: str, labels: list[str]) -> marks.Answer | None:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._sig_choice.emit(question, labels, (loop, fut))
            return await fut

        self.engine.cb = EngineCallbacks(
            on_state=self._sig_state.emit,
            on_log=self._sig_log.emit,
            on_overlay=self._sig_overlay.emit,
            on_toast=self._sig_toast.emit,
            on_display_changed=self._sig_display.emit,
            on_context_update=self._sig_context.emit,
            on_approval=_approval,
            on_choice=_choice,
            on_marks=self._sig_marks.emit,
            on_pointer=self._sig_pointer.emit,
            on_clear_view=self.pointer.step_aside,
            on_run_finished=self._sig_finished.emit,
            on_activity=self._sig_activity.emit,
        )

    def _connect_settings(self) -> None:
        w = self.window
        w.model_combo.currentIndexChanged.connect(self._on_model)
        w.sub_model_combo.currentIndexChanged.connect(self._on_helper_model)
        w.hard_model_combo.currentIndexChanged.connect(lambda: self._save(hard_model=str(w.hard_model_combo.currentData())))
        w.fusion_btn.clicked.connect(self._on_fusion)
        w.accounts_btn.clicked.connect(self.open_setup)
        w.tour_btn.clicked.connect(self.open_tour)
        w.shown.connect(self._refresh_fusion)
        w.helpers_switch.toggled.connect(self._on_helpers)
        w.max_helpers_combo.currentIndexChanged.connect(lambda: self._save(max_helpers=w.max_helpers_combo.currentData()))
        w.context_btn.clicked.connect(lambda: self.engine.reset_session_context(rewarm=True))
        w.add_model_btn.clicked.connect(self._add_model)
        w.mode_combo.currentIndexChanged.connect(self._on_mode)
        w.app_edit.textChanged.connect(lambda t: self._save(background_app=t.strip()))
        w.safety_switch.toggled.connect(self._on_safety)
        w.check_combo.currentIndexChanged.connect(lambda: self._save(check_results=w.check_combo.currentData()))
        w.vision_combo.currentIndexChanged.connect(lambda: self._save(vision_mode=w.vision_combo.currentData()))
        w.display_combo.currentIndexChanged.connect(
            lambda: self._save(display_mode=str(w.display_combo.currentData() or "active")) or self._show_rows()
        )
        w.stay_switch.toggled.connect(lambda on: self._save(stay_on_monitor=on))
        w.hands_switch.toggled.connect(lambda on: self._save(own_hands=on))
        w.capture_switch.toggled.connect(self._on_capture)
        w.reader_switch.toggled.connect(self._on_reader_switch)
        w.tts_switch.toggled.connect(lambda on: self._save(speak_answers=on))
        w.mic_combo.currentIndexChanged.connect(lambda: self._save(mic_device=str(w.mic_combo.currentData() or "")))
        w.hands_free_switch.toggled.connect(self._on_hands_free)
        w.ahead_switch.toggled.connect(self._on_work_ahead)
        w.cut_switch.toggled.connect(lambda on: self._save(cut_in=on))
        w.guide_switch.toggled.connect(self._on_guidance)
        w.voice_combo.currentIndexChanged.connect(self._on_voice_choice)
        w.french_combo.currentIndexChanged.connect(self._on_voice_choice)
        w.speed_combo.currentIndexChanged.connect(self._on_voice_choice)
        for combo in w.language_combos:
            combo.currentIndexChanged.connect(self._on_languages)
        w.names_edit.editingFinished.connect(
            lambda: self._save(known_names=[n.strip() for n in w.names_edit.text().split(",") if n.strip()][:60])
        )
        w.hear_btn.clicked.connect(lambda: self.speaker.speak(say("sample", "en"), "en"))
        w.hear_french_btn.clicked.connect(lambda: self.speaker.speak(say("sample", "fr"), "fr"))
        w.refresh_mic_btn.clicked.connect(self._fill_mics)
        w.test_mic_btn.clicked.connect(self._test_mic)
        w.memory_switch.toggled.connect(self._on_memory)
        w.view_memory_btn.clicked.connect(self._show_memory)
        w.clear_memory_btn.clicked.connect(self._clear_memory)
        w.cache_switch.toggled.connect(self._on_cache)
        w.back_switch.toggled.connect(lambda on: self._save(keep_way_back=on))
        w.undo_btn.clicked.connect(lambda: self.offer_undo() or self.island.show_result(False, "There is nothing I can undo."))
        w.clear_undo_btn.clicked.connect(self.engine.net.clear)
        w.view_cache_btn.clicked.connect(self._show_cache)
        w.clear_cache_btn.clicked.connect(self.engine.screen_cache.clear)
        w.blocked_edit.editingFinished.connect(self._on_blocked)
        w.run_wf_btn.clicked.connect(self._run_selected_workflow)
        w.wf_list.itemDoubleClicked.connect(lambda _i: self._run_selected_workflow())
        w.save_wf_btn.clicked.connect(self.save_last_workflow)
        w.add_connector_btn.clicked.connect(self._add_connector)
        w.connector_text.returnPressed.connect(self._add_connector)
        w.import_connectors_btn.clicked.connect(self._import_connectors)
        w.teach_btn.clicked.connect(self._teach_from_settings)
        w.wf_list.currentItemChanged.connect(lambda *_a: self._show_steps())
        w.wf_steps.textChanged.connect(lambda: w.save_steps_btn.setEnabled(True))
        w.save_steps_btn.clicked.connect(self._save_steps)
        w.del_wf_btn.clicked.connect(self._delete_selected_workflow)
        w.save_keys_btn.clicked.connect(self._save_keys)

    # Settings --------------------------------------------------------------------

    def _save(self, **changes) -> None:
        for name, value in changes.items():
            setattr(self.settings, name, value)
        self.settings.save()

    def _fill_settings(self) -> None:
        s, w = self.settings, self.window
        self._fill_models()
        w.helpers_switch.setChecked(s.subagents_enabled)
        w.max_helpers_combo.pick(max(1, min(4, s.max_helpers)))
        w.mode_combo.pick(s.mode)
        w.app_edit.setText(s.background_app)
        w.safety_switch.setChecked(s.safety_mode == "safety")
        w.vision_combo.pick(s.vision_mode)
        w.check_combo.pick(s.check_results)
        w.stay_switch.setChecked(s.stay_on_monitor)
        w.hands_switch.setChecked(s.own_hands)
        w.capture_switch.setChecked(s.hide_from_recordings)
        w.tts_switch.setChecked(s.speak_answers)
        w.reader_switch.setChecked(s.use_screen_reader)
        w.hands_free_switch.setChecked(s.hands_free_voice)
        w.ahead_switch.setChecked(s.work_ahead)
        w.cut_switch.setChecked(s.cut_in)
        w.guide_switch.setChecked(s.eyes_free)
        w.voice_combo.pick(s.voice_name)
        w.french_combo.pick(s.voice_french)
        self._show_languages()
        w.names_edit.setText(", ".join(s.known_names))
        w.speed_combo.pick(min((w.speed_combo.itemData(i) for i in range(w.speed_combo.count())), key=lambda v: abs(v - s.voice_speed)))
        w.memory_switch.setChecked(s.persistent_memory)
        w.cache_switch.setChecked(s.screen_cache)
        w.back_switch.setChecked(s.keep_way_back)
        w.blocked_edit.setText(", ".join(s.cache_blocked_apps))
        w.blocked_edit.setCursorPosition(0)
        for var, value in load_api_keys(self.keys_path).items():
            w.key_edits[var].setText(value)
        w.local_url_edit.setText(s.local_qwen_url)
        w.ollama_url_edit.setText(s.ollama_url)
        w.show_clis(detect_installed_clis())
        self._fill_displays()
        self._fill_mics()
        self._show_rows()

    def _show_rows(self) -> None:
        w = self.window
        w.sub_model_row.setVisible(self.settings.subagents_enabled)
        w.max_helpers_row.setVisible(self.settings.subagents_enabled)
        w.app_row.setVisible(self.settings.mode == "background")
        w.stay_row.setVisible(self.settings.display_mode != "active")
        w.ahead_row.setVisible(self.settings.hands_free_voice)

    def _fill_models(self) -> None:
        w = self.window
        for combo, field in (
            (w.model_combo, "provider"), (w.sub_model_combo, "subagent_provider"), (w.hard_model_combo, "hard_model")
        ):  # fmt: skip
            combo.blockSignals(True)
            combo.clear()
            if combo is w.hard_model_combo:
                combo.addItem("Same as the main model", "")
            for label, spec in self.settings.model_presets:
                combo.addItem(label, spec)
            current = getattr(self.settings, field)
            if not combo.pick(current):  # a model set by hand in settings.json
                combo.addItem(current, current)
                combo.pick(current)
            combo.blockSignals(False)

    def _fill_displays(self) -> None:
        combo = self.window.display_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("The one I'm using", "active")
        if sys.platform == "win32":
            try:
                for d in list_displays():
                    main = ", main" if d.is_main else ""
                    combo.addItem(f"Display {d.display_id} ({int(d.width_pt)} × {int(d.height_pt)}{main})", str(d.display_id))
            except Exception:
                pass
        if not combo.pick(self.settings.display_mode):  # switched off or unplugged: say so instead of showing another one
            combo.addItem(f"Display {self.settings.display_mode} (not connected)", self.settings.display_mode)
            combo.pick(self.settings.display_mode)
        combo.blockSignals(False)

    def _fill_mics(self) -> None:
        combo = self.window.mic_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Windows default", "")
        for dev in list_input_devices():
            combo.addItem(dev.label, dev.name)
        combo.pick(self.settings.mic_device)
        combo.blockSignals(False)

    def _refresh_status(self) -> None:
        s = self.settings
        lead = short_model(s.provider)
        models = f"{lead}, with {short_model(s.subagent_provider)} helpers" if s.subagents_enabled else lead
        self.island.formation.lead_name = lead
        self.island.set_status(asks=s.safety_mode == "safety", practice=s.mode == "dry-run", models=models, memory=s.persistent_memory)

    def _open_settings(self, section: str = "") -> None:
        self._return_to = 0
        self.island.set_asking(False)
        self.window.open(section)

    def _on_model(self) -> None:
        self._save(provider=str(self.window.model_combo.currentData()))
        self._refresh_status()
        self.engine.warm_up_provider()

    def _on_helper_model(self) -> None:
        spec = str(self.window.sub_model_combo.currentData())
        self._save(subagent_provider=spec)
        self._refresh_status()
        if is_warm_cli_provider(spec):
            self.engine.warm_up_provider(spec)

    def _refresh_fusion(self) -> None:
        about, button = self.window.fusion_row.about, self.window.fusion_btn  # type: ignore[attr-defined]
        about.setVisible(True)
        button.setText("Disconnect" if fusion.installed() else "Connect")
        button.setEnabled(fusion.available())
        if not fusion.available():
            about.setText("Fusion wasn't found on this PC.")
        elif not fusion.installed():
            about.setText("Adds a small add-in to Fusion so models can build with exact, checked scripts instead of clicks.")
        elif fusion.connected():
            about.setText("Connected. Models can build with scripts in the open design.")
        else:
            about.setText(
                "Added. Restart Fusion to finish, or in Fusion press Shift + S, open Add-Ins and run SkyHover."
            )

    def _on_fusion(self) -> None:
        try:
            fusion.uninstall() if fusion.installed() else fusion.install()
        except OSError as exc:
            self.window.fusion_row.about.setText(str(exc))  # type: ignore[attr-defined]
            return
        self._refresh_fusion()

    def _on_helpers(self, on: bool) -> None:
        self._save(subagents_enabled=on)
        self._show_rows()
        self._refresh_status()
        if on and is_warm_cli_provider(self.settings.subagent_provider):
            self.engine.warm_up_provider(self.settings.subagent_provider)

    def _add_model(self) -> None:
        w = self.window
        label, spec = w.custom_label.text().strip(), w.custom_spec.text().strip()
        about = w.custom_row.about  # type: ignore[attr-defined]
        about.setVisible(True)
        if not label or ":" not in spec:
            about.setText("Enter a name, and a model such as ollama:llama3.2-vision.")
            return
        if any(len(p) >= 2 and p[1] == spec for p in self.settings.model_presets):
            about.setText("That model is already in the list.")
            return
        self._save(model_presets=[*self.settings.model_presets, [label, spec]])
        self._fill_models()
        w.custom_label.clear()
        w.custom_spec.clear()
        about.setText(f"Added {label}. You can choose it above.")

    def _on_mode(self) -> None:
        self._save(mode=str(self.window.mode_combo.currentData()))
        self._show_rows()
        self._refresh_status()

    def _on_safety(self, on: bool) -> None:
        self._save(safety_mode="safety" if on else "yolo")
        self._refresh_status()

    def _on_capture(self, on: bool) -> None:
        self._save(hide_from_recordings=on)
        self._apply_capture()

    def _apply_capture(self) -> None:
        self.island.protect(self.settings.hide_from_recordings)
        self.rings.hidden_from_recordings = self.settings.hide_from_recordings
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            affinity = 0x11 if self.settings.hide_from_recordings else 0
            ctypes.WinDLL("user32").SetWindowDisplayAffinity(wintypes.HWND(int(self.overlay.winId())), affinity)
            ctypes.WinDLL("user32").SetWindowDisplayAffinity(wintypes.HWND(int(self.pointer.winId())), affinity)

    def _on_hands_free(self, on: bool) -> None:
        self._mic_off()
        self._save(hands_free_voice=on)
        self._show_rows()

    def _on_work_ahead(self, on: bool) -> None:
        self._mic_off()
        self._save(work_ahead=on)

    def _on_memory(self, on: bool) -> None:
        self._save(persistent_memory=on)
        self.engine.keep_job(on)
        self._refresh_status()
        if not on:
            self.engine.reset_session_context(rewarm=False)

    def _show_memory(self) -> None:
        block = self.engine.memory.format_prompt_block(max_chars=4000)
        self._append_log("info", block or "Nothing is remembered yet.")
        self._open_settings("Activity")

    def _clear_memory(self) -> None:
        self.engine.memory.clear(include_pinned=True)
        self.engine.job.clear()
        self.engine.reset_session_context(rewarm=False)
        about = self.window.memory_row.about  # type: ignore[attr-defined]
        about.setText("Cleared.")
        about.setVisible(True)
        self._append_log("warn", "Cleared everything SkyHover remembered.")

    def _on_cache(self, on: bool) -> None:
        self._save(screen_cache=on)
        if on:
            self.engine.screen_cache.start()
        else:
            self.engine.screen_cache.stop()

    def _show_cache(self) -> None:
        self._append_log("info", self.engine.screen_cache.history_block() or "No earlier screens are kept right now.")
        self._open_settings("Activity")

    def _on_languages(self) -> None:
        self._choose_languages([str(c.currentData() or "") for c in self.window.language_combos])

    def _choose_languages(self, picked: list[str]) -> None:
        self._save(spoken_languages=languages.valid(picked) if picked[0] else [])
        self._show_languages()

    def _show_languages(self) -> None:
        """What is chosen, without gaps or the same one twice. From now on speech is heard as these."""
        mine = self.settings.spoken_languages
        languages.choose(mine)
        if main := languages.main():
            self.engine.speaker_language = self.speaker.language = main
        for n, combo in enumerate(self.window.language_combos):
            combo.blockSignals(True)
            combo.pick(mine[n] if n < len(mine) else "")
            combo.setEnabled(n <= len(mine))
            combo.blockSignals(False)
        self.window.more_languages_row.setVisible(bool(mine))
        if self.tour is not None:
            self.tour.show_languages(mine)

    def _on_blocked(self) -> None:
        apps = [a.strip() for a in self.window.blocked_edit.text().split(",") if a.strip()]
        if apps != self.settings.cache_blocked_apps:
            self._save(cache_blocked_apps=apps)
            self.engine.screen_cache.clear()

    def _save_keys(self) -> None:
        w = self.window
        save_api_keys({k: e.text().strip() for k, e in w.key_edits.items()}, self.keys_path)
        apply_api_keys_to_env(self.keys_path, override=True)
        self._save(
            local_qwen_url=w.local_url_edit.text().strip() or self.settings.local_qwen_url,
            ollama_url=w.ollama_url_edit.text().strip() or self.settings.ollama_url,
        )
        w.keys_status.setText("Saved.")
        if not self.settings.setup_done and self.setup is not None:
            if accounts.key_choice():
                self.window.close()
                self.setup.connected("key")
            return
        self.engine.warm_up_provider()

    def _on_moved(self, x: int, y: int) -> None:
        self._save(island_pos=[x, y])

    # Speaking and being answered ------------------------------------------------------

    def _speaking_changed(self, speaking: bool) -> None:  # from any thread
        saying = self.speaker.saying if speaking and self.settings.cut_in else ""
        self.listener.set_muted(speaking, saying)
        self.routine.waker.set_muted(speaking, saying)
        self._sig_speaking.emit(speaking)

    def _on_speaking(self, speaking: bool) -> None:
        if speaking or self.speaker.busy:
            if self._chat_mic:
                self._answer_timer.stop()
            return
        if self._chat_mic:
            self._answer_timer.start(CHAT_QUIET_MS)  # time to react to what was said
        if self.island.confirming:
            self.island.restart_countdown(60 if self.settings.eyes_free or self.island.choosing else 30)  # time to answer, not to listen
        if self._wants_answer:
            self._listen_for_answer()

    def _expect_answer(self) -> None:
        """A question is open. Listen as soon as it has been read, if the user is using their voice."""
        self._wants_answer = True
        if not self.speaker.busy:
            self._listen_for_answer()

    def _listen_for_answer(self) -> None:
        self._wants_answer = False
        if self._chat_mic:
            self._answer_timer.start(25000)
        if self.listener.is_running or self.voice.is_recording or self._mic_opening or not self.speech_ready:
            return
        if not (self.settings.eyes_free or self._by_voice):
            return
        self._answer_mic = True
        self._answer_timer.start(45000 if self.settings.eyes_free else 25000)
        self._start_listener()

    def _stop_waiting_for_answer(self) -> None:
        if self._answer_mic or self._chat_mic:
            self._mic_off()

    def _answered(self) -> None:
        """The question is settled: close a microphone that was opened only for it."""
        self._wants_answer = False
        if self._answer_mic:
            self._mic_off()

    def _take_answer(self, text: str, *, tell: Callable[[str], None] | None = None) -> bool:
        """Use spoken words as the answer to an open question. True if there was one. `tell`: how to reply."""
        if not self.island.confirming:
            return False
        lang = self.engine.speaker_language
        tell = tell or self.speaker.speak
        if self.island.choosing:
            if wants_repeat(text):
                tell(self._question)
                return True
            n = marks.picked(text, self._labels)
            if n is None and self.engine.is_running and text.lower().strip(" .,!?") in _VOICE_STOP_PHRASES - {"pause"}:
                self.engine.stop("Stopped by voice")
                return True
            if n is None and (len(text.split()) < 2 if self._ringed else _HUM.match(text)):
                tell(say("say_number" if self._ringed else "own_words" if self._labels else "say_it", lang))
                return True
            self._spoken_answer = True
            if n is None:  # not one of the choices, but something the model should hear
                self._chosen = marks.Answer(words=text)
            self.island.choose(-1 if n is None else n)
            return True
        if wants_repeat(text):
            tell(self._question)
        elif (answer := yes_or_no(text, lang)) is None:
            if self._pending_approval is not None and correct.changes(text):  # "no wait, the other one"
                self._spoken_answer = True
                self.routine.change(text, spoken=True, remote=self._remote, careful=True)
                return True
            if self._takes_words and len(text.split()) >= 2:  # neither yes nor no, but it says what they do mean
                self._spoken_answer, self._chosen = True, marks.Answer(words=text)
                self.island.decide(False)
                return True
            buttons = [self.island.allow_btn.text(), self.island.deny_btn.text()]
            if self._choice is not None and (n := marks.by_name(text, buttons)) is not None:  # "this job", "after"
                self._spoken_answer = True
                self.island.decide(n == 0)
                return True
            tell(say("unclear", lang))
        else:
            self._spoken_answer = True
            tell(say("allowed" if answer else "refused", lang))
            self.island.decide(answer)
        return True

    def _ask_aloud(self, question: str) -> None:
        self._question = question
        self._spoken_answer = False
        if self._remote and not self.settings.eyes_free:
            return  # it is answered on the phone, not in an empty room
        if self.settings.speak_answers or self.settings.eyes_free:
            self.speaker.speak(question)
        self._expect_answer()

    def _on_guidance(self, on: bool) -> None:
        """Voice guidance: everything is spoken, and risky steps are always asked about."""
        if on == self.settings.eyes_free:
            return
        self._save(eyes_free=on)
        self.window.guide_switch.setChecked(on)
        if on:
            self._on_safety(True)
            self.window.safety_switch.setChecked(True)
        self.speaker.speak(say("guide_on" if on else "guide_off", self.engine.speaker_language))

    def _on_reader_switch(self, on: bool) -> None:
        self._save(use_screen_reader=on)
        self.speaker.use_reader = on

    def _set_voices(self) -> None:
        s = self.settings
        self.speaker.voice, self.speaker.voice_french, self.speaker.speed = s.voice_name, s.voice_french, s.voice_speed

    def _on_voice_choice(self) -> None:
        w = self.window
        self._save(voice_name=str(w.voice_combo.currentData()), voice_french=str(w.french_combo.currentData()), voice_speed=float(w.speed_combo.currentData()))
        self._set_voices()
        self.fetch_voice("fr" if self.sender() is w.french_combo else "")

    def _wanted_voices(self) -> list[tuple[str, int, object]]:
        """(what it is called, size in MB, its installer) for chosen voices that are not on this PC."""
        out: list[tuple[str, int, object]] = []
        french_here = self.engine.speaker_language == "fr" or QLocale.system().language() == QLocale.Language.French
        for lang, voice in (("en", self.settings.voice_name), ("fr", self.settings.voice_french)):
            if voice in warm_voice.VOICES:
                if (lang == "en" or french_here or lang in self._voices_asked) and not warm_voice.installed(lang):
                    out.append(("the warm voice", warm_voice.size_mb(lang), partial(warm_voice.install, lang)))
            elif voice != "windows" and not natural_voice.installed() and not any(o[0] == "the natural voice" for o in out):
                out.append(("the natural voice", natural_voice.SIZE_MB, natural_voice.install))
        return out

    def fetch_voice(self, lang: str = "") -> None:
        """Download the chosen voices once, in the background. Another voice speaks until then."""
        if lang:
            self._voices_asked.add(lang)
        if not self.may_download or self._fetching or not (wanted := self._wanted_voices()):
            return
        self._fetching = True

        def _work() -> None:
            try:
                for name, size, install in wanted:
                    last = [-1]

                    def _progress(share: float) -> None:
                        if (percent := int(share * 100)) != last[0]:
                            last[0] = percent
                            self._sig_voice_model.emit(f"Downloading {name}, {percent}% of {size} MB. Until then you hear another one.")

                    install(_progress)  # type: ignore[operator]
                self._sig_voice_model.emit("The voices are ready. They run on this PC.")
            except Exception:
                self._sig_voice_model.emit("The voice didn't download. SkyHover tries again next time; until then you hear another one.")
            finally:
                self._fetching = False

        threading.Thread(target=_work, name="skyhover-voice-model", daemon=True).start()

    def _guide_activity(self, kind: str, data: dict) -> None:
        """Progress for someone who cannot see the island."""
        lang = self.engine.speaker_language
        if kind == "task":
            self._told_at, self._told_step = 0, ""
            self.speaker.tone("heard")
        elif kind == "plan" and data["progress"] and data["progress"][2] != self._told_step:
            n, total, what = data["progress"]
            if total > 1 and (self._told_step or n > 1):  # not while the plan is still being written
                self.speaker.speak(say("step", lang, n=n, total=total, what=what))
            self._told_step = what
        elif kind == "thinking":
            seconds = int(self.island.pace.elapsed())
            if seconds - self._told_at >= 30 and not self.speaker.busy:
                self._told_at = seconds
                if data.get("stalled"):
                    self.speaker.speak(say("quiet", lang, who=self._lead))
                else:
                    time_text = spoken_time(seconds)
                    self.speaker.speak(say("still", lang, time=time_text.replace("seconds", "secondes") if lang == "fr" else time_text))

    def _read_focus(self, _old, new) -> None:
        """Read the control the keyboard is on in SkyHover's own windows, unless a screen reader does."""
        if new is None or not self.settings.eyes_free or screen_reader_running():
            return
        if new.window() not in (self.window, self.setup, self.tour):
            return
        name = new.accessibleName() or (new.text() if hasattr(new, "text") else "")
        state = ""
        if hasattr(new, "isCheckable") and new.isCheckable():
            state = "on" if new.isChecked() else "off"
        elif hasattr(new, "currentText"):
            state = new.currentText()
        self.speaker.stop()
        self.speaker.speak(". ".join(filter(None, (name, state, new.accessibleDescription()))), "en")

    # First start ---------------------------------------------------------------------

    def open_setup(self) -> None:
        if self.setup is None:
            self.setup = SetupWindow()
            self.setup.setWindowIcon(make_tray_icon())
            self.setup.chosen.connect(self._use_account)
            self.setup.finished.connect(self._finish_setup)
            self.setup.keys_wanted.connect(lambda: self.window.open("Keys"))
            self.setup.announce.connect(lambda text: self.speaker.speak(text, "en") if self.settings.eyes_free else None)
            self.setup.voice_wanted.connect(lambda: self._on_guidance(not self.settings.eyes_free))
            self.engine.exclude_hwnds.append(int(self.setup.winId()))
        self.setup.open()
        if not self.settings.setup_done and not self.settings.eyes_free and (not screen_reader_running() or self.speaker.reader.name):
            self.speaker.speak(say("welcome", "en"), "en")

    def _use_account(self, account: str) -> None:
        main, hard, helper = (
            accounts.MODELS[account] if account in accounts.MODELS else (accounts.key_choice() or self.settings.provider, "", "")
        )
        self._save(provider=main, hard_model=hard, subagent_provider=helper or main, subagents_enabled=False)
        self._fill_models()
        self.window.helpers_switch.setChecked(False)
        self._refresh_status()

    def _finish_setup(self, control: bool) -> None:
        """The last step. Risky steps are confirmed either way until the user decides otherwise."""
        self._save(setup_done=True, mode="drive" if control else "dry-run", safety_mode="safety")
        self.window.mode_combo.pick(self.settings.mode)
        self.window.safety_switch.setChecked(True)
        self._refresh_status()
        if self.setup:
            self.setup.close()
        self.engine.warm_up_provider()
        self.fetch_voice()
        if self.settings.tour_seen:
            self.open_ask()
        else:
            self.open_tour()

    def open_tour(self) -> None:
        if self.tour is None:
            self.tour = TourWindow()
            self.tour.setWindowIcon(make_tray_icon())
            self.tour.tried.connect(self._try_out)
            self.tour.wanted.connect(self._open_settings)
            self.tour.spoken.connect(self._choose_languages)
            self.tour.announce.connect(lambda text: (self.speaker.stop(), self.speaker.speak(text, "en")) if self.settings.eyes_free else None)
            self.tour.over.connect(self._tour_over)
            self.engine.exclude_hwnds.append(int(self.tour.winId()))
        w = self.window
        self.tour.open(ask_keys=w.ask_keys.text(), voice_keys=w.voice_keys.text(), spoken=self.settings.spoken_languages)

    def _try_out(self, words: str) -> None:
        """An example from the tour, for the user to send."""
        self.open_ask()
        if self.island.asking:
            self.island.input.setText(words)

    def _tour_over(self) -> None:
        self.speaker.stop()
        first = not self.settings.tour_seen
        self._save(tour_seen=True)
        if first and not self.engine.is_running:
            self.open_ask()

    # Asking ----------------------------------------------------------------------

    def open_ask(self) -> None:
        if self.island.confirming:
            return
        if not self.island.isVisible():
            self.island.show()
        self._remember_window()
        self._refresh_suggestions()
        self.engine.user_typing = self.engine.is_running and not self.engine.paused  # their keys must not mix with the job's
        self.island.set_asking(True)

    def _on_reopened(self) -> None:
        self.island.show()
        self.island.raise_()
        self.open_ask()

    def close_ask(self) -> None:
        self.engine.user_typing = False
        if self.island.asking:
            active = self.island.isActiveWindow()
            self.island.set_asking(False)
            if active:
                self._give_back_keyboard()

    def _remember_window(self) -> None:
        if sys.platform == "win32":
            hwnd = int(ctypes.WinDLL("user32").GetForegroundWindow() or 0)
            if hwnd not in self.engine.exclude_hwnds:
                self._return_to = hwnd

    def _give_back_keyboard(self) -> None:
        """Typing goes to the front window, so return to the app the user came from."""
        hwnd, self._return_to = self._return_to, 0
        if hwnd and sys.platform == "win32":
            ctypes.WinDLL("user32").SetForegroundWindow(wintypes.HWND(hwnd))

    def _refresh_suggestions(self) -> None:
        text = self.island.input.text().strip()
        low = text.lower()
        items: list[Suggestion] = []
        if low.startswith("/"):
            for command, what, usage in COMMANDS:
                if low.startswith(command.strip()) and (len(text) > len(command.strip()) or not command.endswith(" ")):
                    items.insert(0, Suggestion(what, "Enter", "slash", run=lambda t=text: self.submit(t)))
                elif command.startswith(low):
                    items.append(Suggestion(what, usage, "slash", SLATE, lambda c=command: self._fill_command(c)))
            self.island.set_suggestions(items)
            return
        busy = self.engine.is_running and not self.engine.paused
        if text:
            if busy and correct.changes(text):
                items.append(Suggestion("Change this job", "Enter", "go", run=lambda: self.submit(text)))
            else:
                items.append(Suggestion("Do this after that" if busy else "Do this now", "Enter", "go", run=lambda: self.submit(text)))
                if busy:
                    items.append(Suggestion("Change this job", "Now", "go", SLATE, lambda: self._change_job(text)))
        elif self.routine.list.items:
            # First comes something harmless, as Enter runs the first line
            count = f"{len(self.routine.list.items)} waiting"
            if self.routine.held and not busy:
                items.append(Suggestion("Go on with the list", count, "go", run=self._go_list))
            else:
                items.append(Suggestion("Show the whole list", count, "list", run=lambda: self._open_settings("Jobs")))
            for n, job in enumerate(self.routine.list.items[:3], 1):
                items.append(Suggestion(f"{n}. {job.text}", "Waiting, click to remove", "clock", SLATE, lambda i=job.id: self._drop_waiting(i)))
        for wf in self.workflows.list_workflows():
            if len(items) < 4 and low in wf.name.lower():
                steps = f"Workflow, {len(wf.commands)} step{'s' if len(wf.commands) != 1 else ''}"
                items.append(Suggestion(wf.name, steps, "replay", ORANGE, lambda n=wf.name: self._run_workflow(n)))
        for past in self._recent:
            if len(items) < 5 and low in past.lower() and past.lower() != low:
                items.append(Suggestion(past, "Asked earlier", "clock", SLATE, lambda p=past: self.submit(p)))
        self.island.set_suggestions(items)

    def _change_job(self, text: str) -> None:
        self.island.input.clear()
        self.close_ask()
        if not self.routine.change(text, remote=self._remote):
            self.submit(text)

    def _drop_waiting(self, id: int) -> None:
        self.routine.list.remove(id)
        self._refresh_suggestions()

    def _go_list(self) -> None:
        self.close_ask()
        self.routine.go()

    def _fill_command(self, command: str) -> None:
        if command.endswith(" "):
            self.island.input.setText(command)
            self.island.input.setCursorPosition(len(command))
        else:
            self.submit(command)

    def submit(self, text: str, *, by_voice: bool = False, remote: bool = False, display: int = 0, spoken: bool = False, also: Sequence[str] = (), careful: bool = False) -> None:
        """Run a request or a /command. `careful`: risky steps need a yes, whatever the settings say. `remote`: it was asked for on a phone, which shows `display`."""
        text = text.strip()
        if not text:
            return
        self._by_voice, self._remote, self._last_words = by_voice, remote, text
        self._answered()
        if (guide := guidance_switch(text)) is not None or wants_repeat(text):
            self.engine.drop_prepared()
            self.island.input.clear()
            self.close_ask()
            if guide is not None:
                self._on_guidance(guide)
            elif not self.speaker.repeat():
                self.speaker.speak(say("nothing_said", self.engine.speaker_language))
            return
        self.island.input.clear()
        self.close_ask()
        if self._watcher is None and not remote and asks_for_tour(text):
            self.engine.drop_prepared()
            self.open_tour()
            return
        if self._watcher is not None:
            if teach.says_finished(text) or text.lower().strip(" .,!?") in _VOICE_STOP_PHRASES:
                self.end_lesson(teach.says_finished(text))
            return
        if not remote and not self.engine.is_running and (goal := teach.asked_to_watch(text)) is not None:
            self.engine.drop_prepared()
            self.start_lesson(goal)
            return
        if not text.startswith("/") and self.settings.setup_done and self.routine.take(text, by_voice=by_voice, remote=remote, display=display, spoken=spoken, also=also, careful=careful):
            self.engine.drop_prepared()
            return
        if (kind := whereabouts.asks(text)) and not self.engine.is_running:
            self.engine.drop_prepared()
            self._tell_whereabouts(kind)
            return
        if wants_undo(text) and not self.engine.is_running and self.offer_undo():
            self.engine.drop_prepared()
            return
        if _OWN_SETTINGS_RE.match(text):
            self.engine.drop_prepared()
            self._open_settings()
            return
        if not self.settings.setup_done:
            self.engine.drop_prepared()
            self.open_setup()
            return
        head, _, rest = text.partition(" ")
        rest = rest.strip()
        match head.lower():
            case "/save" if rest:
                self._save_workflow(rest)
            case "/workflows":
                self._open_settings("Workflows")
            case "/watch":
                self.start_lesson(rest)
            case "/memory":
                self._show_memory()
            case "/remember" if rest:
                self.engine.memory.add_note(rest)
                self.island.show_result(True, "I'll remember that.")
            case "/clear-memory":
                self._clear_memory()
                self.island.show_result(True, "Everything I remembered is gone.")
            case "/hermes" if rest:
                self.engine.run_hermes_prompt(rest)
            case "/bg" if rest:
                self.engine.spawn_background_subagent(rest)
            case "/stop":
                self.engine.stop("Stopped")
            case name if name.startswith("/"):
                self.island.show_result(False, f"I don't know {name}, or it needs something after it.")
            case _:
                if self.engine.paused:  # "carry on", or what to do differently
                    self.engine.drop_prepared()
                    self.engine.give_back(text)
                    return
                if self.engine.is_running:
                    return
                self._recent = [text, *(r for r in self._recent if r != text)][:8]
                if not self._offer_fusion(text):
                    self.engine.submit_task(text, remote=remote, display=display, spoken=spoken or by_voice, also=also, careful=careful)
                    self.last_put = "job"

    def begin_job(self, text: str, *, remote: bool = False, display: int = 0, spoken: bool = False, also: Sequence[str] = (), alone: bool = False, careful: bool = False) -> None:
        """Start a request that was asked for earlier: from the list, a schedule or a remark."""
        if self.engine.is_running:
            return
        self._by_voice, self._remote, self._last_words = False, remote, text
        self.engine.drop_prepared()
        self.close_ask()
        if not self.island.isVisible():
            self.island.show()
        self.engine.submit_task(text, remote=remote, display=display, spoken=spoken, also=also, alone=alone, careful=careful)

    def keep_listening(self, after: float | None = None) -> None:
        """Open the microphone for as long as requests come, and close it after a quiet while.
        `after`: when the user finished the request that came with SkyHover's name."""
        if self.listener.is_running or self.voice.is_recording or self._mic_opening:
            return
        self._spoke_until = after if after is not None else float("-inf")
        self._chat_mic = True
        self._answer_timer.start(CHAT_QUIET_MS)
        self._start_listener()

    def start_lesson(self, goal: str = "") -> None:
        """Take notes while the user does something themself."""
        if self._watcher is not None or self.engine.is_running or self.island.confirming:
            return
        blocked = self.settings.cache_blocked_apps
        self._watcher = teach.Watcher(
            teach.Lesson(goal),
            private=lambda app, title: is_blocked(app, title, blocked),
            own=lambda: self.engine.exclude_hwnds,
            to_shot=self.engine.to_shot,
            on_step=self._sig_lesson.emit,
            app_name=teach.program_name,
        )
        self.close_ask()
        self.island.show()
        self.island.set_watching(True, goal)
        self._watcher.start()
        self.speaker.tone("listen")
        if self.settings.eyes_free:
            self.speaker.speak(say("watching", self.engine.speaker_language))

    def end_lesson(self, keep: bool) -> None:
        watcher, self._watcher = self._watcher, None
        if watcher is None:
            return
        steps, lesson = watcher.stop(), watcher.lesson
        self.island.set_watching(False)
        if not keep or not steps:
            text = watcher.error or ("" if not keep else "I didn't see any steps, so nothing was saved.")
            if text:
                self.island.show_result(False, text)
            return
        name = lesson.goal or f"Task shown {QDate.currentDate().toString('d MMM')} {QTime.currentTime().toString('HH:mm')}"
        self.workflows.save_workflow(name, steps, description=lesson.goal, taught=True)
        self.refresh_workflows()
        private = f" I noted nothing in private windows ({lesson.skipped} times)." if lesson.skipped else ""
        text = f"Learned \u201c{name}\u201d in {len(steps)} step{'s' if len(steps) != 1 else ''}. Say its name to have it done.{private}"
        self.island.show_result(True, text)
        if self.settings.eyes_free:
            self.speaker.speak(text)

    def _show_steps(self) -> None:
        name = self._selected_workflow()
        wf = self.workflows.get_workflow(name) if name else None
        self.window.wf_steps.setPlainText("\n".join(wf.commands) if wf else "")
        self.window.wf_steps.setVisible(wf is not None)
        self.window.wf_note.setText("")
        self.window.save_steps_btn.setEnabled(False)

    def _save_steps(self) -> None:
        wf = self.workflows.get_workflow(self._selected_workflow() or "")
        lines = [line.strip() for line in self.window.wf_steps.toPlainText().splitlines() if line.strip()]
        if wf is None or not lines:
            return
        if bad := next((line for line in lines if not valid_step(line)), None):
            self.window.wf_note.setText(f"I don't understand this step: {bad[:80]}")
            return
        self.workflows.save_workflow(wf.name, lines, description=wf.description, mode=wf.mode, app=wf.app, hotkey=wf.hotkey, taught=wf.taught)
        self.window.wf_note.setText("Saved.")
        self.window.save_steps_btn.setEnabled(False)

    def _tell_whereabouts(self, kind: str) -> None:
        """Answer from what Windows knows about the window in front: at once, without a model or a click."""
        lang = natural_voice.language(self._last_words, self.engine.speaker_language)

        def _work() -> None:
            try:
                seen = extract_foreground_uia(mapping=None, exclude_hwnds=self.engine.exclude_hwnds)
                focus = screenreader.focused_control() if kind == "where" else ("", "", "")
                text = self._places.answer(kind, seen.process_name, seen.window_title, seen.elements, focus, lang)
            except Exception as exc:
                text = f"I couldn't read this window. {exc}"
            self._sig_whereabouts.emit(text)

        threading.Thread(target=_work, name="skyhover-where", daemon=True).start()

    def _on_whereabouts(self, text: str) -> None:
        self.island.show_result(True, text)
        self.phone.note(text)
        if self._remote and not self.settings.eyes_free:
            self.phone.say(text)
        else:
            self.speaker.speak(text)

    def offer_undo(self) -> bool:
        """Ask before going back. False if there is nothing of ours to undo: then "undo" is for the program in front."""
        found = self.engine.net.last()
        if found is None:
            return False

        def _answer(yes: bool) -> None:
            if not yes:
                self.island.clear_result()
                return
            ok, text = self.engine.net.undo()
            self.island.show_result(ok, text)
            self.phone.note(text, bad=not ok)
            if self.settings.eyes_free or self._by_voice:
                self.speaker.speak(text)

        what = self.engine.net.describe(found[1])
        self._ask("Undo the last job?", f"I'll {what}.", f"You asked: {found[1].what[:90]}", "Undo", "Keep it", _answer)
        return True

    def _offer_fusion(self, text: str) -> bool:
        """Before a demanding Fusion job, suggest the connection it needs. True if a question is now open."""
        if (
            self._fusion_offered
            or self.settings.mode != "drive"
            or not is_hard(text, self.engine.last_app)
            or not (fusion.mentioned(text) or self.engine.last_app.lower().startswith("fusion"))
            or not fusion.available()
            or fusion.connected()
        ):
            return False
        self._fusion_offered = True  # once per session
        self.engine.drop_prepared()

        def _answer(yes: bool) -> None:
            if not yes:
                self.engine.submit_task(text, remote=self._remote)
                return
            try:
                fusion.install()
            except OSError as exc:
                self.island.show_result(False, str(exc))
                return
            self._fusion_offered = False
            self._refresh_fusion()
            self.island.show_result(True, "Fusion is set up. Save your design, restart Fusion, then ask me again.")

        if fusion.installed():
            self._ask(
                "Fusion isn't connected yet",
                "Restart Fusion to finish connecting it, then ask again. Or I can carry on with clicks only.",
                "Exact parts need the connection",
                "Carry on",
                "I'll restart it",
                lambda yes: self.engine.submit_task(text, remote=self._remote) if yes else self.island.clear_result(),
            )
        else:
            self._ask(
                "Connect Fusion first?",
                "Then I can build this with exact, checked scripts. With clicks alone, a job like this often gets stuck.",
                "Adds a small add-in to Fusion",
                "Connect",
                "Not now",
                _answer,
            )
        return True

    def _ask(self, title: str, text: str, reason: str, yes: str, no: str, then, *, private: bool = False, aloud: str = "", seconds: int = 30, silence: bool = False) -> None:
        """A question from SkyHover itself, on the same card as permissions. `private`: not shown on phones."""
        if private:
            self._remote = False
        self._choice, self._takes_words = then, False
        if not self.island.isVisible():
            self.island.show()
        self.island.ask_permission(text, reason, title=title, yes=yes, no=no, seconds=seconds, silence=silence)
        if not private:
            self.phone.question(title, text, reason, yes, no)
        self._ask_aloud(f"{aloud} {say('yes_no', self.engine.speaker_language)}" if aloud else f"{title} {text} {say('yes_no', 'en')}")

    # A run -------------------------------------------------------------------------

    def _on_activity(self, kind: str, data: dict) -> None:
        i = self.island
        if self.settings.eyes_free:
            self._guide_activity(kind, data)
        if kind == "task":
            self._lead = short_model(self.settings.provider)
            i.start_work(data["title"], usual=self._usual_pace())
            i.formation.lead_name = self._lead
        elif kind == "step":
            i.set_step(data["text"])
        elif kind == "thinking" and not i.paused:
            i.set_step(data["text"], record=False, warn=data.get("stalled", False))
        elif kind == "model":
            i.formation.lead_name = self._lead = data["name"]
            i.set_step(f"{data['name']} is taking over")
        elif kind == "plan":
            i.pace.plan(data["done"], data["total"])
            i.set_plan(data["progress"])
        elif kind == "say":
            i.set_step(data["text"], record=False)
        elif kind == "helper":
            if data["standalone"]:
                self._solo_helpers[data["id"]] = data["task"]
                if not i.running:
                    i.show_result(True, f"{short_model(data['model'])} is looking that up.")
            else:
                i.send_helper(data["id"], short_model(data["model"]), data["task"])
        elif kind == "helper_done":
            if self._solo_helpers.pop(data["id"], None) is None:
                i.finish_helper(data["id"], data["ok"], data["text"])
            elif not i.running:
                i.show_result(data["ok"], data["text"])
            else:
                self._append_log("say", data["text"])
        elif kind == "paused":
            i.set_paused(True, "You have control" if data["who"] == "you" else f"{data['who']} has control")
            if self.settings.eyes_free or self._by_voice:
                self.speaker.speak(say("you_have_it", self.engine.speaker_language))
        elif kind == "resumed":
            i.set_paused(False)
            if self.settings.eyes_free:
                self.speaker.speak(say("carrying_on", self.engine.speaker_language))
        elif kind == "late":  # said just as the job ended: it comes next
            for text in reversed(data["texts"]):
                self.routine.add(text, first=True, remote=self._remote, spoken=self._by_voice, careful=True)
        elif kind == "end":
            self.last_put = None if self.last_put == "job" else self.last_put
            i.decide(False)  # a stop also answers an open question
            self._learn_pace()
            asks = data.get("asks", False)
            i.end_work(data["ok"], end_message(data["text"]), question=asks, checked=data.get("checked") == "ok", undo=bool(data.get("undo")))
            if asks and not (self._remote and not self.settings.eyes_free):
                self._expect_answer()
            self.routine.over(data, stopped=self.engine._killswitch.stopped)
        self.phone.activity(kind, data)

    def _usual_pace(self) -> float:
        known = self.settings.step_pace if isinstance(self.settings.step_pace, dict) else {}
        value = known.get(self._lead, 0.0)
        return float(value) if isinstance(value, (int, float)) else 0.0

    def _learn_pace(self) -> None:
        """Remember how long steps take with this model, so the next estimate starts closer."""
        learned = self.island.pace.learned()
        if learned and learned != self._usual_pace():
            self._save(step_pace={**self.settings.step_pace, self._lead: learned})

    def _on_state(self, state: str, detail: str) -> None:
        if self.tray:
            self.tray.setToolTip(f"SkyHover: {detail}"[:120])

    def _on_finished(self, _ok: bool, _cmds: list) -> None:
        self.window.save_wf_btn.setEnabled(bool(self.engine.last_run_commands))

    def _on_overlay(self, shape) -> None:
        # Marks show what would happen. While really working they would end up in the model's screenshots.
        if self.settings.mode != "drive" or shape.kind == "clear":
            self.overlay.show_shape(shape)

    def _on_toast(self, text: str, color: str) -> None:
        if not self.island.isVisible():
            self.overlay.show_toast(text, color)

    def _on_context(self, used: int, limit: int) -> None:
        about = self.window.context_row.about  # type: ignore[attr-defined]
        about.setText(
            f"{used} of {limit} replies used. It starts fresh by itself after that."
            if limit
            else "This model starts fresh with every reply."
        )
        about.setVisible(True)

    def _on_approval(self, cmd_text: str, reason: str, payload: object) -> None:
        if (own := self._choice) is not None:  # the job's question goes first, and an answer to it must not count for ours
            self._choice = None
            own(False)
        self._pending_approval = payload  # type: ignore[assignment]
        if not self.island.isVisible():
            self.island.show()
        self._remember_window()
        title, yes, no = ("Are you sure?", "Yes, I'm sure", "Don't") if self.engine.are_you_sure else ("Allow this step?", "Allow once", "Don't allow")
        self.island.ask_permission(cmd_text, reason, title=title, yes=yes, no=no)
        self.island.make_room(self.rings.places)
        self.phone.question(title, cmd_text, reason, yes, no, aloud=self.engine.spoken_request)
        self._ask_aloud(self.engine.spoken_request)

    def _own_rings(self, hwnds: list[int]) -> None:
        """The rings are ours, like the island: never something to click or read."""
        kept = [int(w.winId()) for w in (self.island, self.overlay, self.window, self.pointer, self.setup, self.tour) if w is not None]
        self.engine.exclude_hwnds = kept + hwnds

    def _on_marks(self, rings: list, hwnd: int) -> None:
        self.rings.show_marks(rings, hwnd)
        if not rings:
            self.island.go_home()

    def _on_choice(self, question: str, labels: list, payload: object) -> None:
        """Something could mean several things, or the model wants a yes for exactly this, or it asks what was meant."""
        if (own := self._choice) is not None:  # as with permissions: ours must not get the answer to this
            self._choice = None
            own(False)
        self._chosen, self._ringed = None, bool(self.rings.marks)
        if len(labels) == 1:
            self._pending_approval = None

            def _one(yes: bool) -> None:
                words, self._chosen = self._chosen, None
                self._answer_choice(payload, marks.Answer(pick=0) if yes else words or (None if self.island.timed_out else marks.Answer()))

            why = "Ringed on the screen" if self._ringed else "You can also say what you meant"
            self._ask(question, labels[0], why, "Yes, do it", "Not this", aloud=question, seconds=60, then=_one)
            self._takes_words = True
            self.island.make_room(self.rings.places)
            return
        self._labels = labels
        self._pending_choice = payload
        if not self.island.isVisible():
            self.island.show()
        self._remember_window()
        self.island.ask_choice(question, labels, ringed=self._ringed)
        self.island.make_room(self.rings.places)
        lang = self.engine.speaker_language
        names = " ".join(f"{n}: {label}." for n, label in enumerate(labels, 1) if label)
        self.phone.question(
            question, "", "Ringed on the screen" if self._ringed else "Tap one, or say or type what you meant" if labels else "Say or type your answer",
            "", "None of these" if labels else "Never mind", options=labels, aloud="" if self._ringed else f"{question} {names}",
        )  # fmt: skip
        how = say("say_number" if self._ringed else "own_words" if labels else "say_it", lang)
        self._ask_aloud(" ".join(part for part in (question, names if self.settings.eyes_free else "", how) if part))

    def _on_worded(self, text: str) -> None:
        """Typed on the card instead of choosing."""
        self._chosen = marks.Answer(words=text)
        self.island.choose(-1)

    def _on_chosen(self, n: int) -> None:
        self.phone.question()
        self._answered()
        if not self._spoken_answer:
            self.speaker.stop()
        self._question = ""
        payload, self._pending_choice = self._pending_choice, None
        answer, self._chosen = self._chosen, None
        if self.island.isActiveWindow():
            self._give_back_keyboard()
        if payload is not None:
            self._answer_choice(payload, None if n == NOBODY else answer or marks.Answer(pick=n))

    @staticmethod
    def _answer_choice(payload: object, answer: marks.Answer | None) -> None:
        loop, fut = payload  # type: ignore[misc]
        if not loop.is_closed():
            loop.call_soon_threadsafe(lambda: None if fut.done() else fut.set_result(answer))

    def _on_decided(self, allowed: bool) -> None:
        self.phone.question()
        self._answered()
        if not self._spoken_answer:
            self.speaker.stop()  # answered by hand, perhaps before the question was read to the end
            if self.island.timed_out and (self.settings.eyes_free or self._by_voice):
                self.speaker.speak(say("no_answer", self.engine.speaker_language))
        self._question = ""
        choice, self._choice = self._choice, None
        pending, self._pending_approval = self._pending_approval, None
        if self.island.isActiveWindow():
            self._give_back_keyboard()
        if choice is not None:
            choice(allowed)
        if pending is not None:
            loop, fut = pending
            if not loop.is_closed():
                loop.call_soon_threadsafe(lambda: None if fut.done() else fut.set_result(allowed))

    def _append_log(self, level: str, message: str) -> None:
        color = {"user": "#0a62cc", "act": "#1d7a48", "warn": "#a85a00", "error": "#c4271d"}.get(level, "#33414f")
        text = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        self.window.log_view.append(f'<span style="color:{color}">{text}</span>')

    # Workflows -----------------------------------------------------------------------

    def refresh_workflows(self) -> None:
        w = self.window
        w.wf_list.clear()
        found = self.workflows.list_workflows()
        for n, wf in enumerate(found, 1):
            keys = f"    Ctrl + Alt + {n}" if n <= 5 else ""
            item = QListWidgetItem(f"{wf.name}    {len(wf.commands)} steps{keys}")
            item.setData(Qt.ItemDataRole.UserRole, wf.name)
            w.wf_list.addItem(item)
        w.wf_empty.setVisible(not found)
        for b in (w.run_wf_btn, w.del_wf_btn):
            b.setEnabled(bool(found))
        if found:
            w.wf_list.setCurrentRow(0)
        w.save_wf_btn.setEnabled(bool(self.engine.last_run_commands))
        self._rebuild_tray_menu()
        self._register_workflow_hotkeys()

    def _show_connectors(self) -> None:
        w, known = self.window, self.engine.connectors
        while item := w.connectors_box.takeAt(0):
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for name, c in sorted(known.all.items()):
            w.connectors_box.addWidget(self._connector_row(name, c, known.state(name)))
        w.connectors_group.setVisible(bool(known.all))

    def _connector_row(self, name: str, c: connectors.Connector, state: str) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 9, 0, 9)
        line.setSpacing(9)
        about = QLabel(f"{name}\n{state}")
        about.setToolTip(c.about)
        about.setWordWrap(True)
        line.addWidget(about, 1)
        ask = Combo(f"When {name} asks first", 190)
        for label, how in (("Ask before changes", "changes"), ("Always ask", "always"), ("Never ask", "never")):
            ask.addItem(label, how)
        ask.pick(c.ask)
        ask.currentIndexChanged.connect(lambda: self._change_connector(name, ask=str(ask.currentData())))
        line.addWidget(ask)
        on = Switch(name=f"Use {name}")
        on.setChecked(c.on)
        on.toggled.connect(lambda yes: self._change_connector(name, on=yes))
        line.addWidget(on)
        remove = button("Remove")
        remove.setAccessibleName(f"Remove {name}")
        remove.clicked.connect(lambda: self._change_connector(name))
        line.addWidget(remove)
        return row

    def _change_connector(self, name: str, **changes) -> None:
        known = self.engine.connectors
        if name not in known.all:
            return
        for key, value in changes.items():
            setattr(known.all[name], key, value)
        if not changes:
            del known.all[name]
        known.save()
        self.engine.refresh_connectors()
        QTimer.singleShot(0, self._show_connectors)

    def _add_connector(self) -> None:
        w = self.window
        new = connectors.typed_in(w.connector_name.text(), w.connector_text.text())
        if new is None:
            w.connector_note.setText("Give it a name, and paste its web address, its command or its settings.")
        elif not self.engine.connectors.add(new):
            w.connector_note.setText(f"There is already one called {new.name}.")
        else:
            w.connector_note.setText(f"Added {new.name}.")
            w.connector_name.clear()
            w.connector_text.clear()
            self.engine.refresh_connectors()
        self._show_connectors()

    def _import_connectors(self) -> None:
        """What other apps have, switched off at first: the user decides what SkyHover may run."""
        found, added = connectors.elsewhere(), []
        for entries in found.values():
            for c in entries:
                c.on = False
                if self.engine.connectors.add(c):
                    added.append(c.name)
        self.window.connector_note.setText(
            f"Found {', '.join(added)}. Switch on what you want to use." if added
            else "Everything found there is in the list already." if found else "No connectors were found in other apps."
        )  # fmt: skip
        self._show_connectors()

    def _teach_from_settings(self) -> None:
        goal, ok = QInputDialog.getText(self.window, "Show SkyHover a task", "What are you going to do? For example: send the monthly report")
        if ok:
            self.window.showMinimized()
            self.start_lesson(goal.strip())

    def save_last_workflow(self) -> None:
        name, ok = QInputDialog.getText(self.window, "Save workflow", "Name this workflow:")
        if ok and name.strip():
            self._save_workflow(name.strip())

    def _save_workflow(self, name: str) -> None:
        if not self.engine.last_run_commands:
            self.island.show_result(False, "There is no finished task to save yet.")
            return
        self.workflows.save_workflow(
            name, self.engine.last_run_commands, mode=self.settings.mode, app=self.settings.background_app
        )
        self.refresh_workflows()
        self.island.show_result(True, f"Saved. Ask for \u201c{name}\u201d to run it again.")

    def _run_workflow(self, name: str) -> None:
        self.submit(f"run workflow {name}")

    def _selected_workflow(self) -> str | None:
        item = self.window.wf_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _run_selected_workflow(self) -> None:
        if name := self._selected_workflow():
            self.window.showMinimized()
            self._run_workflow(name)

    def _delete_selected_workflow(self) -> None:
        if (name := self._selected_workflow()) and self.workflows.delete_workflow(name):
            self.refresh_workflows()

    # Voice ----------------------------------------------------------------------------

    def _listening_text(self, text: str) -> None:
        if self.island.listening:
            self.island.set_listening(True, text)

    def _on_stt_progress(self, text: str) -> None:
        self._speech_note = text
        self.window.voice_status.setText(text)

    def toggle_voice(self) -> None:
        if self._mic_opening:
            return
        if self.speaker.busy:  # the user wants to talk, not listen
            self.speaker.stop()
            if self.listener.is_running:
                return
        if not self.speech_ready and not self.listener.is_running and not self.voice.is_recording:
            percent = re.search(r"\d+%", self._speech_note)
            done = f" ({percent[0]} downloaded)" if percent else ""
            self.close_ask()
            wait = f"Speech recognition is still getting ready{done}. You can type in the meantime."
            self.island.show_result(False, wait)
            if self.settings.eyes_free:
                self.speaker.speak(wait, "en")
            return
        if self.settings.hands_free_voice:
            if self.listener.is_running:
                self._mic_off()
                return
            self._answer_mic = False
            self._start_listener()
        elif self.voice.is_recording:
            self._finish_recording()
        else:
            self._open_mic(
                lambda: self.voice.start(device_name=self.settings.mic_device, on_level=self._sig_voice_level.emit)
            )

    def _start_listener(self) -> None:
        """Open the hands-free microphone."""
        self._careful_mic = self._chat_mic
        after, self._spoke_until = self._spoke_until, float("-inf")
        live = (
            {
                "on_partial": self._sig_vad_partial.emit,
                "on_pause": self._sig_vad_pause.emit,
                "on_resume": self._sig_vad_resume.emit,
            }
            if self.settings.work_ahead
            else {}
        )
        self._open_mic(
            lambda: self.listener.start(
                device_name=self.settings.mic_device,
                silence_ms=self.settings.vad_silence_ms,
                on_level=self._sig_vad_level.emit,
                on_transcribing=self._sig_vad_transcribing.emit,
                on_transcript=self._sig_vad_transcript.emit,
                on_goes_on=self._sig_vad_goes_on.emit,
                on_cut_in=self.speaker.stop,
                on_over=self._sig_vad_over.emit,
                on_error=self._sig_voice_error.emit,
                on_begin=self._sig_vad_begin.emit,
                after=after,
                **live,
            )
        )

    def _open_mic(self, start) -> None:
        self._mic_opening = True
        self.close_ask()
        self.island.set_listening(True, "Opening the microphone")

        def _worker() -> None:
            try:
                self._sig_voice_started.emit(start())
            except Exception as exc:
                self._sig_voice_error.emit(str(exc))

        threading.Thread(target=_worker, name="skyhover-mic-open", daemon=True).start()

    def _mic_off(self) -> None:
        if self.listener.is_running:
            self.listener.stop()
        if self.voice.is_recording:
            self.voice.stop_and_get_pcm()
        self._mic_opening = self._answer_mic = self._chat_mic = False
        self._answer_timer.stop()
        self.engine.drop_prepared()
        self.island.set_listening(False)

    def _finish_recording(self) -> None:
        pcm, rate, frames, peak, name = self.voice.stop_and_get_pcm()
        if problem := diagnose_recording(name or self._mic_label, frames, peak):
            self._on_voice_error(problem)
            return
        self._listening_text("One moment")

        def _worker() -> None:
            try:
                self._sig_voice_text.emit(self.voice.transcribe(pcm, sample_rate=rate))
            except Exception as exc:
                self._sig_voice_error.emit(str(exc))

        threading.Thread(target=_worker, name="skyhover-stt", daemon=True).start()

    def _on_voice_started(self, label: str) -> None:
        if self.settings.eyes_free or self._answer_mic or self._chat_mic:
            self.speaker.tone("listen")
        self._mic_opening = False
        self._mic_label = label
        self._listening_text("Listening")

    def _on_level(self, level: float, speaking: bool = False) -> None:
        self.island.wave.push(level)
        if speaking and self.island.listen_label.full_text() == "Listening":
            self._listening_text("Go on, pause when you're done")

    def _on_words(self, text: str) -> None:
        """Words so far, while the user speaks."""
        if self.island.confirming:
            return
        if self.engine.is_running:
            if text.lower().strip(" .,!?") in _VOICE_STOP_PHRASES:
                self.engine.stop("Stopped by voice")  # no need to wait for the pause
            return
        self._listening_text(text)
        self.engine.hear(text)

    def _on_pause(self, text: str) -> None:
        """Probably the whole request: start on it, without any effect until it is final."""
        self._on_words(text)
        if self.island.confirming or wants_repeat(text) or guidance_switch(text) is not None:
            return
        if not self.engine.is_running and text.lower().strip(" .,!?") not in _VOICE_STOP_PHRASES:
            self.engine.prepare(text, careful=self._careful_mic)

    def _on_goes_on(self, text: str) -> None:
        """Words that came right after a request: often the rest of it."""
        if self.routine.join(text.strip(), careful=self._careful_mic):
            self._listening_text("Listening")
        else:
            self._on_vad_transcript(text)

    def _on_over(self, text: str) -> None:
        """Said while SkyHover was still speaking."""
        if self._answers_yes(text):
            return
        self._on_vad_transcript(text)

    def _answers_yes(self, text: str, tell: Callable[[str], None] | None = None) -> bool:
        """A yes that may have been SkyHover's own voice does not count, so it is asked for again."""
        if self.island.confirming and not self.island.choosing and yes_or_no(text, self.engine.speaker_language):
            (tell or self.speaker.speak)(say("yes_no", self.engine.speaker_language))
            return True
        return False

    def _on_vad_transcript(self, text: str) -> None:
        self._listening_text("Listening")
        clean = text.strip()
        if not clean:
            self.engine.drop_prepared()
            return
        if self._take_answer(clean):
            return
        if closes_mic(clean):
            self._mic_off()
            return
        if self.engine.is_running:
            if clean.lower().strip(" .,!?") in _VOICE_STOP_PHRASES:
                self.engine.stop("Stopped by voice")
            elif len(clean.split()) >= 2 or correct.holds(clean):  # one word is more likely a cough than a job
                self.submit(clean, by_voice=True, careful=self._careful_mic)
            return
        self.submit(clean, by_voice=True, careful=self._careful_mic)

    def _on_voice_text(self, text: str) -> None:
        self.island.set_listening(False)
        if text.strip() and self._take_answer(text):
            return
        if text.strip():
            self.submit(text, by_voice=True)
        else:
            self.island.show_result(False, "I didn't hear anything.")

    def _on_voice_error(self, message: str) -> None:
        self._mic_off()
        self.engine._log("error", f"Voice: {message}")
        if not self.island.running:
            self.island.show_result(False, message)
        if self.settings.eyes_free:
            self.speaker.speak(message, "en")

    def _test_mic(self) -> None:
        self.window.test_mic_btn.setEnabled(False)
        self.window.test_row.about.setText("Say something…")  # type: ignore[attr-defined]
        name = self.settings.mic_device
        threading.Thread(
            target=lambda: self._sig_mic_test.emit(*test_microphone(device_name=name, duration_s=1.5)),
            name="skyhover-mic-test",
            daemon=True,
        ).start()

    def _on_mic_tested(self, ok: bool, message: str) -> None:
        self.window.test_mic_btn.setEnabled(True)
        self.window.test_row.about.setText("It works." if ok else message)  # type: ignore[attr-defined]
        self._append_log("info" if ok else "error", f"Microphone test: {message}")

    def _on_stt_status(self, ok: bool, message: str) -> None:
        self.speech_ready = True  # or it failed, and trying shows why
        if self.settings.setup_done:
            self.fetch_voice()
        self.window.voice_status.setText("Speech is recognised on this PC. Ready." if ok else f"Voice isn't ready: {message}")
        self.engine._log("info" if ok else "error", f"Voice: {message}")  # also in the log file

    # Tray, shortcuts and quitting --------------------------------------------------------

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_tray_icon(), self)
        self.tray.setToolTip("SkyHover")
        self._tray_menu = QMenu()
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(
            lambda why: self._toggle_visible() if why == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        self.tray.show()

    def _rebuild_tray_menu(self) -> None:
        if self.tray is None:
            return
        menu = self._tray_menu
        menu.clear()

        def _add(text: str, run) -> None:
            action = QAction(text, menu)
            action.triggered.connect(lambda _c=False: run())
            menu.addAction(action)

        _add("Ask SkyHover", self.open_ask)
        _add("Stop", lambda: self.engine.stop("Stopped"))
        _add("Show or hide the island", self._toggle_visible)
        _add("Move the island back to the top", self._reset_place)
        found = self.workflows.list_workflows()[:5]
        if found:
            menu.addSeparator()
            for wf in found:
                _add(wf.name, lambda n=wf.name: self._run_workflow(n))
        menu.addSeparator()
        _add("Settings", self._open_settings)
        _add("Tour of SkyHover", self.open_tour)
        _add("Restart SkyHover", self.restart)
        _add("Quit SkyHover", self.quit)

    def _toggle_visible(self) -> None:
        self.island.setVisible(not self.island.isVisible())

    def _reset_place(self) -> None:
        self._save(island_pos=[])
        self.island.place()
        self.island.show()

    def _register_hotkeys(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        def _dispatch(hotkey: int) -> bool:
            if hotkey == HOTKEY_VOICE:
                self.toggle_voice()
            elif hotkey == HOTKEY_ASK:
                self.close_ask() if self.island.asking else self.open_ask()
            elif name := self._wf_hotkeys.get(hotkey):
                self._run_workflow(name)
            else:
                return False
            return True

        self._hotkey_filter = _HotkeyFilter(_dispatch)
        QApplication.instance().installNativeEventFilter(self._hotkey_filter)
        for hotkey, label, choices in (
            (HOTKEY_VOICE, self.window.voice_keys, VOICE_KEYS),
            (HOTKEY_ASK, self.window.ask_keys, ASK_KEYS),
        ):
            # Another app may own the first choice, so take the first one that is free.
            for name, mods in choices:
                if user32.RegisterHotKey(None, hotkey, mods, VK_SPACE):
                    self._hotkeys.append(hotkey)
                    label.setText(name)
                    break
            else:
                label.setText("Used by another app")
                self._append_log("warn", f"{choices[0][0]} is already used by another app.")

    def _register_workflow_hotkeys(self) -> None:
        if self._hotkey_filter is None:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        for hotkey in self._wf_hotkeys:
            user32.UnregisterHotKey(None, hotkey)
        self._wf_hotkeys.clear()
        for n, wf in enumerate(self.workflows.list_workflows()[:5], 1):
            if user32.RegisterHotKey(None, WF_HOTKEY_BASE + n, MOD_CONTROL | MOD_ALT, ord(str(n))):
                self._wf_hotkeys[WF_HOTKEY_BASE + n] = wf.name

    def _release_hotkeys(self) -> None:
        if self._hotkey_filter is None:
            return
        user32 = ctypes.WinDLL("user32")
        for hotkey in (*self._hotkeys, *self._wf_hotkeys):
            user32.UnregisterHotKey(None, hotkey)
        QApplication.instance().removeNativeEventFilter(self._hotkey_filter)
        self._hotkey_filter = None

    @property
    def stop_words(self) -> frozenset[str]:
        return frozenset(_VOICE_STOP_PHRASES)

    def restart(self) -> None:
        """Close and come back, for example to use a new version."""
        try:
            startup.start_again()
        except OSError as exc:
            self.island.show_result(False, f"I couldn't start again. {exc}")
            return
        self.quit()

    def quit(self) -> None:
        self.close()
        self.engine.shutdown()
        self.overlay.close()
        self.rings.clear()
        QTimer.singleShot(0, QApplication.quit)
