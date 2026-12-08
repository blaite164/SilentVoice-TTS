"""
core/tts/engines/holos.py — Адаптер українського ONNX рушія HolosTTS (StyleTTS2).
"""

from __future__ import annotations

import gc
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from core.lazy_import import lazy_module

np = lazy_module("numpy")

from core.config import BASE_DIR, BUNDLE_DIR
from core.i18n import tr
from core.text_normalizer import adapt_text_for_local_tts, format_stress_marks
from core.tts._compat import tm_ns
from core.tts.base import TTSEngineAdapter
from core.tts.specs import ENGINE_SPECS


class HolosEngine(TTSEngineAdapter):
    engine_id = "holos"

    def is_installed(self, lang: Optional[str] = None) -> bool:
        mgr = self._manager
        if mgr is None:
            return False
        tm = tm_ns()
        eng_dir = (tm.ENGINES_DIR if tm else mgr._engines_dir) / "holos"
        if not eng_dir.exists():
            return False
        req_files = mgr.get_files_for_engine("holos")
        return bool(req_files) and all((eng_dir / fname).exists() for fname, _ in req_files)

    def is_loaded(self) -> bool:
        return bool(self._manager and self._manager._holos_model is not None)

    @staticmethod
    def find_uk_stress_trie_path() -> Optional[Path]:
        """Знаходить data/stress.trie без імпорту пакета ukrainian_word_stress (щоб не тягнути stanza/torch)."""
        import importlib.util

        candidates: List[Path] = [
            BUNDLE_DIR / "ukrainian_word_stress" / "data" / "stress.trie",
            BASE_DIR / "ukrainian_word_stress" / "data" / "stress.trie",
        ]
        try:
            spec = importlib.util.find_spec("ukrainian_word_stress")
            if spec is not None:
                for loc in spec.submodule_search_locations or ():
                    candidates.append(Path(loc) / "data" / "stress.trie")
                if spec.origin:
                    candidates.append(Path(spec.origin).resolve().parent / "data" / "stress.trie")
        except Exception:
            pass
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def build_fast_uk_stress():
        """Миттєвий розстановщик наголосів (marisa_trie + ukrainian_accentor) без очікування stanza."""
        import warnings
        import marisa_trie  # type: ignore

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=SyntaxWarning)
            warnings.filterwarnings("ignore", message="TypedStorage is deprecated")
            import ukrainian_accentor as accentor

        dict_path = HolosEngine.find_uk_stress_trie_path()
        if dict_path is not None:
            rec_sep = b"\xff"
        else:
            from importlib import resources as pkg_resources
            from ukrainian_word_stress.tags import TAGS

            dict_path = pkg_resources.files("ukrainian_word_stress").joinpath("data/stress.trie")
            rec_sep = TAGS["Record-separator"]

        trie = marisa_trie.BytesTrie()
        trie.load(str(dict_path))
        word_re = re.compile(r"[А-Яа-яІіЇїЄєҐґ'’\u0301]+")

        def _fast_stress(s: str) -> str:
            def _rep(m: re.Match) -> str:
                w = m.group(0)
                if "\u0301" in w:
                    return w
                for cand in (w, w.lower(), w.title()):
                    if cand in trie:
                        val = trie[cand][0]
                        if rec_sep not in val:
                            res = w
                            for p in sorted((int(b) for b in val), reverse=True):
                                res = res[:p] + "\u0301" + res[p:]
                            return res
                        break
                return accentor.process(w, mode="stress")

            return word_re.sub(_rep, s)

        return _fast_stress

    def start_stanza_async(self) -> None:
        mgr = self._manager
        if mgr._holos_stanza_started or mgr._holos_stanza_stress is not None:
            return
        mgr._holos_stanza_started = True
        import importlib.util

        if importlib.util.find_spec("stanza") is None or not (Path.home() / "stanza_resources" / "uk").is_dir():
            return

        def _bg():
            try:
                from ukrainian_word_stress import Stressifier

                mgr._holos_stanza_stress = Stressifier()
            except Exception as exc:
                print(f"[Holos] Фонове завантаження stanza пропущено: {exc}", flush=True)

        threading.Thread(target=_bg, daemon=True, name="HolosStanzaBg").start()

    @staticmethod
    def apply_holos_stress_preserving_manual(text: str, stress_fn: Callable[[str], str]) -> str:
        word_pat = re.compile(r"[А-Яа-яІіЇїЄєҐґ'’\u0301]+")
        parts: List[str] = []
        last = 0
        for m in word_pat.finditer(text):
            w = m.group(0)
            if "\u0301" in w:
                prefix = text[last : m.start()]
                if prefix:
                    parts.append(stress_fn(prefix))
                parts.append(w)
                last = m.end()
        tail = text[last:]
        if tail:
            parts.append(stress_fn(tail))
        return "".join(parts)

    def load(self, bundle_dir: Path, import_ms: int = 0) -> Any:
        from concurrent.futures import ThreadPoolExecutor

        mgr = self._manager
        with mgr._import_lock:
            from holos_onnx import HolosTTS

        with mgr._model_lock:
            if mgr._holos_model is None:
                init_started = time.perf_counter()

                def _load_stress():
                    return mgr._build_fast_uk_stress()

                def _load_model():
                    return HolosTTS(
                        str(bundle_dir),
                        providers=["CPUExecutionProvider"],
                    )

                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_stress = pool.submit(_load_stress)
                    fut_model = pool.submit(_load_model)
                    mgr._holos_stress = fut_stress.result()
                    mgr._holos_model = fut_model.result()
                init_ms = int((time.perf_counter() - init_started) * 1000)
                print(f"[Holos] ONNX FP32 ініціалізація: імпорт {import_ms} мс, модель і словник {init_ms} мс", flush=True)
                self.start_stanza_async()
            return mgr._holos_model

    def unload(self) -> None:
        mgr = self._manager
        if mgr is not None:
            with mgr._model_lock:
                mgr._holos_model = None
                mgr._holos_stress = None
                mgr._warmed_models = {item for item in mgr._warmed_models if item[0] != "holos"}
            gc.collect()
        super().unload()

    def synthesize(self, text: str, voice_id: str, speed: float, **kwargs: Any) -> Tuple[np.ndarray, int]:
        mgr = self._manager
        tm = tm_ns()
        engines_dir = tm.ENGINES_DIR if tm else mgr._engines_dir
        import_started = time.perf_counter()
        with mgr._import_lock:
            from holos_onnx import HolosTTS  # noqa: F401
            from ipa_uk import ipa
        import_ms = int((time.perf_counter() - import_started) * 1000)

        voices = ENGINE_SPECS["holos"]["voices"]
        v_cfg = next((v for v in voices if v["id"] == voice_id), voices[0])
        local_dir = engines_dir / "holos"
        bundle_dir = local_dir / "onnx"
        required_bundle_files = ("encoder.onnx", "prosody.onnx", "decoder.onnx", "holos_onnx.json", "voices.npz")
        if not all((bundle_dir / name).exists() for name in required_bundle_files):
            raise RuntimeError(
                tr(
                    "tts.err.model_not_installed",
                    "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.",
                    name="HolosTTS",
                )
            )

        self.load(bundle_dir, import_ms=import_ms)

        synth_text = format_stress_marks(adapt_text_for_local_tts(text, "uk"), "combining")
        if not re.search(r"[А-Яа-яІіЇїЄєҐґ0-9]", synth_text):
            raise RuntimeError(
                tr(
                    "tts.err.no_speakable_chars",
                    "Не вдалося озвучити текст «{text}» цією моделлю ({lang}): немає підтримуваних символів.",
                    text=text[:40],
                    lang="uk",
                )
            )
        stress_fn = mgr._holos_stanza_stress or mgr._holos_stress
        if "\u0301" in synth_text:
            stressed_text = self.apply_holos_stress_preserving_manual(synth_text, stress_fn)
        else:
            stressed_text = stress_fn(synth_text)
        phonemes = ipa(stressed_text)
        inference_started = time.perf_counter()
        audio = mgr._holos_model.generate(phonemes, voice=v_cfg["speaker"], speed=float(speed))
        if not mgr._holos_first_inference_logged:
            mgr._holos_first_inference_logged = True
            inference_ms = int((time.perf_counter() - inference_started) * 1000)
            print(f"[Holos] Перший синтез ONNX FP32: {inference_ms} мс", flush=True)
        if hasattr(audio, "detach"):
            audio = audio.detach().cpu().numpy()
        samples = np.asarray(audio, dtype=np.float32).squeeze()
        sr = int(getattr(mgr._holos_model, "sample_rate", 24000))
        mgr._warmed_models.add(("holos", "holos"))
        self.touch_used()
        return samples, sr
