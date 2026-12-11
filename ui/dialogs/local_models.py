"""ui/dialogs/local_models.py — Частина модульної системи діалогів SilentVoice TTS."""

from __future__ import annotations

import copy
import random
import shutil
import socket
import sys
import threading
import time
import traceback
import weakref
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.ai_corrector import (
    AI_PROVIDERS,
    _call_ai_item,
    fetch_ai_provider_models,
    get_ai_item_title,
    get_default_ai_prompt,
    get_effective_ai_prompt,
    get_last_ai_edit_result,
)
from core.config import BASE_DIR, BUNDLE_DIR, PHRASES_AUDIO_DIR, config
from core.local_llm import (
    LLAMA_MODEL_DIR,
    download_recommended_gguf,
    download_recommended_lmstudio_model,
    find_local_gguf_model,
    get_preferred_gguf_browse_dir,
    is_lmstudio_installed,
    list_lmstudio_models,
    prune_ollama_when_local_model_active,
    start_llama_cpp_server,
    start_lmstudio_model,
)
from core.i18n import (
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
    translate_locale_file,
    translate_ui_prompt_texts,
)
from core.omnivoice_tts import CLONE_GUIDE_SAMPLE_TEXTS
from core.tts_manager import (
    FFMPEG_ENGINE_ID,
    get_clone_demo_samples,
    get_samples_for_engine,
    is_ffmpeg_installed,
    is_network_or_download_error,
    remove_custom_clone_sample,
    translate_error_message,
    tts_manager,
)
from core.win_api import KeyboardHookManager
from .common import (
    DIALOG_STYLESHEET,
    apply_emoji_button_icon,
    get_check_svg_qss_url,
    center_dialog_on_screen,
    _resolve_widget_screen,
    clamp_combo_popup_to_screen,
    _DialogCenterEventFilter,
    install_global_dialog_centering,
    CollapsibleHeaderButton,
    WrappingCheckBox,
    WrappingRowLayout,
    _find_scroll_area_and_content,
    _polish_widget_tree,
    _activate_layout_tree,
    _measure_widget_height_for_width,
    _CollapsibleClipHost,
    _ensure_collapsible_clip_host,
    sync_collapsible_parent_layout,
    _sync_collapsible_scroll_layout,
    toggle_collapsible_widget,
    InfoPopupDialog,
    LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog,
    HelpButton,
    DialogComboBox,
    ElidedLabel,
    _SecretField,
    _SettingsComboBox,
    _ACTIVE_BG_BRIDGES,
    _AsyncTaskBridge,
    run_in_background,
    _create_secret_input_row,
    _render_qr_pixmap,
    confirm_external_url,
    confirm_and_open_external_url,
    make_label_selectable,
    _dlg_ns,
)
from .ai_and_guides import AICorrectorTestDialog


class LocalModelsDialog(QDialog):
    """Просте підключення моделей через LM Studio, llama.cpp або локальний API."""

    models_fetched = Signal(object, str, str)
    lmstudio_models_fetched = Signal(object, str)
    managed_backend_finished = Signal(str, str, object, str)
    recommended_download_finished = Signal(str, str, str)
    operation_status = Signal(str)
    BACKENDS = (
        ("LM Studio", "lmstudio"),
        ("llama.cpp (.gguf)", "llama_cpp"),
        ("Other local API", "other"),
    )
    RECOMMENDED_MODELS = {
        "qwen25_3b": {
            "lms_repo": "lmstudio-community/Qwen2.5-3B-Instruct-GGUF",
            "filename": "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
            "url": "https://huggingface.co/lmstudio-community/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        },
        "gemma3_4b": {
            "lms_repo": "lmstudio-community/gemma-3-4b-it-GGUF",
            "filename": "gemma-3-4b-it-Q4_K_M.gguf",
            "url": "https://huggingface.co/lmstudio-community/gemma-3-4b-it-GGUF/resolve/main/gemma-3-4b-it-Q4_K_M.gguf",
        },
        "qwen35_4b": {
            "lms_repo": "lmstudio-community/Qwen3.5-4B-GGUF",
            "filename": "Qwen3.5-4B-Q4_K_M.gguf",
            "url": "https://huggingface.co/lmstudio-community/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf",
        },
        "qwen35_9b": {
            "lms_repo": "lmstudio-community/Qwen3.5-9B-GGUF",
            "filename": "Qwen3.5-9B-Q4_K_M.gguf",
            "url": "https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/resolve/main/Qwen3.5-9B-Q4_K_M.gguf",
        },
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ui_local_models_title", "Інші локальні моделі"))
        self.setStyleSheet(DIALOG_STYLESHEET)
        self.available_models: List[str] = []
        self.selected_model = ""
        self.server_url = ""
        self.api_key = ""
        self.use_as_primary = True
        self.backend_title = ""
        self.managed_backend = ""
        self.model_path = ""
        self._request_url = ""
        self._preferred_lms_model_key = ""
        self._lms_installed_models: List[Dict[str, str]] = []
        self._recommended_download_cancel = threading.Event()
        self._lms_install_check_timer = QTimer(self)
        self._lms_install_check_timer.setInterval(2500)
        self._lms_install_check_timer.timeout.connect(self._poll_lmstudio_install)
        self.models_fetched.connect(self._on_models_fetched)
        self.lmstudio_models_fetched.connect(self._on_lmstudio_models_fetched)
        self.managed_backend_finished.connect(self._on_managed_backend_finished)
        self.recommended_download_finished.connect(self._on_recommended_download_finished)
        tts_manager.download_progress.connect(self._on_local_runtime_download_progress)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(8)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        title = QLabel(tr("ui_local_models_heading", "Підключіть модель із локальної програми"))
        title.setObjectName("dialogTitle")
        root.addWidget(title)

        form = QFormLayout()
        form.setSpacing(6)
        self.backend_combo = DialogComboBox()
        for name, backend_key in self.BACKENDS:
            if backend_key == "llama_cpp":
                name = tr("ui_local_models_llama", "llama.cpp (.gguf)")
            elif backend_key == "other":
                name = tr("ui_local_models_other_address", "Other local API server")
            self.backend_combo.addItem(name, backend_key)
        form.addRow(tr("ui_local_models_backend", "Оберіть програму:"), self.backend_combo)

        self.address_label = QLabel(tr("ui_local_models_address", "Адреса сервера:"))
        self.address_edit = QLineEdit("http://localhost:8080/v1")
        self.address_edit.setPlaceholderText("http://localhost:8080/v1")
        self.address_edit.setVisible(False)
        self.address_edit.setEnabled(False)
        self.address_label.setVisible(False)
        form.addRow(self.address_label, self.address_edit)

        root.addLayout(form)

        self.model_file_row = QWidget()
        file_row = QHBoxLayout(self.model_file_row)
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.setSpacing(6)
        self.model_file_edit = QLineEdit()
        self.model_file_edit.setReadOnly(True)
        self.model_file_edit.setPlaceholderText(tr("ui_local_models_gguf_hint", "Choose a GGUF model file"))
        file_row.addWidget(self.model_file_edit, 1)
        self.choose_file_button = QPushButton(tr("ui_local_models_choose_gguf", "Choose GGUF file…"))
        self.choose_file_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose_file_button.clicked.connect(self._choose_gguf_file)
        file_row.addWidget(self.choose_file_button)
        self.model_file_row.setVisible(False)

        self.recommended_section = QWidget()
        recommended_layout = QVBoxLayout(self.recommended_section)
        recommended_layout.setContentsMargins(0, 0, 0, 0)
        recommended_layout.setSpacing(4)
        self.recommended_title = QLabel(tr("ui_local_models_recommended", "Рекомендовані моделі для старту"))
        self.recommended_title.setStyleSheet("color: #CBD5E1; font-size: 13px; font-weight: 600;")
        recommended_layout.addWidget(self.recommended_title)
        recommended_row = QHBoxLayout()
        recommended_row.setSpacing(6)
        self.recommended_model_combo = DialogComboBox()
        self.recommended_model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recommended_model_combo.setMinimumContentsLength(16)
        self.recommended_model_combo.addItem(
            tr("ui_local_models_model_gemma3_4b", "Gemma 3 4B — рекомендована основна модель"),
            "gemma3_4b",
        )
        self.recommended_model_combo.addItem(
            tr("ui_local_models_model_qwen25_3b", "Qwen2.5 3B Instruct — швидка текстова модель (~1,9 ГБ)"),
            "qwen25_3b",
        )
        self.recommended_model_combo.addItem(
            tr("ui_local_models_model_qwen35_4b", "Qwen3.5 4B — багатомовна модель (~2,7 ГБ)"),
            "qwen35_4b",
        )
        self.recommended_model_combo.addItem(
            tr("ui_local_models_model_qwen35_9b", "Qwen3.5 9B — вища якість (~5,6 ГБ; від 8 ГБ вільної RAM)"),
            "qwen35_9b",
        )
        recommended_row.addWidget(self.recommended_model_combo, 1)
        self.download_model_button = QPushButton(tr("ui_local_models_download_gguf", "⬇ Завантажити модель"))
        self.download_model_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_model_button.clicked.connect(self._download_recommended_model)
        recommended_row.addWidget(self.download_model_button)
        self.cancel_model_download_button = QPushButton(tr("tts.dl.cancel_btn", "✕ Скасувати"))
        self.cancel_model_download_button.setProperty("class", "dangerBtn")
        self.cancel_model_download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_model_download_button.setVisible(False)
        self.cancel_model_download_button.clicked.connect(
            lambda checked=False: self._recommended_download_cancel.set()
        )
        recommended_row.addWidget(self.cancel_model_download_button)
        self.browse_models_button = QPushButton()
        self.browse_models_button.setFixedSize(34, 34)
        self.browse_models_button.setStyleSheet("QPushButton { padding: 0px; }")
        apply_emoji_button_icon(self.browse_models_button, "🌐", 17)
        self.browse_models_button.setToolTip(tr("ui_local_models_browse_lms", "Відкрити каталог моделей"))
        self.browse_models_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_models_button.clicked.connect(self._open_model_catalog)
        recommended_row.addWidget(self.browse_models_button)
        recommended_layout.addLayout(recommended_row)
        root.addWidget(self.recommended_section)
        root.addWidget(self.model_file_row)

        self.key_checkbox = QCheckBox(
            tr("ui_local_models_key", "Сервер просить ключ доступу")
        )
        self.key_checkbox.setVisible(False)
        root.addWidget(self.key_checkbox)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText(tr("ui_local_models_key_ph", "Вставте ключ доступу, якщо сервер його вимагає"))
        self.key_edit.setVisible(False)
        root.addWidget(self.key_edit)
        self.key_checkbox.toggled.connect(self.key_edit.setVisible)

        self.install_button = QPushButton(tr("ui_local_models_install", "⬇ Download LM Studio"))
        self.install_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_button.clicked.connect(self._open_backend_download)
        root.addWidget(self.install_button)

        self.available_models_title = QLabel(tr("ui_local_models_installed_title", "Встановлені моделі для запуску"))
        self.available_models_title.setStyleSheet("color: #CBD5E1; font-size: 13px; font-weight: 600;")
        root.addWidget(self.available_models_title)

        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self.model_combo = DialogComboBox()
        self.model_combo.setMinimumWidth(180)
        model_row.addWidget(self.model_combo, 1)
        self.detect_button = QPushButton(tr("ui_local_models_detect_compact", "🔎 Знайти"))
        self.detect_button.setToolTip(tr("ui_local_models_detect", "🔎 Find models in LM Studio"))
        self.detect_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.detect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.detect_button.clicked.connect(self._discover_lmstudio_models)
        model_row.addWidget(self.detect_button)
        self.refresh_button = QPushButton(tr("ui_local_models_refresh", "▶ Start and connect"))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(self._start_or_refresh)
        model_row.addWidget(self.refresh_button)
        root.addLayout(model_row)

        self.status_label = QLabel(tr("ui_local_models_ready", "Оберіть програму й натисніть «Знайти моделі»."))
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #94A3B8; font-size: 12px;")
        make_label_selectable(self.status_label)
        root.addWidget(self.status_label)
        self.operation_status.connect(self.status_label.setText)

        self.operation_progress = QProgressBar()
        self.operation_progress.setRange(0, 0)
        self.operation_progress.setTextVisible(True)
        self.operation_progress.setFormat("%p%")
        self.operation_progress.setFixedHeight(16)
        self.operation_progress.setVisible(False)
        root.addWidget(self.operation_progress)

        self.primary_checkbox = QCheckBox(
            tr("ui_local_models_primary", "Використовувати вибрану модель як основну для AI-коректора")
        )
        self.primary_checkbox.setChecked(True)
        root.addWidget(self.primary_checkbox)
        root.addStretch(1)

        buttons = QHBoxLayout()
        self.test_selected_button = QPushButton(tr("ai.test.open", "Перевірити"))
        self.test_selected_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_selected_button.setVisible(False)
        self.test_selected_button.clicked.connect(self._test_selected_model)
        buttons.addWidget(self.test_selected_button)
        buttons.addStretch(1)
        cancel_button = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(cancel_button)
        self.use_button = QPushButton(tr("ui_local_models_use", "Підключити модель"))
        self.use_button.setObjectName("primaryBtn")
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._accept_model)
        cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.use_button.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.addWidget(self.use_button)
        outer.addLayout(buttons)

        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.recommended_model_combo.currentIndexChanged.connect(self._on_recommended_model_changed)
        self._on_backend_changed(self.backend_combo.currentIndex())
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            available_width = max(320, available.width() - 32)
            minimum_width = min(540, available_width)
            self.setMinimumWidth(minimum_width)
            self.setMaximumWidth(available_width)
            self.setMaximumHeight(max(320, available.height() - 32))
            self.resize(min(700, max(minimum_width, self.sizeHint().width()), available_width),
                        min(560, max(320, self.sizeHint().height()), available.height() - 32))

    def _on_backend_changed(self, index: int) -> None:
        backend = str(self.backend_combo.itemData(index) or "lmstudio")
        is_lms = backend == "lmstudio"
        is_llama = backend == "llama_cpp"
        is_other = backend == "other"
        lms_installed = _dlg_ns().is_lmstudio_installed() if is_lms else False
        self.address_edit.setVisible(is_other)
        self.address_edit.setEnabled(is_other)
        self.address_label.setVisible(is_other)
        self.key_checkbox.setVisible(is_other)
        self.key_edit.setVisible(is_other and self.key_checkbox.isChecked())
        self.model_file_row.setVisible(is_llama)
        self.install_button.setVisible(is_lms and not lms_installed)
        self.detect_button.setVisible(is_lms and lms_installed)
        self.recommended_section.setVisible((is_lms and lms_installed) or is_llama)
        show_model_combo = (is_lms and lms_installed) or is_other
        self.available_models_title.setText(
            tr("ui_local_models_installed_title", "Встановлені моделі для запуску")
            if is_lms else tr("ui_local_models_server_title", "Доступні моделі на сервері")
        )
        self.available_models_title.setVisible(show_model_combo)
        self.model_combo.setVisible(show_model_combo)
        self.refresh_button.setVisible((is_lms and lms_installed) or is_llama or is_other)
        self.install_button.setText(tr("ui_local_models_install", "⬇ Download LM Studio"))
        self.browse_models_button.setToolTip(
            tr("ui_local_models_browse_lms", "Відкрити каталог моделей")
            if is_lms else tr("ui_local_models_browse_gguf", "Знайти інші GGUF-моделі")
        )
        self.refresh_button.setText(
            tr("ui_local_models_start_connect", "▶ Start and connect")
            if not is_other else tr("ui_local_models_refresh", "🔄 Find models")
        )
        self.model_combo.clear()
        self.available_models = []
        self.selected_model = ""
        self.server_url = ""
        self.managed_backend = ""
        self.model_path = ""
        self.use_button.setEnabled(False)
        self.test_selected_button.setVisible(False)
        self.refresh_button.setEnabled(
            is_other or (is_lms and lms_installed) or (is_llama and bool(self.model_file_edit.text().strip()))
        )
        self.detect_button.setEnabled(lms_installed)
        self.operation_progress.setVisible(False)
        if is_lms and not lms_installed:
            self._lms_install_check_timer.start()
            self.status_label.setText(
                tr(
                    "ui_local_models_lms_need_install",
                    "LM Studio не знайдена на ПК. Встановіть її та відкрийте один раз — пошук моделей з’явиться автоматично.",
                )
            )
        else:
            self._lms_install_check_timer.stop()
            self.status_label.setText(
                tr("ui_local_models_ready", "Оберіть модель зі списку й натисніть «Запустити та підключити».")
                if is_lms else
                tr("ui_local_models_gguf_ready", "Оберіть рекомендовану модель і завантажте її кнопкою нижче або виберіть свій файл .gguf.")
                if is_llama else
                tr("ui_local_models_other_ready", "Enter the local server address and find its models.")
            )
        self._refresh_recommended_model_state()
        if is_lms and lms_installed:
            _dlg_ns().QTimer.singleShot(0, self._discover_lmstudio_models)

    def _poll_lmstudio_install(self) -> None:
        if str(self.backend_combo.currentData() or "") != "lmstudio":
            self._lms_install_check_timer.stop()
            return
        if _dlg_ns().is_lmstudio_installed():
            self._lms_install_check_timer.stop()
            self._on_backend_changed(self.backend_combo.currentIndex())

    def _selected_recommended_model(self) -> Dict[str, str]:
        return self.RECOMMENDED_MODELS.get(str(self.recommended_model_combo.currentData() or "gemma3_4b"), {})

    def _on_recommended_model_changed(self, _index: int) -> None:
        if str(self.backend_combo.currentData() or "") in ("llama_cpp", "lmstudio"):
            self._refresh_recommended_model_state()

    def _is_lms_recommended_model_installed(self, model_info: Dict[str, str]) -> bool:
        target_repo = str(model_info.get("lms_repo", "")).strip().lower()
        if not target_repo:
            return False
        target_slug = target_repo.rsplit("/", 1)[-1]
        if target_slug.endswith("-gguf"):
            target_slug = target_slug[:-5]
        for entry in self._lms_installed_models:
            key = str(entry.get("key", "")).strip().lower().split("@", 1)[0]
            path = str(entry.get("path", "")).strip().lower()
            if target_repo in path or target_repo in key:
                return True
            if target_slug and (target_slug == key or target_slug in key or target_slug in path):
                return True
        return False

    def _refresh_recommended_model_state(self) -> None:
        if not hasattr(self, "recommended_model_combo"):
            return
        backend = str(self.backend_combo.currentData() or "")
        if backend == "lmstudio":
            model_info = self._selected_recommended_model()
            if self._is_lms_recommended_model_installed(model_info):
                self.download_model_button.setEnabled(False)
                self.download_model_button.setText(tr("ui_local_models_gguf_downloaded", "✓ Уже завантажено"))
            else:
                self.download_model_button.setEnabled(_dlg_ns().is_lmstudio_installed())
                self.download_model_button.setText(tr("ui_local_models_download_gguf", "⬇ Завантажити модель"))
            return
        if backend != "llama_cpp":
            return
        model_info = self._selected_recommended_model()
        path = _dlg_ns().find_local_gguf_model(
            str(model_info.get("filename", "")),
            str(model_info.get("lms_repo", "")),
        )
        if path is not None and path.is_file():
            self.model_path = str(path)
            self.model_file_edit.setText(str(path))
            self.refresh_button.setEnabled(True)
            self.download_model_button.setEnabled(False)
            self.download_model_button.setText(tr("ui_local_models_gguf_downloaded", "✓ Уже завантажено"))
            self.status_label.setText(tr("ui_local_models_gguf_selected", "Модель уже завантажена. Натисніть «Запустити та підключити»."))
        else:
            current_path = Path(self.model_file_edit.text().strip()) if self.model_file_edit.text().strip() else None
            known_names = {
                str(info["filename"])
                for info in self.RECOMMENDED_MODELS.values()
            }
            if current_path and current_path.name in known_names:
                self.model_file_edit.clear()
                self.model_path = ""
                self.refresh_button.setEnabled(False)
            elif current_path and current_path.is_file() and current_path.suffix.lower() == ".gguf":
                self.model_path = str(current_path)
                self.refresh_button.setEnabled(True)
            else:
                self.model_path = ""
                self.refresh_button.setEnabled(False)
            self.download_model_button.setEnabled(True)
            self.download_model_button.setText(tr("ui_local_models_download_gguf", "⬇ Завантажити модель"))

    def _open_model_catalog(self) -> None:
        backend = str(self.backend_combo.currentData() or "")
        url = (
            "https://lmstudio.ai/models"
            if backend == "lmstudio"
            else "https://huggingface.co/models?library=gguf&pipeline_tag=text-generation"
        )
        confirm_and_open_external_url(self, url, fallback_webbrowser=True)

    def _download_recommended_model(self) -> None:
        backend = str(self.backend_combo.currentData() or "")
        model_info = self._selected_recommended_model()
        if backend not in ("lmstudio", "llama_cpp") or not model_info:
            return
        if backend == "llama_cpp":
            existing_path = _dlg_ns().find_local_gguf_model(
                str(model_info.get("filename", "")),
                str(model_info.get("lms_repo", "")),
            )
            if existing_path is not None and existing_path.is_file():
                self._refresh_recommended_model_state()
                return

        self._recommended_download_cancel.clear()
        self.cancel_model_download_button.setVisible(True)
        self.cancel_model_download_button.setEnabled(True)
        model_label = self.recommended_model_combo.currentText()
        self._preferred_lms_model_key = str(model_info.get("lms_repo", "")) if backend == "lmstudio" else ""
        status = tr("ui_local_models_download_start", "Завантажую рекомендовану модель: {model}…", model=model_label)
        self._set_operation_busy(True, status)
        self.operation_progress.setRange(0, 0)

        def _worker() -> None:
            try:
                if backend == "lmstudio":
                    result = download_recommended_lmstudio_model(
                        str(model_info["url"]),
                        str(model_info["filename"]),
                        str(model_info["lms_repo"]),
                        cancel_event=self._recommended_download_cancel,
                    )
                else:
                    result = str(download_recommended_gguf(
                        str(model_info["url"]),
                        str(model_info["filename"]),
                        cancel_event=self._recommended_download_cancel,
                    ))
                self.recommended_download_finished.emit(backend, result, "")
            except Exception as exc:
                self.recommended_download_finished.emit(backend, "", str(exc))

        threading.Thread(target=_worker, daemon=True, name="DownloadRecommendedLLM").start()

    def _on_recommended_download_finished(self, backend: str, result: str, error: str) -> None:
        self._set_operation_busy(False)
        self.cancel_model_download_button.setVisible(False)
        self.cancel_model_download_button.setEnabled(True)
        if error:
            if "cancel" in error.lower():
                self.status_label.setText(tr("ui_local_models_download_cancelled", "Завантаження скасовано."))
            else:
                self.status_label.setText(tr("ui_local_models_download_error", "Не вдалося завантажити модель: {error}", error=error[-600:]))
            self._refresh_recommended_model_state()
            return
        if backend == "llama_cpp" and result:
            self.model_path = result
            self.model_file_edit.setText(result)
            self.refresh_button.setEnabled(True)
            self.download_model_button.setEnabled(False)
            self.download_model_button.setText(tr("ui_local_models_gguf_downloaded", "✓ Уже завантажено"))
            self.status_label.setText(tr("ui_local_models_gguf_download_done", "Модель завантажено в SilentVoice. Тепер натисніть «Запустити та підключити»."))
            return
        if result:
            self._preferred_lms_model_key = result
        self.status_label.setText(tr("ui_local_models_lms_download_done", "Модель завантажено в LM Studio. Оновлюю список…"))
        self._discover_lmstudio_models()

    def _open_backend_download(self) -> None:
        confirm_and_open_external_url(self, "https://lmstudio.ai/download")

    def _choose_gguf_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("ui_local_models_choose_gguf", "Choose GGUF file…"),
            str(get_preferred_gguf_browse_dir()),
            "GGUF models (*.gguf)",
        )
        if path:
            self.model_file_edit.setText(path)
            self.model_path = path
            self.refresh_button.setEnabled(True)
            self.status_label.setText(tr("ui_local_models_gguf_selected", "Model selected. Press Start and connect."))

    def _discover_lmstudio_models(self) -> None:
        if str(self.backend_combo.currentData() or "") != "lmstudio":
            return
        if not _dlg_ns().is_lmstudio_installed():
            self.install_button.setVisible(True)
            self.detect_button.setVisible(False)
            self.recommended_section.setVisible(False)
            self.available_models_title.setVisible(False)
            self.model_combo.setVisible(False)
            self.refresh_button.setVisible(False)
            self.operation_progress.setVisible(False)
            self._lms_install_check_timer.start()
            self.status_label.setText(
                tr(
                    "ui_local_models_lms_need_install",
                    "LM Studio не знайдена на ПК. Встановіть її та відкрийте один раз — пошук моделей з’явиться автоматично.",
                )
            )
            return
        self.detect_button.setEnabled(False)
        self.operation_progress.setVisible(True)
        self.status_label.setText(tr("ui_local_models_lms_searching", "Looking for models in LM Studio…"))

        def _worker() -> None:
            try:
                models = _dlg_ns().list_lmstudio_models()
                err = ""
            except Exception as exc:
                models = []
                err = str(exc)
            try:
                self.lmstudio_models_fetched.emit(models, err)
            except RuntimeError:
                pass

        self._lms_fetch_thread = threading.Thread(target=_worker, daemon=True, name="FindLMStudioModels")
        self._lms_fetch_thread.start()

    def _on_lmstudio_models_fetched(self, models: object, error: str) -> None:
        if str(self.backend_combo.currentData() or "") != "lmstudio":
            return
        self.operation_progress.setVisible(False)
        self.detect_button.setEnabled(True)
        self.model_combo.clear()
        self.available_models = []
        if error:
            self._lms_installed_models = []
            err_low = error.lower()
            lms_installed = _dlg_ns().is_lmstudio_installed()
            missing_install = (
                (not lms_installed)
                or ("not found" in err_low)
                or ("no valid installation" in err_low)
            )
            self.install_button.setVisible(missing_install)
            self.detect_button.setVisible(not missing_install)
            if missing_install:
                self.recommended_section.setVisible(False)
                self.available_models_title.setVisible(False)
                self.model_combo.setVisible(False)
                self.refresh_button.setVisible(False)
                self._lms_install_check_timer.start()
            self.status_label.setText(
                tr("ui_local_models_lms_missing", "LM Studio CLI was not found. Install/open LM Studio once, then try again.")
                if missing_install
                else tr("ui_local_models_lms_error", "Could not read the LM Studio model list. Check that LM Studio is installed and try again.")
            )
            self._refresh_recommended_model_state()
            return
        self._lms_install_check_timer.stop()
        self.install_button.setVisible(False)
        self.detect_button.setVisible(True)
        self.recommended_section.setVisible(True)
        self.available_models_title.setVisible(True)
        self.model_combo.setVisible(True)
        self.refresh_button.setVisible(True)
        entries = [dict(entry) for entry in models if isinstance(entry, dict)] if isinstance(models, list) else []
        self._lms_installed_models = entries
        entry_paths: List[str] = []
        for entry in entries:
            key = str(entry.get("key", "")).strip()
            label = str(entry.get("label", key)).strip()
            entry_path = str(entry.get("path", "")).strip()
            if key:
                self.model_combo.addItem(label, key)
                self.available_models.append(key)
                entry_paths.append(entry_path)
        self.refresh_button.setEnabled(True)
        self._refresh_recommended_model_state()
        if self.available_models:
            target_key = self._preferred_lms_model_key.split("@", 1)[0].lower()
            target_slug = target_key.rsplit("/", 1)[-1]
            if target_slug.endswith("-gguf"):
                target_slug = target_slug[:-5]

            def _matches_preferred(idx: int) -> bool:
                if not target_key:
                    return False
                item_key = str(self.model_combo.itemData(idx) or "").lower().split("@", 1)[0]
                item_path = entry_paths[idx].lower()
                if item_key == target_key or target_key in item_key or target_key in item_path:
                    return True
                return bool(target_slug and (target_slug == item_key or target_slug in item_key or target_slug in item_path))

            preferred_index = next(
                (i for i in range(self.model_combo.count()) if _matches_preferred(i)),
                0,
            )
            self.model_combo.setCurrentIndex(preferred_index)
            self.status_label.setText(
                tr("ui_local_models_lms_count", "Found {count} models. Choose one, then press Start and connect.", count=len(self.available_models))
            )
        else:
            self.status_label.setText(tr("ui_local_models_lms_none", "No models are installed in LM Studio yet. Install one there, then come back here."))

    def _set_operation_busy(self, busy: bool, message: str = "") -> None:
        if not busy:
            self.operation_progress.setRange(0, 0)
        elif self.operation_progress.maximum() != 0:
            self.operation_progress.setRange(0, 0)
        self.operation_progress.setVisible(busy)
        self.refresh_button.setEnabled(not busy)
        self.detect_button.setEnabled(not busy)
        self.choose_file_button.setEnabled(not busy)
        self.backend_combo.setEnabled(not busy)
        self.recommended_model_combo.setEnabled(not busy)
        self.download_model_button.setEnabled(not busy)
        self.browse_models_button.setEnabled(not busy)
        if not busy:
            self._refresh_recommended_model_state()
        if message:
            self.status_label.setText(message)

    def _on_local_runtime_download_progress(self, engine_id: str, pct: int, label: str) -> None:
        if engine_id not in ("local_llama_cpp", "local_llm_download"):
            return
        self.operation_progress.setRange(0, 100)
        self.operation_progress.setValue(max(0, min(100, int(pct))))
        self.operation_progress.setVisible(True)
        self.status_label.setText(label)

    def _start_or_refresh(self) -> None:
        backend = str(self.backend_combo.currentData() or "lmstudio")
        if backend == "other":
            self._refresh_models()
            return
        if backend == "lmstudio":
            if not self.available_models:
                self._discover_lmstudio_models()
                return
            model_key = str(self.model_combo.currentData() or "").strip()
            if not model_key:
                self.status_label.setText(tr("ui_local_models_lms_choose", "Choose a model from the list first."))
                return
            self._set_operation_busy(True, tr("ui_local_models_lms_starting", "Starting LM Studio and loading the model…"))

            def _worker_lms() -> None:
                try:
                    url, models = start_lmstudio_model(model_key, self.operation_status.emit)
                    self.managed_backend_finished.emit(backend, url, models, "")
                except Exception as exc:
                    self.managed_backend_finished.emit(backend, "", [], str(exc))

            threading.Thread(target=_worker_lms, daemon=True, name="StartLMStudioModel").start()
            return

        model_path = self.model_file_edit.text().strip()
        if not model_path:
            self.status_label.setText(tr("ui_local_models_gguf_choose", "Choose a .gguf file first."))
            return
        self.model_path = model_path
        self._set_operation_busy(True, tr("ui_local_models_gguf_starting", "Preparing llama.cpp and starting the model…"))

        def _worker_llama() -> None:
            try:
                url, models = start_llama_cpp_server(model_path, progress=self.operation_status.emit)
                self.managed_backend_finished.emit(backend, url, models, "")
            except Exception as exc:
                self.managed_backend_finished.emit(backend, "", [], str(exc))

        threading.Thread(target=_worker_llama, daemon=True, name="StartLlamaCppModel").start()

    def _on_managed_backend_finished(self, backend: str, address: str, models: object, error: str) -> None:
        self._set_operation_busy(False)
        self.refresh_button.setText(tr("ui_local_models_start_connect", "▶ Start and connect"))
        if error:
            self.use_button.setEnabled(False)
            self.status_label.setText(tr("ui_local_models_start_error", "Could not start the model: {error}", error=error[-900:]))
            return
        self.managed_backend = backend
        self.server_url = address
        self.backend_title = "LM Studio" if backend == "lmstudio" else "llama.cpp"
        self.available_models = [str(model).strip() for model in models if str(model).strip()] if isinstance(models, list) else []
        if backend == "llama_cpp":
            self.selected_model = self.available_models[0] if self.available_models else Path(self.model_path).stem
        else:
            self.model_combo.clear()
            self.model_combo.addItems(self.available_models)
            self.selected_model = self.model_combo.currentText().strip()
        has_model = bool(self.selected_model)
        self.use_button.setEnabled(has_model)
        self.test_selected_button.setVisible(has_model)
        self.status_label.setText(
            tr("ui_local_models_connected", "Connected and ready: {model}", model=self.selected_model)
        )
        if has_model and backend in ("lmstudio", "llama_cpp"):
            # Managed backends are fully started and ready now, so add them directly.
            self._accept_model()

    def _refresh_models(self) -> None:
        address = self.address_edit.text().strip()
        key = self.key_edit.text().strip()
        if not address:
            self.status_label.setText(tr("ui_local_models_enter_address", "Вкажіть адресу локального сервера."))
            return
        self._request_url = address
        self._set_operation_busy(True)
        self.refresh_button.setText(tr("ui_local_models_searching", "⏳ Searching…"))
        self.status_label.setText(tr("ui_local_models_connecting", "Підключаюся до локального сервера..."))

        def _worker() -> None:
            try:
                models = fetch_ai_provider_models("local_api", key, address)
                self.models_fetched.emit(models, "", address)
            except Exception as exc:
                self.models_fetched.emit([], str(exc), address)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_fetched(self, models: object, error: str, address: str) -> None:
        self._set_operation_busy(False)
        self.refresh_button.setText(tr("ui_local_models_refresh", "🔄 Знайти моделі"))
        if address:
            self.address_edit.setText(address)
        if address != self.address_edit.text().strip():
            return
        self.model_combo.clear()
        self.available_models = [str(model).strip() for model in models if str(model).strip()] if isinstance(models, list) else []
        if error:
            self.use_button.setEnabled(False)
            self.status_label.setText(
                tr(
                    "ui_local_models_error",
                    "Не вдалося підключитися. Переконайтеся, що модель запущена, а сервер увімкнений.",
                )
            )
            return
        self.model_combo.addItems(self.available_models)
        has_models = bool(self.available_models)
        self.use_button.setEnabled(has_models)
        self.test_selected_button.setVisible(has_models)
        self.status_label.setText(
            tr("ui_local_models_count", "Знайдено моделей: {count}", count=len(self.available_models))
            if has_models
            else tr("ui_local_models_none", "Сервер підключений, але не показує моделей. Спершу відкрийте модель у цій програмі.")
        )

    def _test_selected_model(self) -> None:
        model = self.selected_model if self.managed_backend == "llama_cpp" else self.model_combo.currentText().strip()
        if not model:
            return
        base_url = self.server_url if self.managed_backend else self.address_edit.text().strip()
        item = {
            "id": "local_api_test",
            "provider": "local_api",
            "title": f"{self.backend_combo.currentText()} — {model}",
            "model": model,
            "api_key": self.key_edit.text().strip(),
            "base_url": base_url,
        }
        AICorrectorTestDialog(item, self).exec()

    def _accept_model(self) -> None:
        if self.managed_backend != "llama_cpp":
            self.selected_model = self.model_combo.currentText().strip()
        if not self.selected_model:
            return
        if not self.managed_backend:
            self.server_url = self.address_edit.text().strip()
            self.api_key = self.key_edit.text().strip()
        self.use_as_primary = self.primary_checkbox.isChecked()
        index = self.backend_combo.currentIndex()
        self.backend_title = str(self.backend_combo.currentText() or "Локальний сервер")
        self._lms_install_check_timer.stop()
        self.accept()

    def reject(self) -> None:
        self._lms_install_check_timer.stop()
        self._recommended_download_cancel.set()
        super().reject()

    def closeEvent(self, event) -> None:
        self._lms_install_check_timer.stop()
        self._recommended_download_cancel.set()
        super().closeEvent(event)
