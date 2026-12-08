"""
core/tts/engines/omnivoice.py — Адаптер локального рушія OmniVoice (`omnivoice.cpp`).
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")

from core.text_normalizer import format_stress_marks
from core.tts.base import TTSEngineAdapter
from core.tts.specs import ENGINE_SPECS


class OmniVoiceEngine(TTSEngineAdapter):
    engine_id = "omnivoice"

    def is_installed(self, lang: Optional[str] = None) -> bool:
        _ = lang
        from core.omnivoice_tts import is_omnivoice_installed
        return is_omnivoice_installed()

    def is_loaded(self) -> bool:
        from core.omnivoice_tts import is_omnivoice_server_running
        return is_omnivoice_server_running()

    def unload(self) -> None:
        from core.omnivoice_tts import shutdown_omnivoice_tts
        shutdown_omnivoice_tts()
        if self._manager is not None:
            self._manager._warmed_models = {
                item for item in self._manager._warmed_models if item[0] != "omnivoice"
            }
        super().unload()

    def warmup(self, voice_id: str, lang: str = "") -> bool:
        _ = voice_id
        from core.omnivoice_tts import warmup_omnivoice_tts
        return bool(warmup_omnivoice_tts(lang=lang))

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        from core.omnivoice_tts import synthesize_omnivoice_tts

        mgr = self._manager
        voices = ENGINE_SPECS.get("omnivoice", {}).get("voices", [])
        voice_entry = next((v for v in voices if str(v.get("id")) == voice_id), None)
        lang = str((voice_entry or {}).get("lang") or mgr._current_lang() or "uk")
        self.touch_used()
        return synthesize_omnivoice_tts(format_stress_marks(text, "strip"), lang=lang, speed=speed)
