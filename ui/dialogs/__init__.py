"""ui/dialogs — Пакет модальних вікон, підказок (!) та діалогів SilentVoice TTS."""

from __future__ import annotations

import importlib
import webbrowser
from typing import Any, Dict, Tuple

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.config import BASE_DIR, BUNDLE_DIR, PHRASES_AUDIO_DIR, config
from core.i18n import (
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
    translate_locale_file,
    translate_ui_prompt_texts,
)

from .common import (
    DIALOG_STYLESHEET,
    apply_emoji_button_icon,
    get_check_svg_qss_url,
    make_emoji_icon,
    center_dialog_on_screen,
    compute_centered_explorer_rect,
    open_in_explorer,
    _resolve_widget_screen,
    clamp_combo_popup_to_screen,
    _DialogCenterEventFilter,
    install_global_dialog_centering,
    _SmoothToolTipBubble,
    _GlobalToolTipController,
    install_global_tooltips,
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

# Ледачий мапінг важких підмодулів діалогів і допоміжних символів,
# щоб не підвантажувати їх при старті додатку до першого відкриття.
_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    # Submodules (для прямого звернення або patch)
    "voice_samples": ("ui.dialogs.voice_samples", ""),
    "local_models": ("ui.dialogs.local_models", ""),
    "ai_and_guides": ("ui.dialogs.ai_and_guides", ""),
    "input_and_network": ("ui.dialogs.input_and_network", ""),
    "language_and_errors": ("ui.dialogs.language_and_errors", ""),
    "telegram": ("ui.dialogs.telegram", ""),
    "obs_and_transfer": ("ui.dialogs.obs_and_transfer", ""),
    "voice_tools": ("ui.dialogs.voice_tools", ""),
    "system_dialogs": ("ui.dialogs.system_dialogs", ""),
    # .voice_samples
    "VoiceSamplesDialog": ("ui.dialogs.voice_samples", "VoiceSamplesDialog"),
    "OnlineVoiceSamplesDialog": ("ui.dialogs.voice_samples", "OnlineVoiceSamplesDialog"),
    "VoiceCloneGuideDialog": ("ui.dialogs.voice_samples", "VoiceCloneGuideDialog"),
    "OmniVoiceSettingsDialog": ("ui.dialogs.voice_samples", "OmniVoiceSettingsDialog"),
    # .local_models
    "LocalModelsDialog": ("ui.dialogs.local_models", "LocalModelsDialog"),
    # .ai_and_guides
    "AICorrectorTestDialog": ("ui.dialogs.ai_and_guides", "AICorrectorTestDialog"),
    "ApiGuideDialog": ("ui.dialogs.ai_and_guides", "ApiGuideDialog"),
    "AISettingsDialog": ("ui.dialogs.ai_and_guides", "AISettingsDialog"),
    # .input_and_network
    "HotkeyCaptureDialog": ("ui.dialogs.input_and_network", "HotkeyCaptureDialog"),
    "find_hotkey_conflicts": ("ui.dialogs.input_and_network", "find_hotkey_conflicts"),
    "QuickPhraseDialog": ("ui.dialogs.input_and_network", "QuickPhraseDialog"),
    "ProxySettingsDialog": ("ui.dialogs.input_and_network", "ProxySettingsDialog"),
    "Socks5SettingsDialog": ("ui.dialogs.input_and_network", "Socks5SettingsDialog"),
    "OcrAppearanceDialog": ("ui.dialogs.input_and_network", "OcrAppearanceDialog"),
    # .language_and_errors
    "ErrorPopupDialog": ("ui.dialogs.language_and_errors", "ErrorPopupDialog"),
    "LanguageConfirmDialog": ("ui.dialogs.language_and_errors", "LanguageConfirmDialog"),
    "_SpinnerWidget": ("ui.dialogs.language_and_errors", "_SpinnerWidget"),
    "_LocaleTranslateThread": ("ui.dialogs.language_and_errors", "_LocaleTranslateThread"),
    "FirstRunLanguageDialog": ("ui.dialogs.language_and_errors", "FirstRunLanguageDialog"),
    # .telegram
    "TelegramAuthDialog": ("ui.dialogs.telegram", "TelegramAuthDialog"),
    "AddSileroVoiceDialog": ("ui.dialogs.telegram", "AddSileroVoiceDialog"),
    # .obs_and_transfer
    "ObsAnimationSettingsDialog": ("ui.dialogs.obs_and_transfer", "ObsAnimationSettingsDialog"),
    "SettingsTransferDialog": ("ui.dialogs.obs_and_transfer", "SettingsTransferDialog"),
    # .voice_tools
    "AzureSettingsDialog": ("ui.dialogs.voice_tools", "AzureSettingsDialog"),
    "VoicePresetEditDialog": ("ui.dialogs.voice_tools", "VoicePresetEditDialog"),
    "WordReplacementsDialog": ("ui.dialogs.voice_tools", "WordReplacementsDialog"),
    # .system_dialogs
    "AppUpdateDialog": ("ui.dialogs.system_dialogs", "AppUpdateDialog"),
    "FFmpegInstallDialog": ("ui.dialogs.system_dialogs", "FFmpegInstallDialog"),
    "DONATE_DONATELLO_URL": ("ui.dialogs.system_dialogs", "DONATE_DONATELLO_URL"),
    "DONATE_KOFI_URL": ("ui.dialogs.system_dialogs", "DONATE_KOFI_URL"),
    "DONATE_CRYPTO_URL": ("ui.dialogs.system_dialogs", "DONATE_CRYPTO_URL"),
    "DONATE_CRYPTO_RU_URL": ("ui.dialogs.system_dialogs", "DONATE_CRYPTO_RU_URL"),
    "DONATE_TWITCH_URL": ("ui.dialogs.system_dialogs", "DONATE_TWITCH_URL"),
    "DonateDialog": ("ui.dialogs.system_dialogs", "DonateDialog"),
    "CrashReportDialog": ("ui.dialogs.system_dialogs", "CrashReportDialog"),
    # Реекспорт core.* символів для сумісності з _dlg_ns() та mock.patch('ui.dialogs.<X>')
    "AI_PROVIDERS": ("core.ai_corrector", "AI_PROVIDERS"),
    "_call_ai_item": ("core.ai_corrector", "_call_ai_item"),
    "fetch_ai_provider_models": ("core.ai_corrector", "fetch_ai_provider_models"),
    "get_ai_item_title": ("core.ai_corrector", "get_ai_item_title"),
    "get_default_ai_prompt": ("core.ai_corrector", "get_default_ai_prompt"),
    "get_effective_ai_prompt": ("core.ai_corrector", "get_effective_ai_prompt"),
    "get_last_ai_edit_result": ("core.ai_corrector", "get_last_ai_edit_result"),
    "LLAMA_MODEL_DIR": ("core.local_llm", "LLAMA_MODEL_DIR"),
    "download_recommended_gguf": ("core.local_llm", "download_recommended_gguf"),
    "download_recommended_lmstudio_model": ("core.local_llm", "download_recommended_lmstudio_model"),
    "find_local_gguf_model": ("core.local_llm", "find_local_gguf_model"),
    "get_preferred_gguf_browse_dir": ("core.local_llm", "get_preferred_gguf_browse_dir"),
    "is_lmstudio_installed": ("core.local_llm", "is_lmstudio_installed"),
    "list_lmstudio_models": ("core.local_llm", "list_lmstudio_models"),
    "prune_ollama_when_local_model_active": ("core.local_llm", "prune_ollama_when_local_model_active"),
    "start_llama_cpp_server": ("core.local_llm", "start_llama_cpp_server"),
    "start_lmstudio_model": ("core.local_llm", "start_lmstudio_model"),
    "CLONE_GUIDE_SAMPLE_TEXTS": ("core.omnivoice_tts", "CLONE_GUIDE_SAMPLE_TEXTS"),
    "FFMPEG_ENGINE_ID": ("core.tts_manager", "FFMPEG_ENGINE_ID"),
    "get_clone_demo_samples": ("core.tts_manager", "get_clone_demo_samples"),
    "get_online_samples_for_provider": ("core.tts_manager", "get_online_samples_for_provider"),
    "get_samples_for_engine": ("core.tts_manager", "get_samples_for_engine"),
    "get_supported_online_providers_for_lang": ("core.tts_manager", "get_supported_online_providers_for_lang"),
    "is_ffmpeg_installed": ("core.tts_manager", "is_ffmpeg_installed"),
    "is_network_or_download_error": ("core.tts_manager", "is_network_or_download_error"),
    "is_online_provider_supported_for_lang": ("core.tts_manager", "is_online_provider_supported_for_lang"),
    "remove_custom_clone_sample": ("core.tts_manager", "remove_custom_clone_sample"),
    "translate_error_message": ("core.tts_manager", "translate_error_message"),
    "tts_manager": ("core.tts_manager", "tts_manager"),
    "KeyboardHookManager": ("core.win_api", "KeyboardHookManager"),
}


def _pyinstaller_dialog_hints() -> None:
    """Статичні підказки для PyInstaller та перевірки внутрішніх імпортів."""
    if False:  # pragma: no cover
        from .voice_samples import VoiceSamplesDialog, OnlineVoiceSamplesDialog, VoiceCloneGuideDialog, OmniVoiceSettingsDialog
        from .local_models import LocalModelsDialog
        from .ai_and_guides import AICorrectorTestDialog, ApiGuideDialog, AISettingsDialog
        from .input_and_network import HotkeyCaptureDialog, find_hotkey_conflicts, QuickPhraseDialog, ProxySettingsDialog, Socks5SettingsDialog, OcrAppearanceDialog
        from .language_and_errors import ErrorPopupDialog, LanguageConfirmDialog, _SpinnerWidget, _LocaleTranslateThread, FirstRunLanguageDialog
        from .telegram import TelegramAuthDialog, AddSileroVoiceDialog
        from .obs_and_transfer import ObsAnimationSettingsDialog, SettingsTransferDialog
        from .voice_tools import AzureSettingsDialog, VoicePresetEditDialog, WordReplacementsDialog
        from .system_dialogs import AppUpdateDialog, FFmpegInstallDialog, DONATE_DONATELLO_URL, DONATE_KOFI_URL, DONATE_CRYPTO_URL, DONATE_CRYPTO_RU_URL, DONATE_TWITCH_URL, DonateDialog, CrashReportDialog

        _ = (
            VoiceSamplesDialog, OnlineVoiceSamplesDialog, VoiceCloneGuideDialog, OmniVoiceSettingsDialog,
            LocalModelsDialog, AICorrectorTestDialog, ApiGuideDialog, AISettingsDialog,
            HotkeyCaptureDialog, find_hotkey_conflicts, QuickPhraseDialog, ProxySettingsDialog, Socks5SettingsDialog, OcrAppearanceDialog,
            ErrorPopupDialog, LanguageConfirmDialog, _SpinnerWidget, _LocaleTranslateThread, FirstRunLanguageDialog,
            TelegramAuthDialog, AddSileroVoiceDialog, ObsAnimationSettingsDialog, SettingsTransferDialog,
            AzureSettingsDialog, VoicePresetEditDialog, WordReplacementsDialog,
            AppUpdateDialog, FFmpegInstallDialog, DONATE_DONATELLO_URL, DONATE_KOFI_URL, DONATE_CRYPTO_URL,
            DONATE_CRYPTO_RU_URL, DONATE_TWITCH_URL, DonateDialog, CrashReportDialog,
        )


if False:  # pragma: no cover — статичні анотації для тестів розв'язання імпортів
    voice_samples: Any
    local_models: Any
    ai_and_guides: Any
    input_and_network: Any
    language_and_errors: Any
    telegram: Any
    obs_and_transfer: Any
    voice_tools: Any
    system_dialogs: Any
    VoiceSamplesDialog: Any
    OnlineVoiceSamplesDialog: Any
    VoiceCloneGuideDialog: Any
    OmniVoiceSettingsDialog: Any
    LocalModelsDialog: Any
    AICorrectorTestDialog: Any
    ApiGuideDialog: Any
    AISettingsDialog: Any
    HotkeyCaptureDialog: Any
    find_hotkey_conflicts: Any
    QuickPhraseDialog: Any
    ProxySettingsDialog: Any
    Socks5SettingsDialog: Any
    OcrAppearanceDialog: Any
    ErrorPopupDialog: Any
    LanguageConfirmDialog: Any
    _SpinnerWidget: Any
    _LocaleTranslateThread: Any
    FirstRunLanguageDialog: Any
    TelegramAuthDialog: Any
    AddSileroVoiceDialog: Any
    ObsAnimationSettingsDialog: Any
    SettingsTransferDialog: Any
    AzureSettingsDialog: Any
    VoicePresetEditDialog: Any
    WordReplacementsDialog: Any
    AppUpdateDialog: Any
    FFmpegInstallDialog: Any
    DONATE_DONATELLO_URL: Any
    DONATE_KOFI_URL: Any
    DONATE_CRYPTO_URL: Any
    DONATE_CRYPTO_RU_URL: Any
    DONATE_TWITCH_URL: Any
    DonateDialog: Any
    CrashReportDialog: Any
    AI_PROVIDERS: Any
    _call_ai_item: Any
    fetch_ai_provider_models: Any
    get_ai_item_title: Any
    get_default_ai_prompt: Any
    get_effective_ai_prompt: Any
    get_last_ai_edit_result: Any
    LLAMA_MODEL_DIR: Any
    download_recommended_gguf: Any
    download_recommended_lmstudio_model: Any
    find_local_gguf_model: Any
    get_preferred_gguf_browse_dir: Any
    is_lmstudio_installed: Any
    list_lmstudio_models: Any
    prune_ollama_when_local_model_active: Any
    start_llama_cpp_server: Any
    start_lmstudio_model: Any
    CLONE_GUIDE_SAMPLE_TEXTS: Any
    FFMPEG_ENGINE_ID: Any
    get_clone_demo_samples: Any
    get_online_samples_for_provider: Any
    get_samples_for_engine: Any
    get_supported_online_providers_for_lang: Any
    is_ffmpeg_installed: Any
    is_network_or_download_error: Any
    is_online_provider_supported_for_lang: Any
    remove_custom_clone_sample: Any
    translate_error_message: Any
    tts_manager: Any
    KeyboardHookManager: Any


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = importlib.import_module(mod_name)
    value = mod if not attr_name else getattr(mod, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "DIALOG_STYLESHEET",
    "apply_emoji_button_icon",
    "get_check_svg_qss_url",
    "make_emoji_icon",
    "center_dialog_on_screen",
    "compute_centered_explorer_rect",
    "open_in_explorer",
    "_resolve_widget_screen",
    "clamp_combo_popup_to_screen",
    "_DialogCenterEventFilter",
    "install_global_dialog_centering",
    "_SmoothToolTipBubble",
    "_GlobalToolTipController",
    "install_global_tooltips",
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
    "find_hotkey_conflicts",
    "QuickPhraseDialog",
    "ProxySettingsDialog",
    "_SecretField",
    "_SettingsComboBox",
    "Socks5SettingsDialog",
    "OcrAppearanceDialog",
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
