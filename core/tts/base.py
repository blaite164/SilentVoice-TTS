"""
core/tts/base.py — Спільний контракт (абстрактний базовий клас) для всіх TTS-рушіїв SilentVoice.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import time
from typing import Any, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")


class TTSEngineAdapter(ABC):
    """Єдиний інтерфейс життєвого циклу TTS-рушія: is_installed / load / synthesize / unload."""

    engine_id: str = ""

    def __init__(self, manager: Any = None) -> None:
        self._manager = manager
        self._last_used_monotonic: float = 0.0

    def touch_used(self) -> None:
        self._last_used_monotonic = time.monotonic()

    def idle_seconds(self) -> float:
        if self._last_used_monotonic <= 0.0:
            return 0.0
        return max(0.0, time.monotonic() - self._last_used_monotonic)

    @abstractmethod
    def is_installed(self, lang: Optional[str] = None) -> bool:
        """Повертає True, якщо файли моделі та рантайму доступні локально."""

    def load(self, *args: Any, **kwargs: Any) -> Any:
        """Ліниво завантажує модель у пам'ять (або запускає локальний сервер)."""
        return None

    @abstractmethod
    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        """Синтезує мовлення у (samples_float32, sample_rate)."""

    def unload(self) -> None:
        """Вивантажує модель із пам'яті або зупиняє дочірній сервер."""
        self._last_used_monotonic = 0.0

    def is_loaded(self) -> bool:
        """Повертає True, якщо модель зараз утримується в пам'яті."""
        return False

    def warmup(self, voice_id: str, lang: str = "") -> bool:
        """Опційний попередній прогрів рушія."""
        probe = "а." if str(lang or "").strip().lower() in ("uk", "ru") else "a."
        self.synthesize(probe, voice_id, 1.0)
        return True
