"""
core/tts/engines/llama_group.py — Адаптер сімейства GGUF / Kokoro-ONNX рушіїв (`qwen3_tts`, `zonos3_mini`, `kokoro_82m`, `soprano_1_1`).
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")

from core.text_normalizer import format_stress_marks
from core.tts.base import TTSEngineAdapter
from core.tts.specs import ENGINE_SPECS


class LlamaGroupEngine(TTSEngineAdapter):
    def __init__(self, engine_id: str, manager: Any = None) -> None:
        super().__init__(manager)
        self.engine_id = engine_id

    def is_installed(self, lang: Optional[str] = None) -> bool:
        eid = self.engine_id
        if eid == "qwen3_tts":
            from core.llama_tts import is_qwen3_tts_installed
            cur_lang = (
                str(lang or (self._manager._current_lang() if self._manager is not None else "") or "")
                .strip()
                .lower()
                or None
            )
            return is_qwen3_tts_installed(lang=cur_lang)
        if eid == "zonos3_mini":
            from core.llama_tts import is_zonos3_installed
            return is_zonos3_installed()
        if eid == "kokoro_82m":
            from core.llama_tts import is_kokoro_installed, resolve_kokoro_device

            if resolve_kokoro_device() == "cpu":
                from core.kokoro_onnx_tts import is_kokoro_onnx_installed
                return is_kokoro_onnx_installed()
            return is_kokoro_installed()
        if eid == "soprano_1_1":
            from core.llama_tts import is_soprano_installed
            return is_soprano_installed()
        return False

    def is_loaded(self) -> bool:
        if self.engine_id == "kokoro_82m":
            from core.llama_tts import resolve_kokoro_device
            if resolve_kokoro_device() == "cpu":
                from core.kokoro_onnx_tts import kokoro_onnx_engine
                return getattr(kokoro_onnx_engine, "_session", None) is not None
        from core.llama_tts import is_qwen3_server_running
        return is_qwen3_server_running()

    def unload(self) -> None:
        if self.engine_id == "kokoro_82m":
            from core.kokoro_onnx_tts import kokoro_onnx_engine
            kokoro_onnx_engine.unload()
        else:
            from core.llama_tts import shutdown_llama_tts
            shutdown_llama_tts()
        if self._manager is not None:
            self._manager._warmed_models = {
                item for item in self._manager._warmed_models if item[0] != self.engine_id
            }
        super().unload()

    def warmup(self, voice_id: str, lang: str = "") -> bool:
        eid = self.engine_id
        if eid == "qwen3_tts":
            from core.llama_tts import warmup_qwen3_tts
            return bool(warmup_qwen3_tts(lang=lang or None))
        if eid == "kokoro_82m":
            from core.llama_tts import resolve_kokoro_device
            if resolve_kokoro_device() == "cpu":
                self.synthesize("a.", voice_id, 1.0)
                return True
        from core.llama_tts import warmup_llama_tts
        voices = ENGINE_SPECS.get(eid, {}).get("voices", [])
        voice_entry = next((v for v in voices if str(v.get("id")) == voice_id), None)
        spk = str((voice_entry or {}).get("speaker") or "")
        return bool(warmup_llama_tts(eid, lang=lang, voice=spk))

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        mgr = self._manager
        eid = self.engine_id
        voices = ENGINE_SPECS.get(eid, {}).get("voices", [])
        voice_entry = next((v for v in voices if str(v.get("id")) == voice_id), None)

        if eid == "kokoro_82m":
            from core.llama_tts import resolve_kokoro_device, synthesize_llama_tts

            speaker = str((voice_entry or {}).get("speaker") or "af_heart")
            if resolve_kokoro_device() == "cpu":
                from core.kokoro_onnx_tts import kokoro_onnx_engine

                self.touch_used()
                return kokoro_onnx_engine.synthesize(
                    format_stress_marks(text, "strip"),
                    voice=speaker,
                    speed=speed,
                )
            lang = str((voice_entry or {}).get("lang") or mgr._current_lang() or "en")
            self.touch_used()
            return synthesize_llama_tts(
                eid,
                format_stress_marks(text, "strip"),
                lang=lang,
                voice=speaker,
                speed=speed,
            )

        if eid == "qwen3_tts":
            from core.llama_tts import synthesize_qwen3_tts

            lang = str((voice_entry or {}).get("lang") or (voice_id.rsplit("_", 1)[-1] if "_" in voice_id else "en") or "en")
            self.touch_used()
            stress_mode = "plus" if lang.strip().lower() == "ru" else "strip"
            return synthesize_qwen3_tts(format_stress_marks(text, stress_mode), lang=lang, speed=speed)

        from core.llama_tts import synthesize_llama_tts

        lang = str((voice_entry or {}).get("lang") or mgr._current_lang() or "en")
        speaker = str((voice_entry or {}).get("speaker") or "")
        self.touch_used()
        return synthesize_llama_tts(
            eid,
            format_stress_marks(text, "strip"),
            lang=lang,
            voice=speaker,
            speed=speed,
        )
