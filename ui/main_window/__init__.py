"""ui/main_window — Пакет головного вікна SilentVoice TTS."""

from __future__ import annotations

import subprocess
from typing import Any

from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QMessageBox

from core.lazy_import import lazy_module
requests = lazy_module("requests")

from core.audio_router import (
    audio_router,
    check_vbcable_installed,
    get_core_audio_active_all_device_names,
    get_input_devices,
    get_output_devices,
)
from core.config import config
from core.obs_server import obs_server
from core.tts_manager import is_ffmpeg_installed, tts_manager
from core.win_api import get_discrete_gpu_vram_gb, has_hardware_gpu
from ui.dialogs import (
    LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog,
    run_in_background,
)

from .styles import (
    CARD_ACTION_BTN_WIDTH,
    DEFAULT_WINDOW_WIDTH_RATIO,
    MAIN_STYLESHEET,
    OLLAMA_RECOMMENDED_MODELS,
    _find_app_icon_path,
    _fit_compact_action_btn,
    calculate_default_window_width,
    create_app_icon,
    make_header_with_help,
    wrap_long_tokens,
)
from .widgets import (
    GENDER_ROLE,
    CreditsFlowLayout,
    ModelComboBox,
    ModernDoubleSpinBox,
    ModernSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QSpinBox,
    ScrollableTabWidget,
    VoiceComboBox,
    VoiceGenderDelegate,
    _AudioDivider,
    _NativeSpinBoxModernizer,
    _NoWheelWidgetFilter,
    _QuickPhraseButton,
    _QuickPhraseScrollArea,
    _TabScrollArrowButton,
    _TabStripScrollArea,
    _TelegramConnectWidthSync,
    _VoiceDropCard,
    _VoicePresetListWidget,
    _disable_wheel_scroll,
    _modernize_child_spinboxes,
    _paint_spinbox_arrows,
)
from .window import MainWindow

__all__ = [
    "MainWindow",
    "CARD_ACTION_BTN_WIDTH",
    "DEFAULT_WINDOW_WIDTH_RATIO",
    "MAIN_STYLESHEET",
    "OLLAMA_RECOMMENDED_MODELS",
    "calculate_default_window_width",
    "create_app_icon",
    "make_header_with_help",
    "wrap_long_tokens",
    "GENDER_ROLE",
    "CreditsFlowLayout",
    "ModelComboBox",
    "ModernDoubleSpinBox",
    "ModernSpinBox",
    "ScrollableTabWidget",
    "VoiceComboBox",
    "VoiceGenderDelegate",
    "QComboBox",
    "QDoubleSpinBox",
    "QSpinBox",
    "_AudioDivider",
    "_VoiceDropCard",
    "_VoicePresetListWidget",
    "_disable_wheel_scroll",
    "_modernize_child_spinboxes",
    "config",
    "tts_manager",
    "audio_router",
    "obs_server",
    "requests",
    "subprocess",
    "QMenu",
    "QMessageBox",
    "QDesktopServices",
    "QuickPhraseDialog",
    "LocalModelDownloadNoticeDialog",
    "LocalModelsDialog",
    "Qwen3QuantChoiceDialog",
    "has_hardware_gpu",
    "get_discrete_gpu_vram_gb",
    "is_ffmpeg_installed",
    "FFmpegInstallDialog",
    "get_core_audio_active_all_device_names",
    "check_vbcable_installed",
    "get_output_devices",
    "get_input_devices",
    "run_in_background",
]


_LAZY_DIALOG_ATTRS = frozenset({
    "FFmpegInstallDialog",
    "LocalModelsDialog",
    "QuickPhraseDialog",
})


def __getattr__(name: str):
    if name in _LAZY_DIALOG_ATTRS:
        import importlib

        _dialogs_mod = importlib.import_module("ui.dialogs")
        val = getattr(_dialogs_mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if False:  # pragma: no cover — статична видимість відкладених експортів
    FFmpegInstallDialog: Any
    LocalModelsDialog: Any
    QuickPhraseDialog: Any
