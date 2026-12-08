"""ui/dialogs — Пакет модальних вікон, підказок (!) та діалогів SilentVoice TTS."""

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
    get_online_samples_for_provider,
    get_samples_for_engine,
    get_supported_online_providers_for_lang,
    is_ffmpeg_installed,
    is_network_or_download_error,
    is_online_provider_supported_for_lang,
    remove_custom_clone_sample,
    translate_error_message,
    tts_manager,
)
from core.win_api import KeyboardHookManager

from .common import (
    DIALOG_STYLESHEET,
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
    open_non_modal_dialog,
    close_registered_non_modal_dialogs,
    SmoothDragReorderListWidget,
)
from .voice_samples import (
    VoiceSamplesDialog,
    OnlineVoiceSamplesDialog,
    VoiceCloneGuideDialog,
    OmniVoiceSettingsDialog,
)
from .local_models import (
    LocalModelsDialog,
)
from .ai_and_guides import (
    AICorrectorTestDialog,
    ApiGuideDialog,
    AISettingsDialog,
)
from .input_and_network import (
    HotkeyCaptureDialog,
    QuickPhraseDialog,
    ProxySettingsDialog,
    Socks5SettingsDialog,
)
from .language_and_errors import (
    ErrorPopupDialog,
    LanguageConfirmDialog,
    _SpinnerWidget,
    _LocaleTranslateThread,
    FirstRunLanguageDialog,
)
from .telegram import (
    TelegramAuthDialog,
    AddSileroVoiceDialog,
)
from .obs_and_transfer import (
    ObsAnimationSettingsDialog,
    SettingsTransferDialog,
)
from .voice_tools import (
    AzureSettingsDialog,
    VoicePresetEditDialog,
    WordReplacementsDialog,
)
from .system_dialogs import (
    AppUpdateDialog,
    FFmpegInstallDialog,
    DONATE_DONATELLO_URL,
    DONATE_KOFI_URL,
    DONATE_CRYPTO_URL,
    DONATE_CRYPTO_RU_URL,
    DONATE_TWITCH_URL,
    DonateDialog,
    CrashReportDialog,
)

__all__ = [
    "DIALOG_STYLESHEET",
    "get_check_svg_qss_url",
    "center_dialog_on_screen",
    "_resolve_widget_screen",
    "clamp_combo_popup_to_screen",
    "_DialogCenterEventFilter",
    "install_global_dialog_centering",
    "CollapsibleHeaderButton",
    "WrappingCheckBox",
    "WrappingRowLayout",
    "_find_scroll_area_and_content",
    "_polish_widget_tree",
    "_activate_layout_tree",
    "_measure_widget_height_for_width",
    "_CollapsibleClipHost",
    "_ensure_collapsible_clip_host",
    "sync_collapsible_parent_layout",
    "_sync_collapsible_scroll_layout",
    "toggle_collapsible_widget",
    "InfoPopupDialog",
    "LocalModelDownloadNoticeDialog",
    "Qwen3QuantChoiceDialog",
    "HelpButton",
    "DialogComboBox",
    "ElidedLabel",
    "VoiceSamplesDialog",
    "OnlineVoiceSamplesDialog",
    "VoiceCloneGuideDialog",
    "OmniVoiceSettingsDialog",
    "LocalModelsDialog",
    "AICorrectorTestDialog",
    "ApiGuideDialog",
    "HotkeyCaptureDialog",
    "QuickPhraseDialog",
    "ProxySettingsDialog",
    "_SecretField",
    "_SettingsComboBox",
    "Socks5SettingsDialog",
    "ErrorPopupDialog",
    "LanguageConfirmDialog",
    "_SpinnerWidget",
    "_LocaleTranslateThread",
    "FirstRunLanguageDialog",
    "AISettingsDialog",
    "_ACTIVE_BG_BRIDGES",
    "_AsyncTaskBridge",
    "run_in_background",
    "_create_secret_input_row",
    "_render_qr_pixmap",
    "confirm_external_url",
    "confirm_and_open_external_url",
    "make_label_selectable",
    "open_non_modal_dialog",
    "close_registered_non_modal_dialogs",
    "SmoothDragReorderListWidget",
    "TelegramAuthDialog",
    "AddSileroVoiceDialog",
    "ObsAnimationSettingsDialog",
    "SettingsTransferDialog",
    "AzureSettingsDialog",
    "VoicePresetEditDialog",
    "WordReplacementsDialog",
    "AppUpdateDialog",
    "FFmpegInstallDialog",
    "DONATE_DONATELLO_URL",
    "DONATE_KOFI_URL",
    "DONATE_CRYPTO_URL",
    "DONATE_CRYPTO_RU_URL",
    "DONATE_TWITCH_URL",
    "DonateDialog",
    "CrashReportDialog",
]
