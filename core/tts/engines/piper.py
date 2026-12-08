"""
core/tts/engines/piper.py — Адаптер локального ONNX рушія Piper TTS.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")

from core.i18n import tr
from core.text_normalizer import (
    adapt_text_for_local_tts,
    apply_piper_uk_stress_phonemes,
    format_stress_marks,
)
from core.tts._compat import tm_ns
from core.tts.base import TTSEngineAdapter
from core.tts.specs import ENGINE_SPECS


class PiperEngine(TTSEngineAdapter):
    engine_id = "piper"

    def is_installed(self, lang: Optional[str] = None) -> bool:
        mgr = self._manager
        if mgr is None:
            return False
        tm = tm_ns()
        eng_dir = (tm.ENGINES_DIR if tm else mgr._engines_dir) / "piper"
        if not eng_dir.exists():
            return False
        req_files = mgr.get_files_for_engine("piper")
        return bool(req_files) and all((eng_dir / fname).exists() for fname, _ in req_files)

    def is_loaded(self) -> bool:
        return bool(self._manager and self._manager._piper_cache)

    def load(self, onnx_path: Any) -> Any:
        from piper.voice import PiperVoice

        mgr = self._manager
        key = str(onnx_path)
        with mgr._model_lock:
            if key not in mgr._piper_cache:
                mgr._piper_cache[key] = PiperVoice.load(key, use_cuda=False)
            return mgr._piper_cache[key]

    def unload(self) -> None:
        mgr = self._manager
        if mgr is not None:
            with mgr._model_lock:
                mgr._piper_cache.clear()
                mgr._warmed_models = {item for item in mgr._warmed_models if item[0] != "piper"}
        super().unload()

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        from piper.voice import SynthesisConfig

        mgr = self._manager
        tm = tm_ns()
        engines_dir = tm.ENGINES_DIR if tm else mgr._engines_dir
        cur_lang = mgr._current_lang()
        voices = list(ENGINE_SPECS["piper"]["voices"])
        v_cfg = next((v for v in voices if v["id"] == voice_id), None)
        if v_cfg is None:
            lang_fallback = next((v for v in voices if v.get("lang") == cur_lang), None)
            if lang_fallback is None:
                dyn_voices, _ = mgr._get_dynamic_piper_for_lang(cur_lang)
                if dyn_voices:
                    voices.extend(dyn_voices)
                lang_fallback = next((v for v in voices if v.get("lang") == cur_lang), voices[0])
            v_cfg = next((v for v in voices if v["id"] == voice_id), lang_fallback)

        onnx_path = engines_dir / "piper" / v_cfg["onnx"]
        if not onnx_path.exists():
            raise RuntimeError(
                tr(
                    "tts.err.model_not_installed",
                    "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.",
                    name="Piper",
                )
            )

        voice = self.load(onnx_path)
        v_lang = str(v_cfg.get("lang") or cur_lang).strip().lower()

        def _prepare_piper_text(raw: str) -> str:
            if v_lang == "ru":
                return format_stress_marks(raw, "combining")
            if v_lang == "uk":
                def _phonemize_uk_word(word: str) -> List[str]:
                    return [ph for sent in voice.phonemize(word) for ph in sent]

                return apply_piper_uk_stress_phonemes(raw, _phonemize_uk_word)
            return adapt_text_for_local_tts(format_stress_marks(raw, "strip"), v_lang)

        synth_text = _prepare_piper_text(text)
        length_scale = 1.0 / max(0.5, min(2.0, speed))
        syn_cfg = SynthesisConfig(speaker_id=v_cfg.get("speaker"), length_scale=length_scale)
        chunks = list(voice.synthesize(synth_text, syn_config=syn_cfg))
        if not chunks and v_lang in ("uk", "ru"):
            fallback_raw = adapt_text_for_local_tts(text, v_lang)
            fallback_text = _prepare_piper_text(fallback_raw)
            if fallback_text and fallback_text != synth_text:
                chunks = list(voice.synthesize(fallback_text, syn_config=syn_cfg))
        if not chunks:
            raise RuntimeError(
                tr(
                    "tts.err.no_speakable_chars",
                    "Не вдалося озвучити текст «{text}» цією моделлю ({lang}): немає підтримуваних символів.",
                    text=text[:40],
                    lang=v_lang,
                )
            )

        sr = int(chunks[0].sample_rate)
        arrays = [np.asarray(c.audio_float_array, dtype=np.float32) for c in chunks]
        mgr._warmed_models.add(("piper", str(onnx_path)))
        self.touch_used()
        return np.concatenate(arrays), sr
