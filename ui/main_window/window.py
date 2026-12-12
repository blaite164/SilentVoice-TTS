"""ui/main_window/window.py — Клас MainWindow, сигнали, ініціалізація, трей, хук та цикл запуску/виходу."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QCursor, QFontMetrics, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QBoxLayout,
    QCheckBox,
    QComboBox as QtComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.i18n import (
    get_locales_dir,
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
)
from core.tts_manager import (
    FFMPEG_ENGINE_ID,
    get_engine_dsp_settings,
    get_supported_online_providers_for_lang,
)
from core.win_api import KeyboardHookManager

from ui.dialogs import (
    HelpButton,
    _activate_layout_tree,
    _polish_widget_tree,
    apply_emoji_button_icon,
    close_registered_non_modal_dialogs,
    get_check_svg_qss_url,
    make_emoji_icon,
)
from ui.overlay_window import FallbackInputWindow, ScreenOverlayWindow, find_screen_for_rect

from ._compat import (
    FFmpegInstallDialog,
    QMenu,
    audio_router,
    config,
    is_ffmpeg_installed,
    obs_server,
    run_in_background,
    tts_manager,
)
from .styles import (
    MAIN_STYLESHEET,
    _find_app_icon_path,
    calculate_default_window_width,
    create_app_icon,
)
from .widgets import QComboBox, VoiceComboBox
from .tts_local_tab import TtsLocalTabMixin
from .tts_online_tab import TtsOnlineTabMixin
from .tts_settings_tab import TtsSettingsTabMixin
from .ai_tab import AiTabMixin
from .reader_ocr_tab import ReaderOcrTabMixin
from .twitch_tab import TwitchTabMixin
from .phrases_page import PhrasesPageMixin
from .hotkeys_overlay_page import HotkeysOverlayPageMixin
from .obs_page import ObsPageMixin
from .audio_system_page import AudioSystemPageMixin


class MainWindow(
    TtsLocalTabMixin,
    TtsOnlineTabMixin,
    TtsSettingsTabMixin,
    AiTabMixin,
    ReaderOcrTabMixin,
    TwitchTabMixin,
    PhrasesPageMixin,
    HotkeysOverlayPageMixin,
    ObsPageMixin,
    AudioSystemPageMixin,
    QMainWindow,
):
    """Головне вікно програми SilentVoice з компактною правою панеллю навігації."""

    fish_voices_fetched = Signal(str, object, str, object)
    google_voices_fetched = Signal(str, object, str, object)
    provider_catalog_fetched = Signal(str, object, str, object, bool)
    ai_models_fetched = Signal(str, object, str, object, bool)
    ollama_pull_progress = Signal(str, str, str, object, object)
    ollama_pull_finished = Signal(str, str, str)
    ollama_server_ready = Signal(bool)
    local_llm_restore_finished = Signal()
    socks5_status_changed = Signal(bool, str)
    tg_bot_voice_detected = Signal(str)
    ollama_installer_progress = Signal(int)
    ollama_installer_finished = Signal(str, str)
    vban_health_changed = Signal(str, str, str)
    vban_test_finished = Signal(str)
    vban_ping_finished = Signal(str, str)
    twitch_status_changed = Signal(str, str)
    twitch_resolved = Signal(str, str)
    twitch_chat_event_received = Signal(object)
    twitch_moderation_received = Signal(str, str, str)
    twitch_test_finished = Signal(bool, str)
    selection_reader_captured = Signal(str, str)
    ocr_install_progress = Signal(int, str)
    ocr_install_finished = Signal(bool, str, str)
    ocr_recognition_finished = Signal(int, str, int, str)
    startup_update_found = Signal(object)
    vbcable_progress = Signal(int)
    vbcable_finished = Signal(bool, str)
    audio_devices_probed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        if not config.get("_ollama_qwen35_2b_default_migrated", False):
            ai_items = list(config.get("ai_items", []))
            for item in ai_items:
                if (
                    isinstance(item, dict)
                    and str(item.get("provider", "")) == "ollama"
                    and str(item.get("model", "")).strip() == "qwen3.5:4b"
                ):
                    item["model"] = "qwen3.5:2b"
            config.update({
                "ai_items": ai_items,
                "_ollama_qwen35_2b_default_migrated": True,
            })
        if not config.get("_ollama_gemma3_4b_default_migrated", False):
            ai_items = list(config.get("ai_items", []))
            for item in ai_items:
                if (
                    isinstance(item, dict)
                    and str(item.get("provider", "")) == "ollama"
                    and str(item.get("model", "")).strip() == "qwen3.5:2b"
                ):
                    item["model"] = "gemma3:4b"
            config.update({
                "ai_items": ai_items,
                "_ollama_gemma3_4b_default_migrated": True,
            })
        self._ollama_download_cancel = threading.Event()
        self._ollama_download_active = False
        self.ollama_installer_progress.connect(self._on_ollama_installer_progress)
        self.ollama_installer_finished.connect(self._on_ollama_installer_finished)
        self.vbcable_progress.connect(lambda pct: self.live_status_label.setText(f"VB-Cable: {pct}%"))
        self.vbcable_finished.connect(self._on_vbcable_done)
        self.setWindowTitle(tr("ui_084", "SilentVoice — Озвучення тексту для спілкування на ПК"))
        self.setWindowIcon(create_app_icon())
        saved_x = config.get("main_window_x")
        saved_y = config.get("main_window_y")

        screen_obj = QGuiApplication.primaryScreen()
        if saved_x is not None and saved_y is not None:
            try:
                saved_rect = QRect(int(saved_x), int(saved_y), 800, 700)
                screen_obj = find_screen_for_rect(saved_rect) or screen_obj
            except (TypeError, ValueError):
                pass
        if screen_obj is not None:
            avail_geo = screen_obj.availableGeometry()
            screen_w = int(screen_obj.geometry().width() or avail_geo.width())
            target_w = calculate_default_window_width(screen_w)
            init_w = min(target_w, max(540, avail_geo.width() - 24))
            init_h = min(740, max(380, avail_geo.height() - 48))
        else:
            init_w, init_h = calculate_default_window_width(1920), 740
        self.resize(init_w, init_h)
        self.setMinimumSize(540, 380)
        if screen_obj is not None:
            cx = avail_geo.x() + max(0, (avail_geo.width() - init_w) // 2)
            cy = avail_geo.y()
            self.move(cx, cy)
        self.setStyleSheet(MAIN_STYLESHEET)

        self._force_quit = False
        self._selection_capture_lock = threading.Lock()
        self._selection_capture_busy = False
        self._ocr_capture_busy = False
        self._ocr_download_busy = False
        self._ocr_download_cancel: Optional[threading.Event] = None
        self._ocr_coordinator = None
        self._ocr_request_seq = 0
        self._last_ocr_spoken_text = ""
        self._ocr_last_screen_geom = None
        self._engine_cards_ui: Dict[str, Dict[str, QWidget]] = {}
        self._ffmpeg_ui_bars: List[Dict[str, Any]] = []
        self._ffmpeg_prompt_open = False
        self._ffmpeg_startup_checked = False
        self._ffmpeg_last_declined_voice: Optional[Tuple[str, str]] = None
        self._error_popup_open = False
        self._pending_error_popup: Optional[Tuple[str, str]] = None
        self._last_error_toast_ts: float = 0.0
        self._tray_toast_kind: str = ""
        self._flush_deferred_scheduled: bool = False
        self._pending_startup_update: Optional[Any] = None
        self._pending_crash_report_args: Optional[Dict[str, Any]] = None
        self._download_ui_state: Dict[str, Tuple[int, str]] = {}
        self._api_debounce_timers: Dict[str, QTimer] = {}
        self._online_status_labels: Dict[str, QLabel] = {}
        self._online_model_combos: Dict[str, QComboBox] = {}
        self._online_catalog_connected: Dict[str, bool] = {}
        self._azure_settings_btns: Dict[str, QPushButton] = {}
        self._ai_debounce_timers: Dict[str, QTimer] = {}
        self._ai_status_labels: Dict[str, QLabel] = {}
        self._ai_model_combos: Dict[str, QComboBox] = {}
        self._ai_provider_connected: Dict[str, bool] = {}
        self._ollama_connections: Dict[str, bool] = {}
        self._ollama_model_pull_active: Dict[str, str] = {}
        self._ollama_start_in_progress = False
        self._local_llm_restore_in_progress = False
        self._ollama_model_buttons: Dict[str, QPushButton] = {}
        self._ollama_install_buttons: Dict[str, tuple[QPushButton, QPushButton]] = {}
        self._ollama_install_check_timer = QTimer(self)
        self._ollama_install_check_timer.setInterval(2500)
        self._ollama_install_check_timer.timeout.connect(self._refresh_all_ollama_install_buttons)
        self._ai_test_buttons: Dict[str, QPushButton] = {}
        self._ollama_download_widgets: Dict[str, Dict[str, QWidget]] = {}
        self._socks5_checkboxes: List[QCheckBox] = []
        self._socks5_status_labels: List[QLabel] = []
        self._silero_limits: Optional[Dict[str, str]] = None
        self._silero_current_voice: Optional[Dict[str, str]] = None
        self._silero_error: str = ""
        self._silero_connecting: bool = False

        # 1. Екранний текст, запасне вікно вводу та глобальний перехоплювач клавіш
        self.overlay = ScreenOverlayWindow()
        self.fallback_window = FallbackInputWindow()
        self.ocr_window = FallbackInputWindow(ocr_mode=True)
        self.keyboard_hook = KeyboardHookManager(self)

        # 2. Будуємо інтерфейс (робоча зона зліва + компактна панель кнопок справа)
        self._building_initial_ui = True
        use_install_cache = hasattr(tts_manager, "begin_install_status_cache") and hasattr(tts_manager, "end_install_status_cache")
        if use_install_cache:
            tts_manager.begin_install_status_cache()
        try:
            self._build_ui()
        finally:
            if use_install_cache:
                tts_manager.end_install_status_cache()
            self._building_initial_ui = False
        # Синхронізуємо хук один раз після `_build_ui()`, оскільки `ReactionCommandsCard._ensure_seeded()`
        # міг додати нові вбудовані команди (зокрема `rc_whisper`) або оновити їхню мову у `config.data`
        self.keyboard_hook.update_from_config(config.data)
        self._setup_tray()
        self._connect_signals()
        self.fish_voices_fetched.connect(self._on_fish_voices_fetched)
        self.google_voices_fetched.connect(self._on_google_voices_fetched)
        self.provider_catalog_fetched.connect(self._on_provider_catalog_fetched)
        self.ai_models_fetched.connect(self._on_ai_models_fetched)
        self.ollama_pull_progress.connect(self._on_ollama_pull_progress)
        self.ollama_pull_finished.connect(self._on_ollama_pull_finished)
        self.ollama_server_ready.connect(self._on_ollama_server_ready)
        self.local_llm_restore_finished.connect(self._on_local_llm_restore_finished)
        self.socks5_status_changed.connect(self._on_socks5_probe_done)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        # Запускаємо хук клавіатури одразу — щоб гарячі клавіші працювали відразу після старту
        self.keyboard_hook.start()

        self.tg_bot_voice_detected.connect(self._on_tg_bot_voice_detected)
        self.startup_update_found.connect(self._on_startup_update_found)

        self._first_run_lang_prompt_active = False
        self._first_run_help_scheduled = False
        self._post_show_tasks_scheduled = False
        self._post_ui_bg_tasks_scheduled = False
        self._lang_net_retry_timer = QTimer(self)
        self._lang_net_retry_timer.setInterval(15000)
        self._lang_net_retry_timer.timeout.connect(self._check_pending_first_run_lang)
        self._finalize_initial_layout()
        if QApplication.platformName() == "offscreen":
            self._schedule_post_show_tasks()

    def _finalize_initial_layout(self) -> None:
        """Полірує стилі й активує лейаути до показу вікна, щоб прибрати стрибок висоти/кнопок на першому кадрі."""
        _polish_widget_tree(self)
        _activate_layout_tree(self)
        app = QApplication.instance()
        if app is not None:
            app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            app.sendPostedEvents()
        self._update_sidebar_compact_mode(force=True)
        if hasattr(self, "right_sidebar"):
            _polish_widget_tree(self.right_sidebar)
        _activate_layout_tree(self)
        if app is not None:
            app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            app.sendPostedEvents()

    def _schedule_post_show_tasks(self) -> None:
        """Планує добудову прихованих вкладок і фонові задачі ПІСЛЯ показу головного вікна."""
        if getattr(self, "_post_show_tasks_scheduled", False) or getattr(self, "_quit_in_progress", False):
            return
        self._post_show_tasks_scheduled = True
        is_offscreen = QApplication.platformName() == "offscreen"

        if not bool(config.get("first_run_lang_checked", False)):
            self._lang_net_retry_timer.start()

        if is_offscreen:
            self._schedule_post_ui_background_tasks()
            return

        QTimer.singleShot(50, self._apply_window_capture_protection)
        QTimer.singleShot(60, self._apply_native_win_icon)
        if getattr(self, "_deferred_tts_tabs", None) or getattr(self, "_deferred_pages", None):
            QTimer.singleShot(25, self._step_deferred_ui_build)
            # Страхувальний таймер: гарантує запуск фонових сервісів і прогріву,
            # навіть якщо відкладена добудова UI затримається або перерветься.
            QTimer.singleShot(2500, self._schedule_post_ui_background_tasks)
        else:
            self._schedule_post_ui_background_tasks()

    def _schedule_post_ui_background_tasks(self) -> None:
        """Запускає фонові сервери, проксі й автопрогрів після завершення побудови UI."""
        if getattr(self, "_post_ui_bg_tasks_scheduled", False) or getattr(self, "_quit_in_progress", False):
            return
        self._post_ui_bg_tasks_scheduled = True
        is_offscreen = QApplication.platformName() == "offscreen"

        def _hook_tg_speaker() -> None:
            if getattr(self, "_quit_in_progress", False):
                return
            from core.telegram_silero import telegram_silero

            telegram_silero.set_speaker_changed_callback(self.tg_bot_voice_detected.emit)

        if is_offscreen:
            if config.get("obs_enabled", True):
                obs_server.start(int(config.get("obs_port", 8765)))
            _hook_tg_speaker()
            self._connect_twitch_chat_bridge()
            if bool(config.get("use_socks5_proxy", False)):
                self._start_socks5_probe()
        else:
            if bool(config.get("use_socks5_proxy", False)):
                QTimer.singleShot(30, self._start_socks5_probe)
            QTimer.singleShot(60, self._connect_twitch_chat_bridge)
            QTimer.singleShot(90, _hook_tg_speaker)
            if config.get("obs_enabled", True):
                QTimer.singleShot(150, lambda: obs_server.start(int(config.get("obs_port", 8765))))
            self._ollama_install_check_timer.start()

        QTimer.singleShot(250, lambda: tts_manager.schedule_smart_warmup(0.8, "startup"))
        QTimer.singleShot(350, self._check_post_update_notice)
        QTimer.singleShot(550, self._auto_connect_silero_bot)
        QTimer.singleShot(750, self._auto_sync_all_online_providers)
        QTimer.singleShot(950, self._auto_sync_all_ai_providers)
        if bool(config.get("ai_spellcheck_enabled", False)):
            QTimer.singleShot(1150, self._ensure_ollama_server)
            QTimer.singleShot(1450, self._start_saved_local_llm_servers)
        QTimer.singleShot(3000, self._auto_check_for_updates_on_startup)
        if not is_offscreen:
            from core.edge_updater import schedule_edge_tts_auto_update

            QTimer.singleShot(3200, lambda: schedule_edge_tts_auto_update(force=False, only_if_used=True))

    def eventFilter(self, watched, event) -> bool:
        """Знімає фокус із текстових та числових полів при натисканні Esc або при кліку поза полем вводу."""
        try:
            ev_type = event.type()
            if ev_type in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel, QEvent.Type.KeyPress):
                tts_manager.notify_ui_interaction()
            if ev_type == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                fw = QApplication.focusWidget()
                if fw is not None and fw.window() is self:
                    fw.clearFocus()
                    return True
            elif ev_type == QEvent.Type.MouseButtonPress:
                fw = QApplication.focusWidget()
                if fw is not None and fw.window() is self and isinstance(
                    fw, (QLineEdit, QTextEdit, QAbstractSpinBox, QtComboBox)
                ):
                    if isinstance(watched, QWidget) and watched.window() is self:
                        cur: QWidget | None = watched
                        clicked_inside_editable = False
                        while cur is not None and cur is not self:
                            if isinstance(cur, (QLineEdit, QTextEdit, QAbstractSpinBox, QtComboBox)):
                                clicked_inside_editable = True
                                break
                            cur = cur.parentWidget()
                        if not clicked_inside_editable:
                            fw.clearFocus()
        except RuntimeError:
            return False
        return False

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)

        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ЛІВА / ЦЕНТРАЛЬНА ЧАСТИНА: відразу сторінки налаштувань (без зайвих верхніх панелей)
        left_container = QWidget()
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(14, 12, 8, 12)
        left_layout.setSpacing(10)

        defer_hidden = (QApplication.platformName() != "offscreen") and not getattr(self, "_ui_built_once", False)
        self._ui_built_once = True
        self._deferred_pages: Dict[int, Tuple[QWidget, str]] = {}
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_page_tts(defer_hidden=defer_hidden))  # 0: 🎙️ Голос та Озвучка
        deferred_pages = (
            (1, "_build_page_phrases"),   # 1: 💬 Швидкі фрази
            (2, "_build_page_hotkeys"),   # 2: ⌨️ Кнопки та Ввід
            (3, "_build_page_overlay"),   # 3: ✨ Текст на екрані
            (4, "_build_page_obs"),       # 4: 🎬 Субтитри для OBS
            (5, "_build_page_audio"),     # 5: 🔊 Звук та Система
        )
        if defer_hidden:
            for p_idx, builder_name in deferred_pages:
                host = QWidget()
                host_lay = QVBoxLayout(host)
                host_lay.setContentsMargins(0, 0, 0, 0)
                host_lay.setSpacing(0)
                self.pages.addWidget(host)
                self._deferred_pages[p_idx] = (host, builder_name)
        else:
            for _p_idx, builder_name in deferred_pages:
                self.pages.addWidget(getattr(self, builder_name)())

        left_layout.addWidget(self.pages, 1)
        root_layout.addWidget(left_container, 1)

        # ПРАВА ПАНЕЛЬ НАВІГАЦІЇ (компактна 175px, або вузька панель кнопок-іконок при фізичній ширині < 1138px чи «Міні завжди»)
        sidebar = QFrame()
        sidebar.setObjectName("rightSidebar")
        sidebar.setFixedWidth(175)
        sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        sidebar.customContextMenuRequested.connect(self._on_sidebar_context_menu)
        self.right_sidebar = sidebar
        self._sidebar_compact = False
        self._sidebar_short_h = False
        self._sidebar_short_level = 0
        self._sb_full_btn_h = 30
        self._sb_lvl0_base_h = 175
        self._sb_nav_btn_h = 35
        self._sb_donate_h = 36
        self._sb_brand_h = 28
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(8, 12, 8, 12)
        sb_layout.setSpacing(6)
        self._sb_layout = sb_layout

        # Назва програми + кнопка (!) про програму
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 2, 4)
        brand_title = QLabel("🎙️ SilentVoice")
        brand_title.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 800;")
        brand_title.setToolTip("SilentVoice")
        self._sb_brand_title = brand_title
        brand_row.addWidget(brand_title)
        brand_row.addStretch(1)
        brand_help_btn = HelpButton(
            tr("ui_085", "Як працює ця програма?"),
            tr(
                "ui_086",
                "<b>Привіт! Це SilentVoice — твій текстовий голос</b><br>"
                "Не можеш або не хочеш говорити в мікрофон? Просто друкуй, а програма озвучить усе за тебе — у дзвінках, іграх чи на стрімі. Чудово виручає і тих, кому складно або неможливо говорити голосом, і тих, хто просто хоче спілкуватися текстом.<br><br>"
                "<b>Налаштування за хвилинку:</b><br>"
                "1. <b>Обери, чим озвучувати.</b> Зазирни в <b>«🎙️ Голос та Озвучка»</b> та встанови будь-який TTS-рушій: офлайн у <b>«💻 Локальні-голоси»</b> або онлайн у <b>«🌐 Онлайн-голоси»</b> (найпростіше почати з безкоштовного <b>Edge-TTS</b>).<br>"
                "2. <b>Підбери голос.</b> У самому верху в <b>«Ваш активний голос»</b> вибери диктора до смаку й перевір звучання.<br>"
                "3. <b>Користуйся де завгодно.</b> Натисни <b>{hk_toggle}</b> поверх будь-якої програми, набери повідомлення й відправ через <b>{hk_send}</b> — і тебе почують!<br><br>"
                "<i>💡 Порада: щоб звук йшов у Discord чи гру, увімкни <b>VB-Cable</b> у вкладці <b>«🔊 Звук та Система»</b>.</i>",
            ),
        )
        self._sb_brand_help_btn = brand_help_btn
        brand_row.addWidget(brand_help_btn)
        sb_layout.addLayout(brand_row)

        nav_items = [
            ("tts", tr("ui_087", "🎙️ Голос та Озвучка"), 0, tr("ui_088", "Вибір голосу, прослуховування прикладів та завантаження голосових моделей")),
            ("phrases", tr("ui_089", "💬 Швидкі фрази"), 1, tr("ui_090", "Готові фрази («Привіт», «Дякую», «Секунду») для миттєвої озвучки в 1 клік")),
            ("hotkeys", tr("ui_091", "⌨️ Кнопки та Ввід"), 2, tr("ui_092", "Налаштування клавіш, якими ви викликаєте набір тексту та озвучку на ПК")),
            ("overlay", tr("ui_093", "✨ Текст на екран/чат"), 3, tr("ui_094", "Як виглядає текст знизу екрана, коли ви його друкуєте (розмір, колір, місце)")),
            ("obs", tr("ui_095", "🎬 Субтитри OBS"), 4, tr("ui_096", "Окремі красиві субтитри для тих, хто веде трансляції (стріми) в OBS Studio")),
            ("audio", tr("ui_097", "🔊 Звук та Система"), 5, tr("ui_098", "Налаштування мікрофона (щоб вас чули інші), навушників та автозапуску")),
        ]
        self.nav_buttons: List[QPushButton] = []
        self._nav_section_keys: List[str] = []
        for sec_key, label, idx, tip in nav_items:
            btn = QPushButton(label)
            btn._section_key = sec_key  # type: ignore[attr-defined]
            btn._page_index = idx  # type: ignore[attr-defined]
            btn._full_text = label  # type: ignore[attr-defined]
            btn._icon_text = label.split()[0] if label.split() else label  # type: ignore[attr-defined]
            btn.setProperty("class", "navBtn")
            btn.setMinimumHeight(33)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda checked=False, i=idx: self.switch_page(i))
            sb_layout.addWidget(btn)
            self.nav_buttons.append(btn)
            self._nav_section_keys.append(sec_key)

        # Кнопка «Підтримати» відразу після «Звук та Система», а під нею 2 списки поряд: Мова (2 великі букви) та Стать
        donate_label = tr("ui_099", "❤️ Підтримати")
        self.donate_btn = QPushButton(donate_label)
        self.donate_btn._full_text = donate_label  # type: ignore[attr-defined]
        self.donate_btn._icon_text = donate_label.split()[0] if donate_label.split() else "❤️"  # type: ignore[attr-defined]
        self.donate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.donate_btn.setMinimumHeight(30)
        self.donate_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.donate_btn.setToolTip(tr("ui_100", "Підтримати розробку проєкту"))
        self.donate_btn.setStyleSheet(
            "QPushButton { background-color: #362B4C; color: #F5D0FE; border: 1px solid #7E57C2; border-radius: 10px; padding: 8px 10px; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #463763; border-color: #A855F7; color: #FFFFFF; }"
        )
        self.donate_btn.clicked.connect(self._open_donate_dialog)
        sb_layout.addWidget(self.donate_btn)

        self._sb_filters_container = QWidget()
        self._sb_filters_container.setObjectName("sbFiltersContainer")
        self._sb_filters_container.setStyleSheet("QWidget#sbFiltersContainer { background: transparent; }")
        filters_row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._sb_filters_container)
        filters_row.setContentsMargins(0, 0, 0, 0)
        filters_row.setSpacing(6)
        self._sb_filters_row = filters_row

        self.sidebar_lang_combo = VoiceComboBox()
        self.sidebar_lang_combo.setFixedWidth(54)
        self.sidebar_lang_combo.setFixedHeight(32)
        self.sidebar_lang_combo.setToolTip(tr("ui_101", "Мова голосів, озвучки та AI-коректора"))
        seen_sb_langs = set()
        for loc_item in list_available_ui_languages():
            c_code = str(loc_item.get("code", "")).strip().lower()
            c_short = str(loc_item.get("short", "") or c_code.upper()).strip().upper()
            if c_code and c_code not in seen_sb_langs:
                seen_sb_langs.add(c_code)
                self.sidebar_lang_combo.add_gender_item(c_short, c_code, "")
        cur_lang = str(config.get("app_language", "en")).lower()
        if cur_lang not in seen_sb_langs:
            cur_lang = "en" if "en" in seen_sb_langs else (next(iter(seen_sb_langs), "en"))
            config.set("app_language", cur_lang)
        lang_idx = self.sidebar_lang_combo.findData(cur_lang)
        self.sidebar_lang_combo.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        self.sidebar_lang_combo.currentIndexChanged.connect(self._on_sidebar_lang_changed)
        filters_row.addWidget(self.sidebar_lang_combo)

        self.sidebar_gender_combo = VoiceComboBox()
        self.sidebar_gender_combo.setFixedHeight(32)
        self.sidebar_gender_combo.setToolTip(
            tr("ui_102", "Які голоси показувати у списку:\n• Всі голоси (і жіночі, і чоловічі)\n• Жіночі (Ж)\n• Чоловічі (М)")
        )
        self.sidebar_gender_combo.add_gender_item(tr("ui_103", "Всі голоси"), "both", "")
        self.sidebar_gender_combo.add_gender_item(tr("ui_104", "Жіночі"), "female", "female")
        self.sidebar_gender_combo.add_gender_item(tr("ui_105", "Чоловічі"), "male", "male")
        self.sidebar_gender_combo.view().setMinimumWidth(135)
        cur_gender = str(config.get("voice_gender_filter", "both")).lower()
        gen_idx = self.sidebar_gender_combo.findData(cur_gender)
        self.sidebar_gender_combo.setCurrentIndex(gen_idx if gen_idx >= 0 else 0)
        self.sidebar_gender_combo.currentIndexChanged.connect(self._on_sidebar_gender_changed)
        filters_row.addWidget(self.sidebar_gender_combo, 1)

        for sb_combo in (self.sidebar_lang_combo, self.sidebar_gender_combo):
            sb_combo.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            sb_combo.customContextMenuRequested.connect(
                lambda pos, w=sb_combo: self._on_sidebar_context_menu(w.mapTo(self.right_sidebar, pos))
            )

        sb_layout.addWidget(self._sb_filters_container)

        sb_layout.addStretch(1)

        # Зрозумілий блок швидких дій унизу бокової панелі
        action_card = QFrame()
        action_card.setProperty("class", "card")
        action_card.setObjectName("sbActionCard")
        self._sb_action_card = action_card
        ac_lay = QVBoxLayout(action_card)
        ac_lay.setContentsMargins(7, 9, 7, 9)
        ac_lay.setSpacing(6)
        self._sb_ac_lay = ac_lay

        ac_hdr_row = QHBoxLayout()
        ac_title = QLabel(tr("ui_106", "Швидкі дії:"))
        ac_title.setStyleSheet("color: #CBD5E1; font-size: 12px; font-weight: 700;")
        self._sb_ac_title = ac_title
        ac_hdr_row.addWidget(ac_title)
        ac_hdr_row.addStretch(1)
        ac_help_btn = HelpButton(
            tr("ui_107", "Як писати і озвучувати текст на ПК?"),
            tr(
                "ui_108",
                "<b>Вікно програми можна згорнути!</b><br>"
                "Друкувати можна прямо поверх ігор, браузера чи месенджерів.<br><br>"
                "• <b>Почати набір:</b> натисніть <b>{hk_toggle}</b> або кнопку <b>«Почати писати»</b> нижче.<br>"
                "• <b>Індикатор:</b> унизу екрана з'явиться крапка — можна друкувати.<br>"
                "• <b>Озвучити:</b> натисніть <b>{hk_send}</b>.<br>"
                "• <b>Скасувати:</b> натисніть <b>{hk_cancel}</b>, якщо передумали.<br><br>"
                "<i>Якщо у захищеній грі текст не набирається, запустіть програму від імені Адміністратора або перемкніть спосіб набору у «Гарячих клавішах».</i>",
            ),
        )
        self._sb_ac_help_btn = ac_help_btn
        ac_hdr_row.addWidget(ac_help_btn)
        ac_lay.addLayout(ac_hdr_row)

        self.sidebar_hk_label = QLabel()
        self.sidebar_hk_label.setWordWrap(True)
        self.sidebar_hk_label.setStyleSheet("color: #E2E8F0; font-size: 11px;")
        ac_lay.addWidget(self.sidebar_hk_label)

        self._sb_ac_btns_wrap = QWidget()
        self._sb_ac_btns_wrap.setObjectName("sbAcBtnsWrap")
        self._sb_ac_btns_wrap.setStyleSheet("QWidget#sbAcBtnsWrap { background: transparent; border: none; }")
        self._sb_ac_btns_row = QBoxLayout(QBoxLayout.Direction.TopToBottom, self._sb_ac_btns_wrap)
        self._sb_ac_btns_row.setContentsMargins(0, 0, 0, 0)
        self._sb_ac_btns_row.setSpacing(6)
        self._sb_ac_btns_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.toggle_typing_sidebar_btn = QPushButton(tr("ui_109", "⌨️ Почати писати"))
        self.toggle_typing_sidebar_btn.setProperty("class", "primaryBtn")
        self.toggle_typing_sidebar_btn.setStyleSheet("padding: 7px 8px;")
        self.toggle_typing_sidebar_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle_typing_sidebar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_typing_sidebar_btn.setToolTip(
            tr("ui_110", "Вмикає режим набору тексту прямо поверх екрана.\n"
            "Надрукуйте фразу на клавіатурі та натисніть Enter, щоб озвучити її.")
        )
        self.toggle_typing_sidebar_btn.clicked.connect(self._on_manual_toggle_typing)
        self._sb_ac_btns_row.addWidget(self.toggle_typing_sidebar_btn)

        self.stop_sound_btn = QPushButton(tr("ui_111", "⏹ Зупинити голос"))
        self.stop_sound_btn._full_text = tr("ui_111", "⏹ Зупинити голос")  # type: ignore[attr-defined]
        self.stop_sound_btn._icon_text = "⏹"  # type: ignore[attr-defined]
        self.stop_sound_btn.setProperty("class", "dangerBtn")
        self.stop_sound_btn.setStyleSheet("padding: 7px 8px;")
        self.stop_sound_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stop_sound_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_sound_btn.setToolTip(
            tr("ui_112", "Зупиняє поточну фразу. Три швидкі кліки підряд очищають усю чергу.")
        )
        self.stop_sound_btn.clicked.connect(tts_manager.stop_current)
        self._sb_ac_btns_row.addWidget(self.stop_sound_btn)
        ac_lay.addWidget(self._sb_ac_btns_wrap)

        self.live_done_label = QLabel("")
        self.live_done_label.setWordWrap(True)
        self.live_done_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.live_done_label.setStyleSheet("color: #86EFAC; font-size: 10px; margin-top: 2px;")
        self.live_done_label.setVisible(False)
        ac_lay.addWidget(self.live_done_label)

        self.live_status_label = QLabel(tr("ui_113", "Система готова"))
        self.live_status_label.setWordWrap(True)
        self.live_status_label.setMinimumHeight(15)
        self.live_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.live_status_label.setStyleSheet("color: #A5B4FC; font-size: 11px; margin-top: 1px;")
        ac_lay.addWidget(self.live_status_label)

        sb_layout.addWidget(action_card)

        root_layout.addWidget(sidebar)
        self._apply_sidebar_sections_visibility()
        hidden_sections = self._get_hidden_sidebar_sections()
        initial_page = next(
            (
                int(getattr(btn, "_page_index", i))
                for i, btn in enumerate(self.nav_buttons)
                if str(getattr(btn, "_section_key", "")) not in hidden_sections
            ),
            0,
        )
        self.switch_page(initial_page)
        self._refresh_status_banners()
        self._update_sidebar_compact_mode(force=True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_sidebar_compact_mode()
        if hasattr(self, "test_voice_reaction_controller") and self.test_voice_reaction_controller._tag_picker.isVisible():
            self.test_voice_reaction_controller.sync_picker()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if hasattr(self, "test_voice_reaction_controller") and self.test_voice_reaction_controller._tag_picker.isVisible():
            self.test_voice_reaction_controller.sync_picker()

    def hideEvent(self, event) -> None:
        if hasattr(self, "test_voice_reaction_controller"):
            self.test_voice_reaction_controller.close_picker()
        super().hideEvent(event)

    def _get_hidden_sidebar_sections(self) -> set[str]:
        """Повертає набір прихованих ключів розділів бокової панелі (гарантуючи хоча б 1 видимий)."""
        keys = getattr(self, "_nav_section_keys", [])
        valid_keys = set(keys)
        raw = config.get("sidebar_hidden_sections", [])
        hidden: set[str] = set()
        if isinstance(raw, (list, tuple, set)):
            for item in raw:
                s = str(item or "").strip()
                if s in valid_keys:
                    hidden.add(s)
        if keys and len(hidden) >= len(keys):
            hidden.discard(keys[0])
        return hidden

    def _apply_sidebar_sections_visibility(self) -> None:
        """Застосовує видимість кнопок розділів у боковій панелі згідно з конфігом."""
        hidden = self._get_hidden_sidebar_sections()
        for btn in getattr(self, "nav_buttons", []):
            sec_key = str(getattr(btn, "_section_key", ""))
            btn.setVisible(sec_key not in hidden)

    def _toggle_sidebar_section(self, sec_key: str) -> None:
        """Перемикає видимість конкретного розділу бокової панелі та зберігає вибір у конфіг."""
        keys = list(getattr(self, "_nav_section_keys", []))
        if sec_key not in keys:
            return
        hidden = self._get_hidden_sidebar_sections()
        if sec_key in hidden:
            hidden.discard(sec_key)
        else:
            if len(keys) - len(hidden) <= 1:
                return
            hidden.add(sec_key)
        ordered_hidden = [k for k in keys if k in hidden]
        config.set("sidebar_hidden_sections", ordered_hidden)
        self._apply_sidebar_sections_visibility()

        if hasattr(self, "pages"):
            cur_idx = self.pages.currentIndex()
            cur_btn = self.nav_buttons[cur_idx] if 0 <= cur_idx < len(self.nav_buttons) else None
            if cur_btn is not None and str(getattr(cur_btn, "_section_key", "")) in hidden:
                next_idx = next(
                    (
                        int(getattr(btn, "_page_index", i))
                        for i, btn in enumerate(self.nav_buttons)
                        if str(getattr(btn, "_section_key", "")) not in hidden
                    ),
                    0,
                )
                self.switch_page(next_idx)
        self._update_sidebar_compact_mode(force=True)

    def _set_sidebar_always_mini(self, enabled: bool) -> None:
        """Вмикає або вимикає постійний міні-режим бокової панелі."""
        config.set("sidebar_always_mini", bool(enabled))
        self._update_sidebar_compact_mode(force=True)

    def _build_sidebar_context_menu(self) -> QMenu:
        """Формує контекстне меню ПКМ для бокової панелі (видимість розділів і «Міні завжди»)."""
        menu = QMenu(self.right_sidebar)
        check_svg = get_check_svg_qss_url()
        menu.setStyleSheet(
            "QMenu { background-color: #252A3B; color: #F8FAFC; border: 1px solid #3E4766; border-radius: 8px; padding: 6px; }"
            "QMenu::item { padding: 7px 16px 7px 10px; border-radius: 6px; }"
            "QMenu::item:selected { background-color: #635BFF; color: #FFFFFF; }"
            "QMenu::item:disabled { color: #64748B; }"
            "QMenu::separator { height: 1px; background: #373F59; margin: 4px 6px; }"
            "QMenu::indicator { width: 15px; height: 15px; margin-left: 4px; border-radius: 4px; border: 1px solid #525E85; background-color: #1B1F2D; }"
            f'QMenu::indicator:checked {{ background-color: #635BFF; border-color: #827BFF; image: url("{check_svg}"); }}'
            f'QMenu::indicator:checked:disabled {{ background-color: #3A3866; border-color: #4D4B80; image: url("{check_svg}"); }}'
        )
        hidden = self._get_hidden_sidebar_sections()
        visible_count = sum(1 for k in getattr(self, "_nav_section_keys", []) if k not in hidden)
        for btn in getattr(self, "nav_buttons", []):
            sec_key = str(getattr(btn, "_section_key", ""))
            label = str(getattr(btn, "_full_text", btn.text()))
            is_visible = sec_key not in hidden
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(is_visible)
            act.setData(sec_key)
            if is_visible and visible_count <= 1:
                act.setEnabled(False)
            act.triggered.connect(lambda _checked=False, k=sec_key: self._toggle_sidebar_section(k))
            menu.addAction(act)

        menu.addSeparator()

        act_mini = QAction(tr("sidebar.ctx.always_mini", "Міні завжди"), menu)
        act_mini.setCheckable(True)
        act_mini.setChecked(bool(config.get("sidebar_always_mini", False)))
        act_mini.setData("always_mini")
        act_mini.triggered.connect(lambda _checked=False, a=act_mini: self._set_sidebar_always_mini(a.isChecked()))
        menu.addAction(act_mini)
        return menu

    def _on_sidebar_context_menu(self, pos: QPoint) -> None:
        if not hasattr(self, "right_sidebar"):
            return
        menu = self._build_sidebar_context_menu()
        try:
            menu.exec(self.right_sidebar.mapToGlobal(pos))
        finally:
            menu.deleteLater()

    def _compute_sidebar_short_level(self) -> int:
        """
        Обчислює рівень вертикального стиснення блоку «Швидкі дії» (0, 1 або 2)
        за інваріантною базовою висотою розділів, фільтрів, резервом під 2 рядки статусу та гістерезисом (без мерехтіння).
        """
        avail_h = (
            self.right_sidebar.height()
            if (self.isVisible() and self.right_sidebar.isVisible() and self.right_sidebar.height() > 0)
            else self.height()
        )
        if avail_h <= 0:
            return 0

        # Базові розміри рівня 0/1 кешуються, щоб перехід у рівень 2 не змінював поріг і не викликав мерехтіння.
        if self._sidebar_short_level < 2 and not self._sidebar_compact:
            vis_nav = [btn.sizeHint().height() for btn in self.nav_buttons if not btn.isHidden()]
            if vis_nav:
                self._sb_nav_btn_h = max(28, max(vis_nav))
            if not self.donate_btn.isHidden():
                self._sb_donate_h = max(30, self.donate_btn.sizeHint().height())
            self._sb_brand_h = max(
                24,
                max(self._sb_brand_title.sizeHint().height(), self._sb_brand_help_btn.sizeHint().height()) + 4,
            )
            self._sb_full_btn_h = max(
                26, self.toggle_typing_sidebar_btn.sizeHint().height(), self.stop_sound_btn.sizeHint().height()
            )

        sb_top_margin = 12
        sb_bot_margin = 12
        sb_sp = 6
        brand_h = int(getattr(self, "_sb_brand_h", 28))
        vis_nav_count = sum(1 for btn in self.nav_buttons if not btn.isHidden())
        nav_h = vis_nav_count * int(getattr(self, "_sb_nav_btn_h", 35))
        donate_h = 0 if self.donate_btn.isHidden() else int(getattr(self, "_sb_donate_h", 36))
        filters_h = 0 if self._sb_filters_container.isHidden() else max(32, self._sb_filters_container.sizeHint().height())

        top_items = 1 + vis_nav_count + (0 if self.donate_btn.isHidden() else 1) + (0 if self._sb_filters_container.isHidden() else 1)
        top_h = sb_top_margin + brand_h + nav_h + donate_h + filters_h + sb_sp * max(0, top_items - 1)

        fm_status = QFontMetrics(self.live_status_label.font())
        fm_done = QFontMetrics(self.live_done_label.font())
        two_lines_h = fm_status.lineSpacing() + fm_done.lineSpacing() + 4
        cur_status_h = (
            (self.live_done_label.sizeHint().height() if self.live_done_label.text().strip() else 0)
            + (self.live_status_label.sizeHint().height() if self.live_status_label.text().strip() else 0)
        )
        status_reserve_h = max(two_lines_h, cur_status_h, 30)

        if self._sidebar_short_level == 0 and not self._sidebar_compact:
            card_hint_h = self._sb_action_card.sizeHint().height()
            if card_hint_h > cur_status_h:
                self._sb_lvl0_base_h = card_hint_h - cur_status_h
        btn_h = max(26, int(getattr(self, "_sb_full_btn_h", 30)))

        # Запас 12px до фільтрів / верхніх елементів + гістерезис 10px при поверненні на вищий рівень
        safety_gap = 12
        remaining_for_card = avail_h - top_h - sb_bot_margin - safety_gap
        h_level0 = int(getattr(self, "_sb_lvl0_base_h", 175)) + status_reserve_h
        h_level1 = 12 + (2 * btn_h + 4) + status_reserve_h + 4 * 2

        cur_level = int(getattr(self, "_sidebar_short_level", 0))
        hyst = 10
        thresh_0 = h_level0 + (hyst if cur_level >= 1 else 0)
        thresh_1 = h_level1 + (hyst if cur_level >= 2 else 0)

        if remaining_for_card >= thresh_0:
            return 0
        if remaining_for_card >= thresh_1:
            return 1
        return 2

    def _update_sidebar_compact_mode(self, force: bool = False) -> None:
        """При фізичній ширині < 1138px або режимі «Міні завжди» звужує бокове меню до іконок; по висоті адаптує «Швидкі дії» у 2 рівні."""
        if not hasattr(self, "right_sidebar"):
            return
        dpr = max(1.0, float(self.devicePixelRatioF()))
        phys_w = round(self.width() * dpr)
        always_mini = bool(config.get("sidebar_always_mini", False))
        compact = always_mini or (phys_w < 1138)
        short_level = 0 if compact else self._compute_sidebar_short_level()
        short_h = short_level > 0
        if not force and compact == self._sidebar_compact and short_level == self._sidebar_short_level:
            self._sync_sidebar_minimum_height(compact)
            return
        self._sidebar_compact = compact
        self._sidebar_short_level = short_level
        self._sidebar_short_h = short_h

        if compact:
            self.right_sidebar.setFixedWidth(44)
            self._sb_layout.setContentsMargins(3, 8, 3, 8)
            self._sb_layout.setSpacing(4)
            self._sb_brand_title.setStyleSheet("color: #FFFFFF; font-size: 14px; font-weight: 800;")
            self._sb_brand_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._sb_brand_title.setPixmap(make_emoji_icon("🎙️", 20).pixmap(QSize(20, 20), dpr))
            self._sb_brand_help_btn.setVisible(False)
            for btn in self.nav_buttons:
                apply_emoji_button_icon(btn, getattr(btn, "_icon_text", btn.text()), 18)
                btn.setStyleSheet("padding: 6px 0px; text-align: center; border-radius: 8px;")
            apply_emoji_button_icon(self.donate_btn, getattr(self.donate_btn, "_icon_text", "❤️"), 18)
            self.donate_btn.setStyleSheet(
                "QPushButton { background-color: #362B4C; color: #F5D0FE; border: 1px solid #7E57C2; border-radius: 8px; padding: 6px 0px; text-align: center; font-weight: 700; }"
                "QPushButton:hover { background-color: #463763; border-color: #A855F7; color: #FFFFFF; }"
            )
            self._sb_filters_row.setDirection(QBoxLayout.Direction.TopToBottom)
            self.sidebar_lang_combo.setFixedWidth(38)
            self.sidebar_lang_combo.setFixedHeight(32)
            self.sidebar_gender_combo.setFixedWidth(38)
            self.sidebar_gender_combo.setFixedHeight(32)
            # У вузькому режимі прибираємо фон і рамку блоку «Швидкі дії» — лишаються тільки кнопки
            self._sb_action_card.setStyleSheet(
                "QFrame#sbActionCard { background: transparent; border: none; }"
            )
            self._sb_ac_lay.setContentsMargins(0, 0, 0, 0)
            self._sb_ac_lay.setSpacing(4)
            self._sb_ac_btns_wrap.setMinimumHeight(0)
            self._sb_ac_btns_wrap.setMaximumHeight(16777215)
            self._sb_ac_btns_row.setDirection(QBoxLayout.Direction.TopToBottom)
            self._sb_ac_btns_row.setSpacing(4)
            self._sb_ac_btns_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            self._sb_ac_title.setVisible(False)
            self._sb_ac_help_btn.setVisible(False)
            self.sidebar_hk_label.setVisible(False)
            self.live_done_label.setVisible(False)
            self.live_status_label.setVisible(False)
            for b in (self.toggle_typing_sidebar_btn, self.stop_sound_btn):
                b.setMinimumSize(38, 26)
                b.setMaximumSize(16777215, 32)
                b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            apply_emoji_button_icon(self.stop_sound_btn, getattr(self.stop_sound_btn, "_icon_text", "⏹"), 18)
            self.stop_sound_btn.setStyleSheet("padding: 6px 0px; text-align: center; border-radius: 8px;")
            self.toggle_typing_sidebar_btn.setStyleSheet("padding: 6px 0px; text-align: center; border-radius: 8px;")
        else:
            self.right_sidebar.setFixedWidth(175)
            is_lvl2 = short_level >= 2
            self._sb_layout.setContentsMargins(6, 12, 6, 12)
            self._sb_layout.setSpacing(6)
            self._sb_brand_title.setText("🎙️ SilentVoice")
            self._sb_brand_title.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 800;")
            self._sb_brand_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self._sb_brand_help_btn.setVisible(True)
            for btn in self.nav_buttons:
                apply_emoji_button_icon(btn, getattr(btn, "_full_text", btn.text()), 15, split_leading=True)
                btn.setStyleSheet("")
            apply_emoji_button_icon(self.donate_btn, getattr(self.donate_btn, "_full_text", self.donate_btn.text()), 15, split_leading=True)
            self.donate_btn.setStyleSheet(
                "QPushButton { background-color: #362B4C; color: #F5D0FE; border: 1px solid #7E57C2; border-radius: 10px; padding: 8px 10px; font-size: 13px; font-weight: 700; }"
                "QPushButton:hover { background-color: #463763; border-color: #A855F7; color: #FFFFFF; }"
            )
            self._sb_filters_row.setDirection(QBoxLayout.Direction.LeftToRight)
            self.sidebar_lang_combo.setFixedWidth(54)
            self.sidebar_lang_combo.setFixedHeight(32)
            self.sidebar_gender_combo.setMinimumWidth(0)
            self.sidebar_gender_combo.setMaximumWidth(16777215)
            self.sidebar_gender_combo.setFixedHeight(32)
            self._sb_action_card.setStyleSheet("")
            self._sb_ac_lay.setContentsMargins(7, 5 if is_lvl2 else (6 if short_h else 9), 7, 5 if is_lvl2 else (6 if short_h else 9))
            self._sb_ac_lay.setSpacing(4 if short_h else 6)
            self._sb_ac_title.setVisible(short_level == 0)
            self._sb_ac_help_btn.setVisible(short_level == 0)
            self.sidebar_hk_label.setVisible(short_level == 0)
            self.live_done_label.setVisible(bool(self.live_done_label.text().strip()))
            self.live_status_label.setVisible(True)
            if is_lvl2:
                self._sb_ac_btns_wrap.setMinimumHeight(24)
                self._sb_ac_btns_wrap.setMaximumHeight(32)
                self._sb_ac_btns_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                self._sb_ac_btns_row.setDirection(QBoxLayout.Direction.LeftToRight)
                self._sb_ac_btns_row.setSpacing(7)
                self._sb_ac_btns_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
                for b in (self.toggle_typing_sidebar_btn, self.stop_sound_btn):
                    b.setMinimumSize(38, 24)
                    b.setMaximumSize(16777215, 32)
                    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                apply_emoji_button_icon(self.stop_sound_btn, getattr(self.stop_sound_btn, "_icon_text", "⏹"), 16)
                self.stop_sound_btn.setStyleSheet("padding: 7px 0px; text-align: center; border-radius: 8px;")
                self.toggle_typing_sidebar_btn.setStyleSheet("padding: 7px 0px; text-align: center; border-radius: 8px;")
            else:
                self._sb_ac_btns_wrap.setMinimumHeight(0)
                self._sb_ac_btns_wrap.setMaximumHeight(16777215)
                self._sb_ac_btns_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                self._sb_ac_btns_row.setDirection(QBoxLayout.Direction.TopToBottom)
                self._sb_ac_btns_row.setSpacing(4 if short_h else 6)
                self._sb_ac_btns_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
                for b in (self.toggle_typing_sidebar_btn, self.stop_sound_btn):
                    b.setMinimumSize(0, 0)
                    b.setMaximumSize(16777215, 16777215)
                    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                apply_emoji_button_icon(self.stop_sound_btn, getattr(self.stop_sound_btn, "_full_text", self.stop_sound_btn.text()), 15, split_leading=True)
                self.stop_sound_btn.setStyleSheet("padding: 7px 8px;")
                self.toggle_typing_sidebar_btn.setStyleSheet("padding: 7px 8px;")

        self._update_typing_sidebar_btn(bool(getattr(self, "_typing_btn_active", False)))
        if hasattr(self, "pages"):
            self._update_sidebar_filters_visibility(self.pages.currentIndex())
        self._sync_sidebar_minimum_height(compact)
        _activate_layout_tree(self.right_sidebar)

    def _sync_sidebar_status_heights(self) -> None:
        """Оновлює мінімальну висоту рядків статусу під кнопками, щоб 2-рядковий текст не наїжджав на кнопки."""
        if not hasattr(self, "live_status_label"):
            return
        card_inner_w = 147
        status_txt = self.live_status_label.text().strip()
        status_h = max(15, self.live_status_label.heightForWidth(card_inner_w) if status_txt else 15)
        self.live_status_label.setMinimumHeight(status_h)
        if hasattr(self, "live_done_label"):
            done_txt = self.live_done_label.text().strip()
            done_h = max(14, self.live_done_label.heightForWidth(card_inner_w)) if done_txt else 0
            self.live_done_label.setMinimumHeight(done_h)

    def _sync_sidebar_minimum_height(self, compact: bool) -> None:
        """Тримає мінімальну висоту головного вікна достатньою для еластичних кнопок розділів, фільтрів і швидких дій без обрізання тексту."""
        if not hasattr(self, "right_sidebar"):
            return
        self._sync_sidebar_status_heights()
        vis_nav = sum(1 for btn in self.nav_buttons if not btn.isHidden())
        has_filters = hasattr(self, "_sb_filters_container") and not self._sb_filters_container.isHidden()
        if compact:
            # Еластичні іконки: розділи ~28px, donate ~28px, два фільтри 38x32, дві кнопки >=26px
            needed = 16 + 24 + vis_nav * 28 + 28 + (68 if has_filters else 0) + 56 + 4 * (vis_nav + (4 if has_filters else 2))
        else:
            fm_status = QFontMetrics(self.live_status_label.font())
            fm_done = QFontMetrics(self.live_done_label.font())
            two_lines_h = fm_status.lineSpacing() + fm_done.lineSpacing() + 4
            cur_status_h = (
                (self.live_done_label.minimumHeight() if (hasattr(self, "live_done_label") and self.live_done_label.text().strip()) else 0)
                + self.live_status_label.minimumHeight()
            )
            status_reserve = max(two_lines_h, cur_status_h, 32)
            # Еластичні кнопки розділів (>=33px), donate (>=30px), фільтри 32px, Level-2 картка (кнопки >=24px + резерв статусу + відступи)
            needed = 24 + 28 + vis_nav * 33 + 30 + (32 if has_filters else 0) + (38 + status_reserve) + 6 * (vis_nav + (3 if has_filters else 2))
        screen = self.screen() or QGuiApplication.primaryScreen()
        max_allowed = max(380, int(screen.availableGeometry().height()) - 80) if screen is not None else 700
        min_h = min(max_allowed, max(380, needed))
        if self.minimumHeight() != min_h:
            self.setMinimumHeight(min_h)

    def _get_default_test_phrase(self, lang: Optional[str] = None) -> str:
        """Повертає стандартну тестову фразу мовою вибраних голосів (app_language)."""
        import json
        target = str(lang or config.get("app_language", "uk") or "uk").strip().lower() or "uk"
        loc_file = get_locales_dir() / f"{target}.json"
        if loc_file.exists():
            try:
                data = json.loads(loc_file.read_text(encoding="utf-8"))
                val = str(data.get("ui_120", "")).strip()
                if val:
                    return val
            except Exception:
                pass
        return tr("ui_120", "Привіт! Тепер цей голос говоритиме замість мене.")

    def _all_default_test_phrases(self) -> set[str]:
        import json
        phrases = {tr("ui_120", "Привіт! Тепер цей голос говоритиме замість мене.")}
        loc_dir = get_locales_dir()
        if loc_dir.exists():
            for p in loc_dir.glob("*.json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    v = str(data.get("ui_120", "")).strip()
                    if v:
                        phrases.add(v)
                except Exception:
                    pass
        return phrases

    def _ensure_page_built(self, index: int) -> bool:
        pending = getattr(self, "_deferred_pages", None)
        if not pending or index not in pending:
            return False
        host, builder_name = pending.pop(index)
        page_w = getattr(self, builder_name)()
        host_lay = host.layout()
        if host_lay is not None:
            host_lay.addWidget(page_w)
        if index in (2, 3):
            self._refresh_status_banners()
        return True

    def _ensure_all_deferred_ui_built(self) -> None:
        if not getattr(self, "_deferred_tts_tabs", None) and not getattr(self, "_deferred_pages", None):
            return
        use_install_cache = hasattr(tts_manager, "begin_install_status_cache") and hasattr(tts_manager, "end_install_status_cache")
        if use_install_cache:
            tts_manager.begin_install_status_cache()
        self._building_initial_ui = True
        try:
            for t_idx in list(getattr(self, "_deferred_tts_tabs", {}).keys()):
                self._ensure_tts_tab_built(t_idx, sync_selectors=False)
            for p_idx in list(getattr(self, "_deferred_pages", {}).keys()):
                self._ensure_page_built(p_idx)
        finally:
            self._building_initial_ui = False
            if use_install_cache:
                tts_manager.end_install_status_cache()
        self._sync_tts_page_selectors()
        self._populate_api_add_combos()
        self._refresh_status_banners()
        if getattr(self, "_post_show_tasks_scheduled", False):
            self._schedule_post_ui_background_tasks()

    def _step_deferred_ui_build(self) -> None:
        if getattr(self, "_quit_in_progress", False):
            return
        use_install_cache = hasattr(tts_manager, "begin_install_status_cache") and hasattr(tts_manager, "end_install_status_cache")
        if use_install_cache:
            tts_manager.begin_install_status_cache()
        try:
            for t_idx in (2, 1, 3, 4, 5):
                if t_idx in getattr(self, "_deferred_tts_tabs", {}):
                    self._ensure_tts_tab_built(t_idx, sync_selectors=False)
                    if not getattr(self, "_deferred_tts_tabs", None):
                        prev_flag = getattr(self, "_building_initial_ui", False)
                        self._building_initial_ui = True
                        try:
                            self._sync_tts_page_selectors()
                        finally:
                            self._building_initial_ui = prev_flag
                        self._populate_api_add_combos()
                    QTimer.singleShot(5, self._step_deferred_ui_build)
                    return
            for p_idx in (1, 2, 3, 4, 5):
                if p_idx in getattr(self, "_deferred_pages", {}):
                    self._ensure_page_built(p_idx)
                    if getattr(self, "_deferred_pages", None):
                        QTimer.singleShot(5, self._step_deferred_ui_build)
                        return
            self._refresh_status_banners()
            self._schedule_post_ui_background_tasks()
        finally:
            if use_install_cache:
                tts_manager.end_install_status_cache()

    def _on_sidebar_lang_changed(self) -> None:
        self._ensure_all_deferred_ui_built()
        from core.config import sync_default_quick_phrases_for_lang
        from core.omnivoice_tags import sync_default_reaction_commands_for_lang
        lang = str(self.sidebar_lang_combo.currentData() or "uk").strip().lower() or "uk"
        config.update({"app_language": lang, "language_confirmed": True})
        qp_changed = sync_default_quick_phrases_for_lang(lang)
        synced_rc = sync_default_reaction_commands_for_lang(config.data, lang)
        if synced_rc is not None:
            config.set("reaction_commands", synced_rc)
        if qp_changed or synced_rc is not None:
            self.keyboard_hook.update_from_config(config.data)
        if qp_changed:
            self._rebuild_quick_phrases_grid()
        if synced_rc is not None and hasattr(self, "reaction_commands_card"):
            self.reaction_commands_card.rebuild_list()
        if hasattr(self, "test_voice_input"):
            cur_txt = self.test_voice_input.text().strip()
            if not cur_txt or cur_txt in self._all_default_test_phrases():
                self.test_voice_input.setText(self._get_default_test_phrase(lang))
        # Мова інтерфейсу не змінюється автоматично при перемиканні мови голосів — лише вручну в налаштуваннях
        self._rebuild_local_engine_cards()
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()
        self._populate_api_add_combos()
        if lang == "ru":
            self._auto_connect_silero_bot()
        tts_manager.schedule_smart_warmup(1.5, "voice_lang_changed")

    def _check_pending_first_run_lang(self) -> None:
        """Мова інтерфейсу змінюється виключно вручну, без автоперемикання за локаллю ОС."""
        if hasattr(self, "_lang_net_retry_timer"):
            self._lang_net_retry_timer.stop()
        return

        from core.i18n import detect_system_language, get_locales_dir, has_internet_connection
        sys_code, native_name, eng_name = detect_system_language()
        if (get_locales_dir() / f"{sys_code}.json").exists():
            config.set("first_run_lang_checked", True)
            if hasattr(self, "_lang_net_retry_timer"):
                self._lang_net_retry_timer.stop()
            return

        def _probe() -> bool:
            return has_internet_connection(timeout=2.0)

        def _on_probe_done(online: Any, err: str) -> None:
            if not online or err or bool(config.get("first_run_lang_checked", False)):
                return
            if not self.isVisible() or getattr(self, "_first_run_lang_prompt_active", False):
                return
            self._first_run_lang_prompt_active = True
            if hasattr(self, "_lang_net_retry_timer"):
                self._lang_net_retry_timer.stop()
            try:
                from ui.dialogs import FirstRunLanguageDialog
                prev_ui = get_ui_language()
                dlg = FirstRunLanguageDialog(sys_code, native_name, eng_name, self)
                dlg.exec()
                new_ui = get_ui_language()
                if new_ui != prev_ui:
                    set_ui_language(prev_ui)
                    self._schedule_live_ui_language(new_ui)
                else:
                    self._rebuild_local_engine_cards()
                    self._rebuild_online_cards()
                    self._sync_tts_page_selectors()
            finally:
                self._first_run_lang_prompt_active = False

        run_in_background(self, _probe, _on_probe_done)

    def _ensure_language_confirmed(self) -> bool:
        """
        Якщо новий користувач вперше встановлює голосову модель, питає підтвердження мови.
        Після вибору мови більше ніколи не перепитує, застосовує мову усюди та встановлює лише голоси для неї.
        """
        if bool(config.get("language_confirmed", False)):
            return True
        from ui.dialogs import LanguageConfirmDialog

        dlg = LanguageConfirmDialog(self)
        if dlg.exec() != LanguageConfirmDialog.DialogCode.Accepted:
            return False
        chosen_lang = dlg.selected_language()
        if hasattr(self, "sidebar_lang_combo"):
            self.sidebar_lang_combo.blockSignals(True)
            idx = self.sidebar_lang_combo.findData(chosen_lang)
            if idx >= 0:
                self.sidebar_lang_combo.setCurrentIndex(idx)
            self.sidebar_lang_combo.blockSignals(False)
        tts_manager.clear_silero_cache()
        tts_manager._piper_cache.clear()
        self._rebuild_local_engine_cards()
        self._sync_tts_page_selectors()
        self._populate_api_add_combos()
        return True

    def _on_sidebar_gender_changed(self) -> None:
        gender = str(self.sidebar_gender_combo.currentData() or "both")
        config.set("voice_gender_filter", gender)
        self._sync_tts_page_selectors()

    def _populate_api_add_combos(self) -> None:
        """Оновлює порядок сервісів у випадаючих списках онлайн-TTS та AI відповідно до обраної мови."""
        self._populate_online_add_combo()
        self._populate_ai_add_combo()

    def _populate_online_add_combo(self) -> None:
        if not hasattr(self, "online_add_combo"):
            return
        cur = str(self.online_add_combo.currentData() or "")
        lang = str(config.get("app_language", "uk")).lower()
        labels: Dict[str, str] = {
            "edge": tr("online.add.edge", "Microsoft Edge-TTS (безкоштовно, без ключа)"),
            "silero_bot": tr("online.add.silero_bot", "Silero Bot — Telegram (пробний ліміт/день, доступно в РФ)"),
            "fish_audio": (
                tr("online.add.fish_audio_ru", "Fish Audio API (безкоштовно, клонування, доступно в РФ)")
                if lang == "ru"
                else tr("online.add.fish_audio", "Fish Audio API (безкоштовно, клонування)")
            ),
            "deepgram": tr("online.add.deepgram", "Deepgram Aura-2 TTS (бонус $200 ≈ 6.6M симв., без картки)"),
            "google": tr("online.add.google", "Google Cloud TTS (~безкоштовно: Chirp 3 HD, 1M/міс., картка)"),
            "azure": tr("online.add.azure", "Microsoft Azure TTS (~безкоштовно: 500k/міс., стилі голосу)"),
            "elevenlabs": tr("online.add.elevenlabs", "ElevenLabs API (малий ліміт/міс., клонування платно)"),
            "openai": tr("online.add.openai", "OpenAI TTS API (тільки платно)"),
            "local_tts_api": tr("online.add.local_tts_api", "Локальний TTS-сервер (локально, OpenAI-сумісний)"),
        }
        ordered_keys = get_supported_online_providers_for_lang(lang, include_local_server=True)
        existing_providers = {
            str(item.get("provider", "")).strip()
            for item in config.get("online_items", [])
            if isinstance(item, dict)
        }
        self.online_add_combo.blockSignals(True)
        self.online_add_combo.clear()
        for key in ordered_keys:
            if key not in existing_providers:
                self.online_add_combo.addItem(labels.get(key, key), key)
        if cur:
            idx = self.online_add_combo.findData(cur)
            if idx >= 0:
                self.online_add_combo.setCurrentIndex(idx)
        self.online_add_combo.blockSignals(False)

    def _populate_ai_add_combo(self) -> None:
        if not hasattr(self, "ai_add_combo"):
            return
        from core.ai_corrector import AI_PROVIDERS

        cur = str(self.ai_add_combo.currentData() or "")
        lang = str(config.get("app_language", "uk")).lower()
        ru_order = ("openrouter", "ollama", "local_api", "deepseek", "zai", "gemini", "openai")
        default_order = ("gemini", "openrouter", "ollama", "local_api", "deepseek", "openai", "zai")
        order = ru_order if lang == "ru" else default_order
        keys = [k for k in order if k in AI_PROVIDERS]
        for k in AI_PROVIDERS.keys():
            if k not in keys:
                keys.append(k)
        ai_add_labels: Dict[str, str] = {
            "gemini": tr("ai.add.gemini", "Google Gemini API (~безкоштовно: Flash-Lite, є ліміти)"),
            "zai": (
                tr("ai.add.zai_ru", "Z.ai API — GLM (доступно в РФ)")
                if lang == "ru"
                else tr("ai.add.zai", "Z.ai API — GLM")
            ),
            "openrouter": tr("ai.add.openrouter", "OpenRouter API"),
            "ollama": tr("ai.add.ollama", "Ollama (локально, безкоштовно)"),
            "local_api": tr("ai.add.local_api", "Інший локальний сервер (LM Studio, llama.cpp)"),
            "deepseek": (
                tr("ai.add.deepseek_ru", "DeepSeek API (платно, дуже дешево, доступно в РФ)")
                if lang == "ru"
                else tr("ai.add.deepseek", "DeepSeek API (платно, дуже дешево)")
            ),
            "openai": tr("ai.add.openai", "OpenAI API (тільки платно)"),
        }
        existing_providers = {
            str(item.get("provider", "")).strip()
            for item in config.get("ai_items", [])
            if isinstance(item, dict)
        }
        self.ai_add_combo.blockSignals(True)
        self.ai_add_combo.clear()
        for prov_key in keys:
            if prov_key in existing_providers:
                continue
            prov_title = ai_add_labels.get(prov_key, str(AI_PROVIDERS[prov_key]["title"]))
            self.ai_add_combo.addItem(prov_title, prov_key)
        if cur:
            idx = self.ai_add_combo.findData(cur)
            if idx >= 0:
                self.ai_add_combo.setCurrentIndex(idx)
        self.ai_add_combo.blockSignals(False)

    def _update_sidebar_filters_visibility(self, page_index: int) -> None:
        """
        Показує фільтри мови та статі лише на тих розділах, де вони реально впливають на вміст:
        - 0 («Голос та Озвучка»): мова + стать
        - 1 («Швидкі фрази»): лише мова (оновлює стандартні фрази й мову скидання)
        - 2..5 («Кнопки та Ввід», «Текст на екран», «Субтитри OBS», «Звук та Система»): приховані
        """
        if not hasattr(self, "_sb_filters_container"):
            return
        show_lang = page_index in (0, 1)
        show_gender = page_index == 0
        self._sb_filters_container.setVisible(show_lang or show_gender)
        self.sidebar_lang_combo.setVisible(show_lang)
        self.sidebar_gender_combo.setVisible(show_gender)
        if show_lang:
            if getattr(self, "_sidebar_compact", False):
                self.sidebar_lang_combo.setFixedWidth(38)
            elif show_gender:
                self.sidebar_lang_combo.setFixedWidth(54)
            else:
                self.sidebar_lang_combo.setMinimumWidth(0)
                self.sidebar_lang_combo.setMaximumWidth(16777215)

    def switch_page(self, index: int) -> None:
        self._ensure_page_built(index)
        self.pages.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._update_sidebar_filters_visibility(index)
        self._update_sidebar_compact_mode()
        if index != 0 and hasattr(self, "test_voice_reaction_controller"):
            self.test_voice_reaction_controller.close_picker()
        if index == 1 and hasattr(self, "history_list"):
            self._refresh_history_list()
        # При переході на вкладку «Звук та Система» (index == 5) автоматично оновлюємо список
        # аудіопристроїв, щоб підключені вже після запуску навушники одразу відображалися у списку.
        if index == 5 and hasattr(self, "primary_dev_combo"):
            self._populate_audio_devices(refresh_backend=True)

    def _reconnect_signal(self, signal: Any, attr_name: str, slot: Any) -> None:
        old_slot = getattr(self, attr_name, None)
        if old_slot is not None:
            try:
                signal.disconnect(old_slot)
            except (RuntimeError, TypeError):
                pass
        setattr(self, attr_name, slot)
        signal.connect(slot)

    @staticmethod
    def _safe_emit(signal: Any, *args: Any) -> None:
        """Безпечно викликає signal.emit() із фонових потоків (ігнорує видалений QObject при закритті вікна)."""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def _apply_native_win_icon(self) -> None:
        """Явно встановлює нативні Win32 ICON_SMALL/ICON_BIG із assets/icon.ico для панелі задач Windows."""
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.SendMessageW.restype = ctypes.c_ssize_t

            cached = getattr(self, "_native_win_icons", None)
            if cached is None:
                ico_path = _find_app_icon_path()
                if not ico_path:
                    return
                # IMAGE_ICON = 1, LR_LOADFROMFILE = 0x0010
                h_sm = user32.LoadImageW(None, ico_path, 1, 16, 16, 0x0010)
                h_lg = user32.LoadImageW(None, ico_path, 1, 48, 48, 0x0010) or user32.LoadImageW(None, ico_path, 1, 32, 32, 0x0010)
                cached = (h_sm, h_lg)
                self._native_win_icons = cached
            h_sm, h_lg = cached
            WM_SETICON = 0x0080
            if h_sm:
                user32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON, 0, h_sm)
            if h_lg:
                user32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON, 1, h_lg)
        except Exception:
            pass

    def _setup_tray(self) -> None:
        if not hasattr(self, "tray"):
            self.tray = QSystemTrayIcon(create_app_icon(), self)
            self.tray.activated.connect(self._on_tray_activated)
            self.tray.messageClicked.connect(self._on_tray_message_clicked)
        self._rebuild_tray_menu()
        self.tray.show()

    def _rebuild_tray_menu(self) -> None:
        if not hasattr(self, "tray"):
            return
        hk_toggle = str(config.get("hotkey_toggle_input", "Ctrl+Space"))
        self.tray.setToolTip(tr("ui_f_025", "SilentVoice — Озвучення тексту ({hk_toggle})", hk_toggle=hk_toggle))

        old_menu = getattr(self, "_tray_menu", None)
        menu = QMenu()
        menu.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        menu.setStyleSheet(
            "QMenu { background-color: #252A3B; color: #F8FAFC; border: 1px solid #3E4766; padding: 6px; }"
            "QMenu::item { padding: 7px 18px; border-radius: 6px; }"
            "QMenu::item:selected { background-color: #635BFF; }"
        )

        act_show = QAction(tr("ui_435", "Відкрити налаштування"), self)
        act_show.triggered.connect(self.restore_from_tray)
        menu.addAction(act_show)

        act_type = QAction(tr("ui_436", "⌨️ Почати писати на екрані"), self)
        act_type.triggered.connect(self._on_manual_toggle_typing)
        menu.addAction(act_type)

        act_repeat = QAction(tr("ui_437", "🔁 Повторити останню фразу"), self)
        act_repeat.triggered.connect(tts_manager.repeat_last)
        menu.addAction(act_repeat)

        act_stop = QAction(tr("ui_111", "⏹ Зупинити голос"), self)
        act_stop.triggered.connect(tts_manager.stop_current)
        menu.addAction(act_stop)

        menu.addSeparator()
        act_quit = QAction(tr("ui_438", "✕ Вийти з програми"), self)
        act_quit.triggered.connect(self.force_quit_app)
        menu.addAction(act_quit)

        self._tray_menu = menu
        if old_menu is not None:
            old_menu.deleteLater()

    def _show_tray_menu(self) -> None:
        menu = getattr(self, "_tray_menu", None)
        if menu is None:
            return
        menu.adjustSize()
        sz = menu.sizeHint()
        cur = QCursor.pos()
        screen = QGuiApplication.screenAt(cur) or QGuiApplication.primaryScreen()
        pos = cur
        if screen is not None:
            avail = screen.availableGeometry()
            mx = max(avail.left() + 4, min(cur.x(), avail.right() - sz.width() - 4))
            # Якщо клікнули по трею внизу/зверху біля панелі задач — показуємо меню в межах робочої області поверх панелі задач
            my = max(avail.top() + 4, min(cur.y() - sz.height(), avail.bottom() - sz.height() - 4))
            pos = QPoint(mx, my)
        menu.popup(pos)
        menu.raise_()
        menu.activateWindow()
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = wintypes.HWND(int(menu.winId()))
            ctypes.windll.user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_from_tray()
        elif reason == QSystemTrayIcon.ActivationReason.Context:
            self._show_tray_menu()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_sidebar_compact_mode()
        if not getattr(self, "_post_show_tasks_scheduled", False) and QApplication.platformName() != "offscreen":
            QTimer.singleShot(30, self._schedule_post_show_tasks)
        if not getattr(self, "_first_run_help_scheduled", False) and not bool(config.get("first_run_help_shown", False)):
            self._first_run_help_scheduled = True
            QTimer.singleShot(500, self._maybe_show_first_run_help)
        if not getattr(self, "_ffmpeg_startup_checked", False) and QApplication.platformName() != "offscreen":
            self._ffmpeg_startup_checked = True
            QTimer.singleShot(650, self._maybe_prompt_ffmpeg_on_startup)
        if QApplication.platformName() != "offscreen":
            self._schedule_flush_deferred_dialogs(delay_ms=250)

    def _maybe_prompt_ffmpeg_on_startup(self) -> None:
        if is_ffmpeg_installed() or not self.isVisible():
            return
        prim_eng = str(config.get("active_engine", "") or "").strip()
        prim_voice = str(config.get("active_voice", "") or "").strip()
        if prim_eng:
            dsp = get_engine_dsp_settings(prim_eng, prim_voice)
            if bool(dsp.get("speed_enabled", False)) or bool(dsp.get("pitch_enabled", False)):
                self._maybe_prompt_ffmpeg_install(prim_eng, prim_voice, from_voice_switch=True)
                return
        fb_eng = str(config.get("fallback_engine", "") or "").strip()
        fb_voice = str(config.get("fallback_voice", "") or "").strip()
        if fb_eng:
            fb_dsp = get_engine_dsp_settings(fb_eng, fb_voice)
            if bool(fb_dsp.get("speed_enabled", False)) or bool(fb_dsp.get("pitch_enabled", False)):
                self._maybe_prompt_ffmpeg_install(fb_eng, fb_voice, from_voice_switch=True)

    def _maybe_prompt_ffmpeg_install(self, engine_id: str, voice_id: str = "", *, from_voice_switch: bool = False) -> None:
        if is_ffmpeg_installed() or tts_manager.is_downloading(FFMPEG_ENGINE_ID) or self._ffmpeg_prompt_open:
            return
        raw_eng = str(engine_id or "").split("::", 1)[-1].strip()
        if not raw_eng:
            return
        dsp = get_engine_dsp_settings(raw_eng, voice_id)
        if not (bool(dsp.get("speed_enabled", False)) or bool(dsp.get("pitch_enabled", False))):
            return
        switch_key = (raw_eng, str(voice_id or "").strip())
        if from_voice_switch and switch_key == self._ffmpeg_last_declined_voice:
            return

        self._ffmpeg_prompt_open = True
        try:
            dlg = FFmpegInstallDialog(self, voice_is_custom=str(voice_id or "").endswith("::custom"))
            res = dlg.exec()
            if res != FFmpegInstallDialog.DialogCode.Accepted and from_voice_switch:
                self._ffmpeg_last_declined_voice = switch_key
            elif res == FFmpegInstallDialog.DialogCode.Accepted:
                self._ffmpeg_last_declined_voice = None
        finally:
            self._ffmpeg_prompt_open = False

    def _maybe_show_first_run_help(self) -> None:
        """Показує підказку «Як працює ця програма?» при першому відкритті вікна."""
        if bool(config.get("first_run_help_shown", False)):
            return
        if not self.isVisible() or self.isMinimized():
            self._first_run_help_scheduled = False
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.repaint()
        QApplication.processEvents()
        config.set("first_run_help_shown", True)
        btn = getattr(self, "_sb_brand_help_btn", None)
        if btn is not None:
            btn.show_help()

    def restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._apply_window_capture_protection()
        self._apply_native_win_icon()
        if QApplication.platformName() != "offscreen":
            self._schedule_flush_deferred_dialogs(delay_ms=250)

    def _on_tray_message_clicked(self) -> None:
        """При натисканні на Windows-сповіщення у треї відкриває програму й показує очікуюче вікно помилки (якщо є)."""
        self.restore_from_tray()
        if QApplication.platformName() == "offscreen":
            self._flush_deferred_startup_dialogs()
        else:
            self._schedule_flush_deferred_dialogs(delay_ms=80)

    def _schedule_flush_deferred_dialogs(self, delay_ms: int = 250) -> None:
        if getattr(self, "_flush_deferred_scheduled", False):
            return
        self._flush_deferred_scheduled = True
        QTimer.singleShot(delay_ms, self._flush_deferred_startup_dialogs)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event is not None and event.type() == QEvent.Type.ActivationChange:
            try:
                is_active_visible = self.isVisible() and not self.isMinimized() and self.isActiveWindow()
            except Exception:
                is_active_visible = False
            if is_active_visible and (
                getattr(self, "_pending_error_popup", None) is not None
                or getattr(self, "_pending_crash_report_args", None) is not None
                or getattr(self, "_pending_startup_update", None) is not None
            ):
                if QApplication.platformName() != "offscreen":
                    self._schedule_flush_deferred_dialogs(delay_ms=80)

    def _is_foreground_for_popups(self) -> bool:
        """Повертає True лише коли головне вікно (або його дочірній діалог) активне, не в треї та не перекрите іншою грою/програмою."""
        try:
            if not self.isVisible() or self.isMinimized():
                return False
            active_win = QApplication.activeWindow()
        except Exception:
            return False
        if active_win is None:
            return False
        non_modal_overlays = (
            getattr(self, "overlay", None),
            getattr(self, "fallback_window", None),
            getattr(self, "ocr_window", None),
        )
        if active_win in non_modal_overlays:
            return False
        return True

    def schedule_deferred_crash_report(
        self,
        report_info: Dict[str, Any],
        *,
        data_dir: Any,
        crash_log_path: Any,
        logs_dir: Any,
        app_version: str,
        repo_url: str,
    ) -> None:
        """Відкладає показ звіту про збій, доки програма згорнута в трей, до першого відкриття вікна."""
        self._pending_crash_report_args = {
            "report_info": report_info,
            "data_dir": data_dir,
            "crash_log_path": crash_log_path,
            "logs_dir": logs_dir,
            "app_version": app_version,
            "repo_url": repo_url,
        }

    def _flush_deferred_startup_dialogs(self) -> None:
        """Показує відкладені стартові діалоги (краш-репорт / помилку / оновлення), коли головне вікно стало видимим."""
        self._flush_deferred_scheduled = False
        try:
            if not self.isVisible() or self.isMinimized():
                return
        except Exception:
            return
        crash_args = getattr(self, "_pending_crash_report_args", None)
        if isinstance(crash_args, dict):
            self._pending_crash_report_args = None
            try:
                from ui.dialogs import CrashReportDialog

                CrashReportDialog(**crash_args, parent=self).exec()
            except Exception:
                pass
        pending_err = getattr(self, "_pending_error_popup", None)
        if isinstance(pending_err, tuple) and len(pending_err) == 2 and not getattr(self, "_error_popup_open", False):
            try:
                still_vis_err = self.isVisible() and not self.isMinimized()
            except Exception:
                still_vis_err = False
            if still_vis_err:
                err_title, err_msg = pending_err
                self._pending_error_popup = None
                from ui.dialogs import ErrorPopupDialog

                self._error_popup_open = True
                try:
                    ErrorPopupDialog(err_msg, err_title, self).exec()
                finally:
                    self._error_popup_open = False
        pending_rel = getattr(self, "_pending_startup_update", None)
        if pending_rel is not None:
            try:
                still_visible = self.isVisible() and not self.isMinimized()
            except Exception:
                still_visible = False
            if still_visible:
                self._pending_startup_update = None
                self._open_update_dialog(initial_release=pending_rel)

    def notify_error_or_defer(
        self,
        err_msg: str,
        title: Optional[str] = None,
        *,
        allow_toast: bool = True,
    ) -> None:
        """Показує вікно помилки одразу (якщо програма активна на передньому плані) або відкладає до відкриття й надсилає неінвазивний Windows-тост у трей (якщо користувач не в грі/повноекранному режимі)."""
        clean_err = str(err_msg or "").strip() or tr(
            "tts.err.unknown",
            "Невідома помилка озвучення (порожнє повідомлення від рушія).",
        )
        clean_title = str(title or "").strip() or tr("ui_441", "Помилка")
        if self._is_foreground_for_popups():
            self._pending_error_popup = None
            if not getattr(self, "_error_popup_open", False):
                from ui.dialogs import ErrorPopupDialog

                self._error_popup_open = True
                try:
                    ErrorPopupDialog(clean_err, clean_title, self).exec()
                finally:
                    self._error_popup_open = False
            return

        self._pending_error_popup = (clean_title, clean_err)
        tray_obj = getattr(self, "tray", None)
        if allow_toast and tray_obj is not None and tray_obj.isVisible():
            from core.win_api import is_foreground_game_or_fullscreen

            if not is_foreground_game_or_fullscreen():
                now = time.monotonic()
                last_ts = float(getattr(self, "_last_error_toast_ts", 0.0) or 0.0)
                if last_ts <= 0.0 or (now - last_ts) >= 15.0:
                    self._last_error_toast_ts = now
                    self._tray_toast_kind = "error"
                    tray_obj.showMessage(
                        f"SilentVoice — {clean_title}",
                        clean_err[:180],
                        QSystemTrayIcon.MessageIcon.Warning,
                        5000,
                    )

    def _save_main_window_geometry(self) -> None:
        geom = self.normalGeometry() if (self.isMinimized() or self.isMaximized()) else self.geometry()
        config.update({
            "main_window_width": 0,
            "main_window_height": 0,
            "main_window_x": int(geom.x()),
            "main_window_y": int(geom.y()),
        })

    def force_quit_app(self) -> None:
        if getattr(self, "_quit_in_progress", False):
            return
        self._quit_in_progress = True
        self._save_main_window_geometry()
        self._force_quit = True
        # Миттєво приховуємо всі вікна та іконку в треї, щоб програма не здавалася завислою під час зупинки движків
        if getattr(self, "_ocr_coordinator", None) is not None:
            try:
                self._ocr_coordinator.cancel_active()
            except Exception:
                pass
        for w_obj in (
            self,
            getattr(self, "overlay", None),
            getattr(self, "fallback_window", None),
            getattr(self, "ocr_window", None),
            getattr(self, "tray", None),
        ):
            if w_obj is not None:
                try:
                    w_obj.hide()
                except Exception:
                    pass
        app = QApplication.instance()
        if app is not None:
            try:
                app.processEvents()
            except Exception:
                pass
        release_lock = app.property("_release_instance_lock") if app is not None else None
        if callable(release_lock):
            try:
                release_lock()
            except Exception:
                pass
        if app is not None:
            for prop_name in ("_ui_watchdog_timer", "_ui_watchdog"):
                wd_obj = app.property(prop_name)
                if wd_obj is not None:
                    try:
                        wd_obj.stop()
                    except Exception:
                        pass
            wd_data_dir = app.property("_data_dir_for_quit")
            if wd_data_dir:
                try:
                    from core.app_logger import clear_pending_freeze
                    clear_pending_freeze(Path(str(wd_data_dir)))
                except Exception:
                    pass
        for t_attr in ("_ollama_install_check_timer", "_lang_net_retry_timer", "_ov_preview_timer"):
            t_obj = getattr(self, t_attr, None)
            if t_obj is not None:
                try:
                    t_obj.stop()
                except Exception:
                    pass
        try:
            tts_manager.shutdown()
        except Exception:
            pass
        try:
            from core.llama_tts import shutdown_llama_tts
            shutdown_llama_tts()
        except Exception:
            pass
        from core.local_llm import stop_managed_llama_server, unload_saved_local_models

        stop_managed_llama_server()
        _unload_items = list(config.get("ai_items", []))
        _unload_t = threading.Thread(
            target=unload_saved_local_models,
            args=(_unload_items,),
            daemon=True,
            name="LocalLLMUnload",
        )
        _unload_t.start()
        _unload_t.join(timeout=2.0)
        self.keyboard_hook.stop()
        if getattr(self, "_vban_health_monitor", None) is not None:
            self._vban_health_monitor.shutdown()
        if "core.twitch_chat" in sys.modules:
            try:
                from core.twitch_chat import twitch_chat
                twitch_chat.shutdown()
            except Exception:
                pass
        audio_router.shutdown()
        try:
            tts_manager.flush_audio_cache()
        except Exception:
            pass
        obs_server.stop()
        close_registered_non_modal_dialogs(self)
        obs_anim_dlg = getattr(self, "_obs_anim_dlg", None)
        if obs_anim_dlg is not None:
            try:
                obs_anim_dlg.close()
            except Exception:
                pass
        for egg_dlg in list((getattr(self, "_easter_egg_dialogs", None) or {}).values()):
            try:
                egg_dlg.close()
            except Exception:
                pass
        self.overlay.close()
        self.fallback_window.close()
        if hasattr(self, "ocr_window"):
            self.ocr_window.close()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        self._save_main_window_geometry()
        if not self._force_quit and config.get("minimize_to_tray_on_close", True):
            event.ignore()
            close_registered_non_modal_dialogs(self)
            obs_anim_dlg = getattr(self, "_obs_anim_dlg", None)
            if obs_anim_dlg is not None:
                try:
                    obs_anim_dlg.close()
                except Exception:
                    pass
            self.hide()
            self._tray_toast_kind = "minimize_info"
            self.tray.showMessage(
                tr("ui_439", "SilentVoice продовжує працювати"),
                tr("ui_f_021", "Натисніть {hk} у будь-який момент, щоб написати та озвучити текст.", hk=config.get('hotkey_toggle_input', 'Ctrl+Space')),
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
            return
        self.force_quit_app()
        super().closeEvent(event)

    def _connect_signals(self) -> None:
        self.keyboard_hook.typing_mode_changed.connect(self._on_typing_mode_changed)
        self.keyboard_hook.typing_text_changed.connect(self._on_typing_text_changed)
        self.keyboard_hook.send_triggered.connect(self._on_hook_send_triggered)
        self.keyboard_hook.cancel_triggered.connect(self._on_hook_cancel_triggered)
        self.keyboard_hook.stop_tts_triggered.connect(tts_manager.stop_current)
        self.keyboard_hook.repeat_last_triggered.connect(tts_manager.repeat_last)
        self.keyboard_hook.stop_chat_tts_triggered.connect(tts_manager.stop_chat_tts)
        self.keyboard_hook.toggle_chat_tts_triggered.connect(self._on_toggle_chat_tts_hotkey)
        self.keyboard_hook.toggle_game_mode_triggered.connect(self._on_toggle_game_mode_hotkey)
        self.keyboard_hook.read_selection_triggered.connect(self._on_read_selection_hotkey)
        self.selection_reader_captured.connect(self._on_selection_reader_captured)
        self.keyboard_hook.ocr_screen_triggered.connect(self._on_ocr_screen_hotkey)
        self.ocr_install_progress.connect(self._on_ocr_install_progress)
        self.ocr_install_finished.connect(self._on_ocr_install_finished)
        self.ocr_recognition_finished.connect(self._on_ocr_recognition_finished)
        self.keyboard_hook.slash_selection_changed.connect(self.overlay.set_tag_hint_selected_index)
        self.keyboard_hook.reaction_hotkey_triggered.connect(self._on_reaction_hotkey_triggered)
        self.keyboard_hook.quick_phrase_triggered.connect(self._trigger_quick_phrase_hotkey)
        self.keyboard_hook.voice_preset_triggered.connect(self._on_voice_preset_hotkey_triggered)

        self.overlay.position_changed.connect(self._on_overlay_dragged)
        self.overlay.move_mode_changed.connect(self._on_overlay_move_mode_changed)
        self.overlay.tag_picker_chosen.connect(self.keyboard_hook.insert_slash_tag)
        self.overlay.tag_picker_selection_changed.connect(self.keyboard_hook.set_slash_selected_index)
        self.overlay.tag_picker_hwnd_changed.connect(self.keyboard_hook.set_tag_picker_hwnd)

        self.fallback_window.text_submitted.connect(self._on_fallback_submitted)
        self.fallback_window.cancelled.connect(self._on_fallback_cancelled)
        self.fallback_window.open_state_changed.connect(self._on_fallback_open_state_changed)
        self.fallback_window.position_changed.connect(self._on_overlay_dragged)
        self.fallback_window.stop_requested.connect(tts_manager.stop_current)
        self.fallback_window.repeat_requested.connect(tts_manager.repeat_last)
        self.fallback_window.live_text_changed.connect(obs_server.broadcast_live_typing)
        self.fallback_window.input_edit.textChanged.connect(lambda _t: self._arm_input_inactivity_timer())

        self.ocr_window.text_submitted.connect(self._on_ocr_dialog_speak_requested)
        self.ocr_window.stop_requested.connect(self._on_ocr_stop_requested)
        self.ocr_window.repeat_requested.connect(self._on_ocr_repeat_requested)

        self._input_inactivity_timer = QTimer(self)
        self._input_inactivity_timer.setSingleShot(True)
        self._input_inactivity_timer.timeout.connect(self._on_input_inactivity_timeout)

        tts_manager.speech_started.connect(self._on_speech_started)
        tts_manager.history_updated.connect(self._refresh_history_list)
        self.twitch_chat_event_received.connect(self._on_twitch_chat_message)
        self.twitch_moderation_received.connect(self._on_twitch_moderation)
        tts_manager.status_changed.connect(self._on_tts_status_changed)
        tts_manager.error_occurred.connect(self._on_tts_error)
        tts_manager.download_progress.connect(self._on_model_download_progress)
        tts_manager.download_failed.connect(self._on_model_download_failed)
        tts_manager.download_cancelled.connect(self._on_model_download_cancelled)
        tts_manager.model_status_changed.connect(self._on_model_status_changed)

        obs_server.server_status_changed.connect(self._on_obs_server_status)
        obs_server.preview_settings_saved.connect(self._on_obs_preview_settings_saved)
        obs_server.external_speak_requested.connect(self._trigger_speak)
        obs_server.external_toggle_input_requested.connect(self._on_manual_toggle_typing)
        obs_server.external_stop_requested.connect(tts_manager.stop_current)
        obs_server.external_repeat_requested.connect(tts_manager.repeat_last)
        obs_server.external_quick_phrase_requested.connect(self._on_external_quick_index)

    def _connect_twitch_chat_bridge(self) -> None:
        if getattr(self, "_twitch_bridge_connected", False) or getattr(self, "_quit_in_progress", False):
            return
        self._twitch_bridge_connected = True
        from core.twitch_chat import twitch_chat

        tts_manager.phrase_spoken.connect(twitch_chat.send_message)
        twitch_chat.set_chat_message_callback(lambda msg: self.twitch_chat_event_received.emit(msg))
        twitch_chat.set_moderation_callback(lambda ev, u, mid: self.twitch_moderation_received.emit(ev, u, mid))

    def _on_tts_status_changed(self, s: str) -> None:
        text = str(s or "").strip()
        done_prefix = tr("tts.status.done_ms", "Готово ({ms} мс)", ms=0).split("(")[0].strip()
        done_rec = tr("tts.status.done_rec", "Готово (із запису)")
        done_plain = tr("tts.status.done", "Готово")
        is_done_summary = (
            (bool(done_prefix) and text.startswith(f"{done_prefix} ("))
            or text == done_rec
            or text == done_plain
        )
        if is_done_summary:
            if hasattr(self, "live_done_label"):
                self.live_done_label.setText(text)
                self.live_done_label.setVisible(bool(text) and not getattr(self, "_sidebar_compact", False))
                self._sync_sidebar_minimum_height(bool(getattr(self, "_sidebar_compact", False)))
                self._update_sidebar_compact_mode()
            return
        if hasattr(self, "live_status_label"):
            self.live_status_label.setText(text)
            if not text.startswith("⚠️"):
                self.live_status_label.setToolTip("")
            if hasattr(self, "_sync_sidebar_minimum_height"):
                self._sync_sidebar_minimum_height(bool(getattr(self, "_sidebar_compact", False)))
            if hasattr(self, "_update_sidebar_compact_mode"):
                self._update_sidebar_compact_mode()

    def _update_typing_sidebar_btn(self, active: bool) -> None:
        self._typing_btn_active = bool(active)
        if not hasattr(self, "toggle_typing_sidebar_btn"):
            return
        compact = bool(getattr(self, "_sidebar_compact", False))
        icon_only = compact or (int(getattr(self, "_sidebar_short_level", 0)) >= 2)
        icon_px = 18 if compact else 16
        if active:
            if icon_only:
                apply_emoji_button_icon(self.toggle_typing_sidebar_btn, "🟢", icon_px)
            else:
                apply_emoji_button_icon(self.toggle_typing_sidebar_btn, tr("ui_440", "🟢 Завершити набір"), 15, split_leading=True)
            self.toggle_typing_sidebar_btn.setProperty("class", "successBtn")
        else:
            if icon_only:
                apply_emoji_button_icon(self.toggle_typing_sidebar_btn, "⌨️", icon_px)
            else:
                apply_emoji_button_icon(self.toggle_typing_sidebar_btn, tr("ui_109", "⌨️ Почати писати"), 15, split_leading=True)
            self.toggle_typing_sidebar_btn.setProperty("class", "primaryBtn")
        self.toggle_typing_sidebar_btn.style().unpolish(self.toggle_typing_sidebar_btn)
        self.toggle_typing_sidebar_btn.style().polish(self.toggle_typing_sidebar_btn)

    def _on_fallback_open_state_changed(self, is_open: bool) -> None:
        self._update_typing_sidebar_btn(is_open)
        if hasattr(self, "chk_continuous_chat"):
            self.chk_continuous_chat.blockSignals(True)
            self.chk_continuous_chat.setChecked(bool(config.get("continuous_chat_mode", False)))
            self.chk_continuous_chat.blockSignals(False)

    def _on_manual_toggle_typing(self) -> None:
        if self.keyboard_hook.uses_popup_window:
            if self.fallback_window.isVisible():
                audio_router.play_feedback_beep("cancel")
                self.fallback_window.close_and_restore_focus()
                self.keyboard_hook._is_typing = False
                self._update_typing_sidebar_btn(False)
            else:
                audio_router.play_feedback_beep("start")
                self.keyboard_hook._is_typing = True
                self.fallback_window.open_and_focus(continuous=bool(config.get("continuous_chat_mode", False)))
                self._update_typing_sidebar_btn(True)
        else:
            self.keyboard_hook.set_typing_mode(
                not self.keyboard_hook.is_typing,
                continuous=bool(config.get("continuous_chat_mode", False)),
            )

    def _current_input_text(self) -> str:
        if hasattr(self, "fallback_window") and self.fallback_window.isVisible():
            return str(self.fallback_window.input_edit.text() or "")
        return str(getattr(self.keyboard_hook, "_buffer", "") or "")

    def _arm_input_inactivity_timer(self) -> None:
        timer = getattr(self, "_input_inactivity_timer", None)
        if timer is None:
            return
        if not bool(config.get("auto_close_input_enabled", False)):
            timer.stop()
            return
        is_active = bool(
            getattr(self.keyboard_hook, "is_typing", False)
            or (hasattr(self, "fallback_window") and self.fallback_window.isVisible())
        )
        if not is_active:
            timer.stop()
            return
        # Працює лише коли нічого не написано або є щонайбільше 1 випадковий символ
        if len(self._current_input_text().strip()) > 1:
            timer.stop()
            return
        try:
            sec = max(5, min(300, int(config.get("auto_close_input_sec", 20) or 20)))
        except (TypeError, ValueError):
            sec = 20
        timer.start(sec * 1000)

    def _stop_input_inactivity_timer(self) -> None:
        timer = getattr(self, "_input_inactivity_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()

    def _on_input_inactivity_timeout(self) -> None:
        if not bool(config.get("auto_close_input_enabled", False)):
            return
        if len(self._current_input_text().strip()) > 1:
            return
        if hasattr(self, "fallback_window") and self.fallback_window.isVisible():
            self.fallback_window.close_and_restore_focus(save_draft=True)
            self._on_fallback_cancelled()
            return
        if getattr(self.keyboard_hook, "is_typing", False):
            self.keyboard_hook.set_typing_mode(False)

    def _on_typing_mode_changed(self, is_typing: bool, lang_code: str) -> None:
        if self.keyboard_hook.uses_popup_window:
            if is_typing:
                audio_router.play_feedback_beep("start")
                self.fallback_window.open_and_focus(continuous=self.keyboard_hook.is_continuous_active)
                self._update_typing_sidebar_btn(True)
                self._arm_input_inactivity_timer()
            else:
                self._stop_input_inactivity_timer()
                self.fallback_window.close_and_restore_focus()
                obs_server.broadcast_clear_live_typing()
                self._update_typing_sidebar_btn(False)
            return

        if is_typing:
            audio_router.play_feedback_beep("start")
            self.overlay.show_typing("", lang_code)
            self._update_typing_sidebar_btn(True)
            self._arm_input_inactivity_timer()
        else:
            self._stop_input_inactivity_timer()
            self.overlay.hide_overlay()
            obs_server.broadcast_clear_live_typing()
            self._update_typing_sidebar_btn(False)

    def _on_typing_text_changed(self, text: str, lang_code: str) -> None:
        self.overlay.show_typing(text, lang_code)
        obs_server.broadcast_live_typing(text)
        self._arm_input_inactivity_timer()

    def _on_hook_send_triggered(self, text: str) -> None:
        if self.keyboard_hook.is_typing:
            # У режимі постійного спілкування (діалогу) набір залишається активним!
            self.overlay.show_typing("", self.keyboard_hook.get_current_lang_code())
            self._update_typing_sidebar_btn(True)
            self._arm_input_inactivity_timer()
        else:
            self._stop_input_inactivity_timer()
            self.overlay.hide_overlay()
            self._update_typing_sidebar_btn(False)
        if bool(config.get("obs_show_live_typing", False)) and str(config.get("obs_live_typing_mode", "typing_and_enter")) == "typing_only":
            obs_server.broadcast_clear_live_typing()
        self._trigger_speak(text)

    def _on_hook_cancel_triggered(self) -> None:
        self._stop_input_inactivity_timer()
        audio_router.play_feedback_beep("cancel")
        self.overlay.hide_overlay()
        obs_server.broadcast_clear_live_typing()
        self._update_typing_sidebar_btn(False)

    def _on_fallback_submitted(self, text: str) -> None:
        still_open = self.fallback_window.isVisible()
        self.keyboard_hook._is_typing = still_open
        if still_open:
            self._arm_input_inactivity_timer()
        else:
            self._stop_input_inactivity_timer()
        self.overlay.hide_overlay()
        self._update_typing_sidebar_btn(still_open)
        if bool(config.get("obs_show_live_typing", False)) and str(config.get("obs_live_typing_mode", "typing_and_enter")) == "typing_only":
            obs_server.broadcast_clear_live_typing()
        self._trigger_speak(text)

    def _on_fallback_cancelled(self) -> None:
        self._stop_input_inactivity_timer()
        self.keyboard_hook._is_typing = False
        self.keyboard_hook._session_continuous = False
        self.overlay.hide_overlay()
        obs_server.broadcast_clear_live_typing()
        self._update_typing_sidebar_btn(False)
        audio_router.play_feedback_beep("cancel")

    def _trigger_speak(self, text: str) -> None:
        tts_manager.speak(text)
        self._refresh_history_list()

    def _trigger_quick_phrase_hotkey(self, text: str) -> None:
        tts_manager.speak_quick_text(text)
        self._refresh_history_list()

    def _on_speech_started(self, text: str, duration: float) -> None:
        # Під час самої озвучки (або тестування голосу) текст на екрані не показується
        if not self.keyboard_hook.is_typing and not self.overlay.is_move_mode:
            self.overlay.hide_overlay()

    def _on_tts_error(self, err_msg: str) -> None:
        clean_err = str(err_msg or "").strip() or tr(
            "tts.err.unknown",
            "Невідома помилка озвучення (порожнє повідомлення від рушія).",
        )
        print(f"[UI Error] {clean_err}", file=sys.stderr, flush=True)
        if hasattr(self, "live_status_label"):
            self.live_status_label.setText(f"⚠️ {clean_err[:55]}")
            self.live_status_label.setToolTip(clean_err)
            if hasattr(self, "_sync_sidebar_minimum_height"):
                self._sync_sidebar_minimum_height(bool(getattr(self, "_sidebar_compact", False)))
            if hasattr(self, "_update_sidebar_compact_mode"):
                self._update_sidebar_compact_mode()
        if hasattr(self, "chk_download_bypass"):
            self.chk_download_bypass.setChecked(bool(config.get("use_download_bypass", True)))
        self.notify_error_or_defer(clean_err, tr("ui_441", "Помилка"))

    def _on_external_quick_index(self, idx_1based: int) -> None:
        phrases = config.get("quick_phrases", [])
        if 1 <= idx_1based <= len(phrases):
            self._trigger_quick_phrase(phrases[idx_1based - 1])

    def _refresh_status_banners(self) -> None:
        hk_toggle = str(config.get("hotkey_toggle_input", "Ctrl+Space"))
        hk_send = str(config.get("hotkey_send", "Enter"))
        hk_cancel = str(config.get("hotkey_cancel", "Esc"))
        hk_stop = str(config.get("hotkey_stop_tts", "Alt+Shift+S"))

        self.sidebar_hk_label.setText(
            tr("ui_f_022", "Натисніть <b>{hk_toggle}</b>, введіть текст і натисніть <b>{hk_send}</b> (<b>{hk_cancel}</b> — відміна).", hk_toggle=hk_toggle, hk_send=hk_send, hk_cancel=hk_cancel)
        )
        self._update_sidebar_compact_mode()
        if hasattr(self, "toggle_typing_sidebar_btn"):
            self.toggle_typing_sidebar_btn.setToolTip(
                tr("ui_f_023", "Вмикає режим набору тексту прямо поверх екрана ({hk_toggle}).\nНадрукуйте фразу на клавіатурі та натисніть {hk_send}, щоб озвучити її.", hk_toggle=hk_toggle, hk_send=hk_send)
            )
        if hasattr(self, "stop_sound_btn"):
            self.stop_sound_btn.setToolTip(
                tr("ui_f_024", "Зупиняє поточну фразу ({hk_stop}). Три швидкі натискання підряд очищають усю чергу.", hk_stop=hk_stop)
            )
        if hasattr(self, "tray"):
            self.tray.setToolTip(tr("ui_f_025", "SilentVoice — Озвучення тексту ({hk_toggle})", hk_toggle=hk_toggle))
        if hasattr(self, "selection_reader_audio_note"):
            self.selection_reader_audio_note.setText(
                tr(
                    "reader.audio_note",
                    "Озвучення йде у ваші звичайні аудіоканали без AI-коректора, субтитрів OBS і чату Twitch. Поточне читання можна зупинити клавішею зупинки голосу ({hk_stop}).",
                    hk_stop=hk_stop,
                )
            )

    def _open_donate_dialog(self) -> None:
        from ui.dialogs import DonateDialog

        DonateDialog(self).exec()
