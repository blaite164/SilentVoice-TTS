"""
core/tts/engines/silero.py — Адаптер локального рушія Silero TTS v5 (PyTorch PackageImporter).
"""

from __future__ import annotations

import gc
import os
import sys
import threading
from typing import Any, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")

from core.i18n import tr
from core.text_normalizer import adapt_text_for_local_tts, format_stress_marks
from core.tts._compat import tm_ns
from core.tts.base import TTSEngineAdapter
from core.tts.specs import ENGINE_SPECS

_GLOBAL_IMPORT_LOCK = threading.RLock()


def _get_torch():
    """Лінивий потокобезпечний імпорт PyTorch (заощаджує ~7.5 с при старті програми)."""
    if "torch" not in sys.modules:
        with _GLOBAL_IMPORT_LOCK:
            import torch
            return torch
    import torch
    return torch


class SileroEngine(TTSEngineAdapter):
    engine_id = "silero"

    def is_installed(self, lang: Optional[str] = None) -> bool:
        mgr = self._manager
        if mgr is None:
            return False
        tm = tm_ns()
        eng_dir = (tm.ENGINES_DIR if tm else mgr._engines_dir) / "silero"
        if not eng_dir.exists():
            return False
        req_files = mgr.get_files_for_engine("silero")
        return bool(req_files) and all((eng_dir / fname).exists() for fname, _ in req_files)

    def is_loaded(self) -> bool:
        return bool(self._manager and self._manager._silero_cache)

    def load(self, pt_path: Any) -> Any:
        mgr = self._manager
        torch = _get_torch()
        key = str(pt_path)
        with mgr._model_lock:
            if key not in mgr._silero_cache:
                import warnings

                with mgr._import_lock:
                    with warnings.catch_warnings():
                        warnings.filterwarnings("ignore", category=SyntaxWarning)
                        warnings.filterwarnings("ignore", message="TypedStorage is deprecated")
                        importer = torch.package.PackageImporter(key)
                        model = importer.load_pickle("tts_models", "model")
                    model.to(torch.device("cpu"))
                    try:
                        phys_threads = max(2, min(8, (os.cpu_count() or 4) // 2))
                        torch.set_num_threads(phys_threads)
                        if hasattr(torch, "set_flush_denormal"):
                            torch.set_flush_denormal(True)
                    except Exception:
                        pass
                    mgr._silero_importers[key] = importer
                    mgr._silero_cache[key] = model
            return mgr._silero_cache[key]

    def unload(self) -> None:
        mgr = self._manager
        if mgr is not None:
            with mgr._model_lock:
                mgr._release_silero_cache_locked()
                mgr._warmed_models = {item for item in mgr._warmed_models if item[0] != "silero"}
            gc.collect()
        super().unload()

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        mgr = self._manager
        tm = tm_ns()
        engines_dir = tm.ENGINES_DIR if tm else mgr._engines_dir
        voices = ENGINE_SPECS["silero"]["voices"]
        v_cfg = next((v for v in voices if v["id"] == voice_id), voices[0])
        v_lang = str(v_cfg.get("lang") or "uk").strip().lower()
        pt_path = engines_dir / "silero" / v_cfg["model"]
        if not pt_path.exists():
            raise RuntimeError(
                tr(
                    "tts.err.model_not_installed",
                    "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.",
                    name="Silero",
                )
            )

        torch = _get_torch()
        key = str(pt_path)
        model = self.load(pt_path)

        synth_text = adapt_text_for_local_tts(
            text,
            v_lang,
            uk_to_ru=(v_cfg.get("model") == "v5_6_ru.pt"),
        )
        synth_text = format_stress_marks(synth_text, "plus" if v_lang in ("uk", "ru") else "strip")
        symbols = getattr(model, "symbols", None)
        if symbols:
            speakable = [ch for ch in synth_text if ch.isalnum() and ch.lower() in symbols]
            if not speakable:
                raise RuntimeError(
                    tr(
                        "tts.err.no_speakable_chars",
                        "Не вдалося озвучити текст «{text}» цією моделлю ({lang}): немає підтримуваних символів.",
                        text=text[:40],
                        lang=v_lang,
                    )
                )

        sr = 48000
        try:
            inf_ctx = torch.inference_mode() if hasattr(torch, "inference_mode") else torch.no_grad()
            with inf_ctx:
                audio_tensor = model.apply_tts(text=synth_text, speaker=v_cfg["speaker"], sample_rate=sr)
        except ValueError as ve:
            if not str(ve).strip():
                raise RuntimeError(
                    tr(
                        "tts.err.silero_empty_value_error",
                        "Модель Silero ({lang}) не змогла озвучити фразу «{text}» (відхилено символи тексту).",
                        lang=v_lang,
                        text=synth_text[:50],
                    )
                ) from ve
            raise
        samples = audio_tensor.detach().cpu().numpy().astype(np.float32).squeeze()
        if abs(speed - 1.0) > 0.04 and len(samples) > 100:
            from scipy.signal import resample

            new_len = max(1, int(len(samples) / speed))
            samples = resample(samples, new_len).astype(np.float32)
        mgr._warmed_models.add(("silero", key))
        self.touch_used()
        return samples, sr
