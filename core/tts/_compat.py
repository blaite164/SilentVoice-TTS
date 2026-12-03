"""
core/tts/_compat.py — Допоміжний модуль для прозорого доступу до простору імен core.tts_manager
(зберігає сумісність із unittest.mock.patch('core.tts_manager.<symbol>')).
"""

from __future__ import annotations

import sys
from typing import Any


def tm_ns(fallback: Any = None) -> Any:
    """Повертає завантажений модуль core.tts_manager, якщо він уже імпортований."""
    mod = sys.modules.get("core.tts_manager")
    return mod if mod is not None else fallback
