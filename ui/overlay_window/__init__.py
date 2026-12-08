"""ui/overlay_window — Пакет екранного оверлею, вибору реакцій та інтерактивного вікна вводу."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication

from core.config import config

from .common import (
    INTERACTIVE_TAG_HINT_MODES,
    TAG_HINT_MODE_LABELS,
    TAG_HINT_MODES,
    _contains_emoji_glyph,
    _is_emoji_char,
    _split_emoji_runs,
    calc_screen_relative_offsets,
    find_screen_for_rect,
    resolve_screen_by_name,
)
from .input_window import FallbackInputWindow, _ExpandingInputEdit
from .screen_overlay import ScreenOverlayWindow
from .tag_picker import OmniVoiceTagPickerPopup, ReactionInputController

__all__ = [
    "INTERACTIVE_TAG_HINT_MODES",
    "TAG_HINT_MODE_LABELS",
    "TAG_HINT_MODES",
    "QGuiApplication",
    "config",
    "_contains_emoji_glyph",
    "_is_emoji_char",
    "_split_emoji_runs",
    "calc_screen_relative_offsets",
    "find_screen_for_rect",
    "resolve_screen_by_name",
    "OmniVoiceTagPickerPopup",
    "ReactionInputController",
    "ScreenOverlayWindow",
    "_ExpandingInputEdit",
    "FallbackInputWindow",
]
