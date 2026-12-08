"""ui/overlay_window/common.py — Спільні утиліти моніторів, емодзі та константи оверлею."""

from __future__ import annotations

import sys
from typing import Any
import unicodedata

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication

from core.config import config as _real_config


class _OvAttrProxy:
    """Прозорий проксі для об'єктів модуля (сумісність із unittest.mock.patch('ui.overlay_window.<name>'))."""

    def __init__(self, name: str, fallback: Any) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_fallback", fallback)

    def _resolve(self) -> Any:
        mod = sys.modules.get("ui.overlay_window")
        if mod is not None and hasattr(mod, object.__getattribute__(self, "_name")):
            val = getattr(mod, object.__getattribute__(self, "_name"))
            if val is not self:
                return val
        return object.__getattribute__(self, "_fallback")

    def __getattr__(self, item: str) -> Any:
        return getattr(self._resolve(), item)

    def __setattr__(self, key: str, value: Any) -> None:
        setattr(self._resolve(), key, value)

    def __delattr__(self, item: str) -> None:
        delattr(self._resolve(), item)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._resolve()(*args, **kwargs)

    def __bool__(self) -> bool:
        return bool(self._resolve())


config: Any = _OvAttrProxy("config", _real_config)


def ov_attr(name: str, default: Any) -> Any:
    """Повертає актуальний атрибут пакета ui.overlay_window (із підтримкою mock.patch)."""
    mod = sys.modules.get("ui.overlay_window")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def resolve_screen_by_name(screen_name: str = ""):
    """Повертає збережений монітор за назвою або основний екран за замовчуванням."""
    screens = QGuiApplication.screens() or []
    target_name = str(screen_name or "").strip()
    if target_name:
        for s in screens:
            if (s.name() or "").strip() == target_name:
                return s
    return QGuiApplication.primaryScreen() or (screens[0] if screens else None)


def find_screen_for_rect(rect: QRect):
    """Знаходить монітор, у межах якого лежить центр прямокутника (або найближчий за відстанню)."""
    center = rect.center()
    screen = QGuiApplication.screenAt(center)
    if screen is not None:
        return screen
    screens = QGuiApplication.screens() or []
    if not screens:
        return QGuiApplication.primaryScreen()
    best_screen = screens[0]
    best_dist = None
    for s in screens:
        g = s.geometry()
        cx = max(g.left(), min(center.x(), g.right()))
        cy = max(g.top(), min(center.y(), g.bottom()))
        dist = (center.x() - cx) ** 2 + (center.y() - cy) ** 2
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best_screen = s
    return best_screen


def _is_emoji_char(char: str) -> bool:
    codepoint = ord(char)
    if 0x1F000 <= codepoint <= 0x1FAFF or 0x2600 <= codepoint <= 0x27BF:
        return True
    return codepoint == 0xFE0F and unicodedata.category(char) == "Mn"


def _contains_emoji_glyph(text: str) -> bool:
    """Detect emoji glyphs that color fonts render independently of the painter pen."""
    return any(_is_emoji_char(char) for char in text)


def _split_emoji_runs(text: str) -> list[tuple[int, int, bool]]:
    """Split text into contiguous `(start, end, is_emoji)` spans."""
    if not text:
        return []
    runs: list[tuple[int, int, bool]] = []
    cur_start = 0
    cur_is_emoji = _is_emoji_char(text[0])
    for idx in range(1, len(text)):
        ch = text[idx]
        is_em = True if (cur_is_emoji and ord(ch) == 0x200D) else _is_emoji_char(ch)
        if cur_is_emoji and ord(text[idx - 1]) == 0x200D:
            is_em = True
        if is_em != cur_is_emoji:
            runs.append((cur_start, idx, cur_is_emoji))
            cur_start = idx
            cur_is_emoji = is_em
    runs.append((cur_start, len(text), cur_is_emoji))
    return runs


def calc_screen_relative_offsets(rect: QRect) -> tuple[str, int, int]:
    """Повертає `(screen_name, x_offset, y_offset)` відносно монітора, на якому розташоване вікно."""
    screen = ov_attr("find_screen_for_rect", find_screen_for_rect)(rect)
    if not screen:
        return "", 0, 85
    geom = screen.geometry()
    default_center_x = geom.x() + (geom.width() - rect.width()) // 2
    x_off = rect.x() - default_center_x
    y_off = max(5, (geom.y() + geom.height()) - (rect.y() + rect.height()))
    return (screen.name() or ""), int(x_off), int(y_off)


TAG_HINT_MODES: tuple[str, ...] = (
    "emoji_dock",
    "menu_mini",
    "menu_micro",
    "menu_v_compact",
    "emoji_grid",
)
INTERACTIVE_TAG_HINT_MODES: tuple[str, ...] = TAG_HINT_MODES
TAG_HINT_MODE_LABELS: dict[str, str] = {
    "emoji_dock": "Смайлики без фону",
    "menu_mini": "Міні-список (5 рядків)",
    "menu_micro": "Мікро-список (4 рядки)",
    "menu_v_compact": "Вузький список без описів",
    "emoji_grid": "Сітка смайликів (2×4)",
}
