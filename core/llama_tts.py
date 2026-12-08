"""
core/llama_tts.py — Local GGUF TTS runtime for Qwen3-TTS 1.7B Base.

Uses official `ggml-org/llama.cpp` Windows binaries (`llama-server.exe`
with NVIDIA CUDA or Vulkan GPU support) downloaded on-demand into
`data/engines/llama_tts` so the main executable stays compact.
"""

from __future__ import annotations

import atexit
from collections import deque
import hashlib
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional, Set, Tuple

from core.lazy_import import lazy_module

_checksums = lazy_module("core.checksums")
np = lazy_module("numpy")
requests = lazy_module("requests")
sf = lazy_module("soundfile")
zipfile = lazy_module("zipfile")

from core.config import DATA_DIR, ENGINES_DIR, SAMPLES_DIR, config
from core.i18n import tr
from core.text_normalizer import adapt_text_for_local_tts, format_stress_marks
from core.win_api import assign_process_to_kill_on_close_job, has_hardware_gpu, has_nvidia_gpu

LLAMA_TTS_DIR = ENGINES_DIR / "llama_tts"
LLAMA_TTS_EXE = LLAMA_TTS_DIR / "llama-tts.exe"
LLAMA_TTS_SERVER_EXE = LLAMA_TTS_DIR / "llama-server.exe"
LLAMA_TTS_READY_MARKER = LLAMA_TTS_DIR / "ready.marker"

LLAMA_TTS_ENGINE_IDS: Tuple[str, ...] = ("qwen3_tts", "zonos3_mini", "kokoro_82m", "soprano_1_1")
LLAMA_STREAMING_ENGINE_IDS: Tuple[str, ...] = ("qwen3_tts", "zonos3_mini")

QWEN3_TTS_DIR = ENGINES_DIR / "qwen3_tts"

# ZONOS3-Mini (ggml-org/ZONOS3-Mini-GGUF, 44.1 kHz, 43 languages, built-in voices + zero-shot cloning)
ZONOS3_DIR = ENGINES_DIR / "zonos3_mini"
ZONOS3_MODEL_FILE = "ZONOS3-Mini-Q8_0.gguf"
ZONOS3_MMPROJ_FILE = "mmproj-ZONOS3-Mini-F32.gguf"
ZONOS3_MODEL_URL = "https://huggingface.co/ggml-org/ZONOS3-Mini-GGUF/resolve/main/ZONOS3-Mini-Q8_0.gguf"
ZONOS3_MMPROJ_URL = "https://huggingface.co/ggml-org/ZONOS3-Mini-GGUF/resolve/main/mmproj-ZONOS3-Mini-F32.gguf"
ZONOS3_NORM_LANGS = frozenset(("en", "fr", "de", "es", "it", "pt", "ja", "zh", "cmn"))

# Kokoro-82M (ggml-org/Kokoro-82M-GGUF, 24 kHz, English US/UK built-in voices, CPU/GPU)
KOKORO_DIR = ENGINES_DIR / "kokoro_82m"
KOKORO_MODEL_FILE = "Kokoro-82M-F32.gguf"
KOKORO_MMPROJ_FILE = "mmproj-Kokoro-82M-F16.gguf"
KOKORO_MODEL_URL = "https://huggingface.co/ggml-org/Kokoro-82M-GGUF/resolve/main/Kokoro-82M-F32.gguf"
KOKORO_MMPROJ_URL = "https://huggingface.co/ggml-org/Kokoro-82M-GGUF/resolve/main/mmproj-Kokoro-82M-F16.gguf"

# Soprano-1.1-80M (ggml-org/Soprano-1.1-80M-GGUF, 32 kHz, ultra-fast English TTS, CPU/GPU)
SOPRANO_DIR = ENGINES_DIR / "soprano_1_1"
SOPRANO_MODEL_FILE = "Soprano-1.1-80M-Q8_0.gguf"
SOPRANO_MMPROJ_FILE = "mmproj-Soprano-1.1-80M-F16.gguf"
SOPRANO_MODEL_URL = "https://huggingface.co/ggml-org/Soprano-1.1-80M-GGUF/resolve/main/Soprano-1.1-80M-Q8_0.gguf"
SOPRANO_MMPROJ_URL = "https://huggingface.co/ggml-org/Soprano-1.1-80M-GGUF/resolve/main/mmproj-Soprano-1.1-80M-F16.gguf"
QWEN3_QUANT_SPECS: Dict[str, Dict[str, str]] = {
    "q8": {
        "id": "q8",
        "label": "Q8_0",
        "file": "Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf",
        "url": "https://huggingface.co/ggml-org/Qwen3-TTS-12Hz-1.7B-Base-GGUF/resolve/main/Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf",
    },
    "q8_ru": {
        "id": "q8_ru",
        "label": "Q8_0 (RU-Stress)",
        "file": "Qwen3-TTS-12Hz-1.7B-RU-Stress-CF-Q8_0.gguf",
        "url": "https://huggingface.co/Blaite164/Qwen3-TTS-12Hz-1.7B-RU-Stress-CF-GGUF/resolve/main/Qwen3-TTS-12Hz-1.7B-RU-Stress-CF-Q8_0.gguf",
        "sha256": "53d87a2b231abd136926ab49083a7adccbd17837e4c5236ab0d72d776d32a537",
    },
}
QWEN3_LEGACY_MODEL_FILES: Tuple[str, ...] = (
    "Qwen3-TTS-12Hz-1.7B-Base.Q5_K_M.gguf",
    "Qwen3-TTS-12Hz-1.7B-Base-Q4_K_M.gguf",
)
QWEN3_MODEL_FILE = QWEN3_QUANT_SPECS["q8"]["file"]
QWEN3_RU_MODEL_FILE = QWEN3_QUANT_SPECS["q8_ru"]["file"]
QWEN3_RU_MODEL_URL = QWEN3_QUANT_SPECS["q8_ru"]["url"]
QWEN3_RU_MODEL_SHA256 = QWEN3_QUANT_SPECS["q8_ru"]["sha256"]
QWEN3_MMPROJ_FILE = "mmproj-Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf"
QWEN3_MODEL_URL = QWEN3_QUANT_SPECS["q8"]["url"]
QWEN3_MMPROJ_URL = "https://huggingface.co/ggml-org/Qwen3-TTS-12Hz-1.7B-Base-GGUF/resolve/main/mmproj-Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf"
QWEN3_RUACCENT_DIR = QWEN3_TTS_DIR / "ruaccent"
TERATTS_RUACCENT_DIR = ENGINES_DIR / "teratts" / "ruaccent"
_QWEN3_RUACCENT_LOCK = threading.Lock()
_QWEN3_RUACCENT_MODEL: Any = None
_QWEN3_RUACCENT_DIR_LOADED: str = ""
_PLUS_CYR_VOWEL_RE = re.compile(r"\+([А-Яа-яЁё])")
QWEN3_AUTO_Q8_VRAM_GB = 9.0  # При < 9 ГБ VRAM (4/6/8 ГБ карти) пропонуємо ZONOS3-Mini чи Qwen3 Q8; при >= 9 ГБ одразу ставимо Qwen3 Q8
QWEN3_NATIVE_SR = 24000
QWEN3_CTX_SIZE = 2048
QWEN3_SUPPORTED_LANGS = frozenset(("zh", "en", "de", "it", "pt", "es", "ja", "ko", "fr", "ru"))

FALLBACK_VULKAN_ZIP_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b12608/llama-b12608-bin-win-vulkan-x64.zip"
FALLBACK_CUDA_ZIP_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b12608/llama-b12608-bin-win-cuda-12.4-x64.zip"
FALLBACK_CUDART_ZIP_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b12608/cudart-llama-bin-win-cuda-12.4-x64.zip"
FALLBACK_CPU_ZIP_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b12608/llama-b12608-bin-win-cpu-x64.zip"
CUDA_REQUIRED_DLLS = ("ggml-cuda.dll", "cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")

_REF_WAV_CACHE_DIR = DATA_DIR / "tts_cache" / "ref_wavs"
_PCM_PARAM_RE = re.compile(r"([a-zA-Z0-9_-]+)\s*=\s*([^;\s]+)")


class Qwen3SynthesisCancelledError(RuntimeError):
    """Піднімається, коли активний запит синтезу Qwen3-TTS було негайно перервано користувачем."""


def estimate_qwen3_n_predict(
    text: str,
    *,
    ref_text: str = "",
    ctx_size: int = QWEN3_CTX_SIZE,
) -> int:
    """
    Розраховує динамічний ліміт кадрів генерації (12.5 кадр/с) під довжину тексту із запасом,
    щоб модель не зависала на десятки секунд після завершення фрази при пропуску EOS.
    """
    clean = str(text or "").strip()
    if not clean:
        return 64
    n_chars = len(clean)
    n_pauses = sum(1 for ch in clean if ch in ",.;:!?—–-\n")
    est = int(math.ceil(n_chars * 2.0 + n_pauses * 8 + 64))
    clean_ref = str(ref_text or "").strip()
    ref_tokens = (320 + len(clean_ref)) if clean_ref else 0
    prompt_est = 16 + n_chars + ref_tokens
    ctx_cap = max(96, int(ctx_size) - prompt_est - 64)
    return max(96, min(1200, ctx_cap, est))


def _hidden_process_kwargs() -> Dict[str, Any]:
    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
    return {"creationflags": flags}


def is_runtime_installed() -> bool:
    return (
        LLAMA_TTS_EXE.is_file()
        and LLAMA_TTS_SERVER_EXE.is_file()
        and LLAMA_TTS_READY_MARKER.is_file()
    )


def normalize_qwen3_quant(quant: Optional[str] = None) -> str:
    """Повертає єдине підтримуване квантування Qwen3-TTS 1.7B ('q8')."""
    _ = quant
    return "q8"


def get_qwen3_model_spec(quant: Optional[str] = None, lang: Optional[str] = None) -> Dict[str, str]:
    """Повертає специфікацію GGUF-файлу (file/url/label) для Qwen3-TTS 1.7B залежно від мови."""
    _ = quant
    if str(lang or "").strip().lower() == "ru":
        return dict(QWEN3_QUANT_SPECS["q8_ru"])
    return dict(QWEN3_QUANT_SPECS[normalize_qwen3_quant(quant)])


def is_ruaccent_dir_ready(ra_dir: Path) -> bool:
    """Перевіряє, чи містить папка повний набір словників і ONNX-моделей RUAccent (turbo)."""
    dict_dir = ra_dir / "dictionary"
    nn_dir = ra_dir / "nn"
    return (
        (dict_dir / "accents.json.gz").is_file()
        and (dict_dir / "omographs.json.gz").is_file()
        and (dict_dir / "yo_words.json.gz").is_file()
        and (dict_dir / "yo_homographs.json.gz").is_file()
        and (nn_dir / "nn_omograph" / "turbo" / "model.onnx").is_file()
        and (nn_dir / "nn_accent" / "model.onnx").is_file()
    )


def resolve_qwen3_ruaccent_dir() -> Optional[Path]:
    """Повертає готову папку RUAccent (перевикористовує TeraTTS, якщо він уже встановлений)."""
    for cand in (TERATTS_RUACCENT_DIR, QWEN3_RUACCENT_DIR):
        if is_ruaccent_dir_ready(cand):
            return cand
    return None


def is_qwen3_ruaccent_installed() -> bool:
    return resolve_qwen3_ruaccent_dir() is not None


def unload_qwen3_ruaccent() -> None:
    """Звільняє кешований інстанс RUAccent для Qwen3-TTS (ru)."""
    global _QWEN3_RUACCENT_MODEL, _QWEN3_RUACCENT_DIR_LOADED
    with _QWEN3_RUACCENT_LOCK:
        acc_obj = getattr(_QWEN3_RUACCENT_MODEL, "accents", None)
        if acc_obj is not None and hasattr(acc_obj, "close"):
            try:
                acc_obj.close()
            except Exception:
                pass
        _QWEN3_RUACCENT_MODEL = None
        _QWEN3_RUACCENT_DIR_LOADED = ""


def _load_qwen3_ruaccent() -> Optional[Any]:
    """Швидко та потокобезпечно завантажує RUAccent (SQLite KV + Rust tokenizers) для Qwen3-TTS (ru)."""
    global _QWEN3_RUACCENT_MODEL, _QWEN3_RUACCENT_DIR_LOADED
    ra_dir = resolve_qwen3_ruaccent_dir()
    if ra_dir is None:
        return None
    ra_key = str(ra_dir)
    with _QWEN3_RUACCENT_LOCK:
        if _QWEN3_RUACCENT_MODEL is not None and _QWEN3_RUACCENT_DIR_LOADED == ra_key:
            return _QWEN3_RUACCENT_MODEL
        if _QWEN3_RUACCENT_MODEL is not None:
            old_acc = getattr(_QWEN3_RUACCENT_MODEL, "accents", None)
            if old_acc is not None and hasattr(old_acc, "close"):
                try:
                    old_acc.close()
                except Exception:
                    pass
            _QWEN3_RUACCENT_MODEL = None
            _QWEN3_RUACCENT_DIR_LOADED = ""

        import concurrent.futures
        import gc
        import gzip
        import json
        from core.tts.engines.teratts import TeraTTSEngine

        RUAccent = TeraTTSEngine.import_ruaccent_fast()
        db_acc = ra_dir / "accents_cache.sqlite"
        acc_gz = ra_dir / "dictionary" / "accents.json.gz"
        if (not db_acc.exists() or db_acc.stat().st_size == 0) and acc_gz.exists():
            with gzip.open(str(acc_gz)) as f:
                data = json.load(f)
            TeraTTSEngine.build_sqlite_kv(db_acc, data.items())
            del data

        dict_dir = ra_dir / "dictionary"
        nn_dir = ra_dir / "nn"
        acc = RUAccent()
        acc.tiny_mode = False
        acc.workdir = ra_key
        acc.custom_dict = {}
        acc.accents = TeraTTSEngine.make_sqlite_kv_dict(str(db_acc), overlay=acc.letters_accent)

        def _load_gz_json(path: Path) -> Any:
            with gzip.open(str(path)) as f:
                return json.load(f)

        gc_was = gc.isenabled()
        gc.disable()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                f_omog_dict = pool.submit(_load_gz_json, dict_dir / "omographs.json.gz")
                f_yo_dict = pool.submit(_load_gz_json, dict_dir / "yo_words.json.gz")
                f_yoh_dict = pool.submit(_load_gz_json, dict_dir / "yo_homographs.json.gz")
                f_omo = pool.submit(acc.omograph_model.load, str(nn_dir / "nn_omograph" / "turbo"), "CPU")
                f_acc = pool.submit(acc.accent_model.load, str(nn_dir / "nn_accent"), "CPU")
                f_yoh = pool.submit(acc.yo_homograph_model.load, str(nn_dir / "nn_yo_homograph_resolver"), "CPU")
                f_str = pool.submit(acc.stress_usage_predictor.load, str(nn_dir / "nn_stress_usage_predictor"), "CPU")
                acc.omographs = f_omog_dict.result()
                acc.omographs["коса"] = ["к+оса", "кос+а"]
                acc.yo_words = f_yo_dict.result()
                acc.yo_homographs = f_yoh_dict.result()
                f_omo.result()
                f_acc.result()
                f_yoh.result()
                f_str.result()
        finally:
            if gc_was:
                gc.enable()

        _QWEN3_RUACCENT_MODEL = acc
        _QWEN3_RUACCENT_DIR_LOADED = ra_key
        return acc


def _plus_stress_to_acute(text: str) -> str:
    """Конвертує формат наголосу `+голосна` у комбінуючий Unicode `U+0301` після голосної (`а́`)."""
    def _repl(match: re.Match[str]) -> str:
        ch = match.group(1)
        if ch in ("ё", "Ё"):
            return ch
        return ch + "\u0301"

    return _PLUS_CYR_VOWEL_RE.sub(_repl, text)


def apply_qwen3_ru_stress(text: str) -> str:
    """
    Розставляє російські наголоси `U+0301` через RUAccent для моделі `Qwen3-TTS RU-Stress`.
    Зберігає ручні наголоси користувача (`+` / `U+0301`) і ніколи не зриває синтез при збої RUAccent.
    """
    plus_text = format_stress_marks(text, "plus")
    if not re.search(r"[А-Яа-яЁё]", plus_text):
        return _plus_stress_to_acute(plus_text)
    try:
        acc = _load_qwen3_ruaccent()
    except Exception as exc:
        print(f"[Qwen3-TTS] RUAccent load failed (fallback without auto-stress): {exc}", file=sys.stderr, flush=True)
        return _plus_stress_to_acute(plus_text)
    if acc is None:
        return _plus_stress_to_acute(plus_text)
    try:
        if "+" in plus_text:
            accented = acc.process_all(plus_text, skip_regex=r"[А-Яа-яЁё]*\+[А-Яа-яЁё]+")
        else:
            accented = acc.process_all(plus_text)
        return _plus_stress_to_acute(str(accented or plus_text))
    except Exception as exc:
        print(f"[Qwen3-TTS] RUAccent process_all failed (fallback to raw stress): {exc}", file=sys.stderr, flush=True)
        return _plus_stress_to_acute(plus_text)


def should_prompt_qwen3_quant_for_vram(vram_gb: Optional[float]) -> bool:
    """
    Повертає True, якщо на ПК менше 9 ГБ відеопам'яті (або обсяг VRAM невідомий),
    щоб запропонувати вибір між ZONOS3-Mini та Qwen3-TTS 1.7B (Q8). При >= 9 ГБ VRAM одразу ставиться Qwen3 Q8.
    """
    if vram_gb is None:
        return True
    try:
        return float(vram_gb) < float(QWEN3_AUTO_Q8_VRAM_GB)
    except (TypeError, ValueError):
        return True


def find_installed_qwen3_model_file(
    preferred_quant: Optional[str] = None,
    lang: Optional[str] = None,
) -> Optional[Path]:
    """Знаходить встановлений GGUF-файл моделі Qwen3-TTS для вказаної мови (або будь-якої, якщо lang=None)."""
    _ = preferred_quant
    lang_low = str(lang or "").strip().lower()
    if lang is not None and lang_low:
        if lang_low == "ru":
            candidates: Tuple[str, ...] = (QWEN3_RU_MODEL_FILE,)
        else:
            candidates = (QWEN3_MODEL_FILE, *QWEN3_LEGACY_MODEL_FILES)
    else:
        candidates = (QWEN3_RU_MODEL_FILE, QWEN3_MODEL_FILE, *QWEN3_LEGACY_MODEL_FILES)
    seen: Set[str] = set()
    for fname in candidates:
        if not fname or fname in seen:
            continue
        seen.add(fname)
        path = QWEN3_TTS_DIR / fname
        if path.is_file():
            return path
    return None


def is_qwen3_tts_installed(lang: Optional[str] = None) -> bool:
    lang_low = str(lang or "").strip().lower()
    if not (
        is_runtime_installed()
        and (QWEN3_TTS_DIR / QWEN3_MMPROJ_FILE).is_file()
    ):
        return False
    if lang is not None and lang_low:
        if lang_low == "ru":
            return (
                (QWEN3_TTS_DIR / QWEN3_RU_MODEL_FILE).is_file()
                and is_qwen3_ruaccent_installed()
            )
        return find_installed_qwen3_model_file(lang=lang_low) is not None
    return find_installed_qwen3_model_file() is not None


def is_zonos3_installed() -> bool:
    return (
        is_runtime_installed()
        and (ZONOS3_DIR / ZONOS3_MODEL_FILE).is_file()
        and (ZONOS3_DIR / ZONOS3_MMPROJ_FILE).is_file()
    )


def is_kokoro_installed() -> bool:
    return (
        is_runtime_installed()
        and (KOKORO_DIR / KOKORO_MODEL_FILE).is_file()
        and (KOKORO_DIR / KOKORO_MMPROJ_FILE).is_file()
    )


def is_soprano_installed() -> bool:
    return (
        is_runtime_installed()
        and (SOPRANO_DIR / SOPRANO_MODEL_FILE).is_file()
        and (SOPRANO_DIR / SOPRANO_MMPROJ_FILE).is_file()
    )


def is_llama_engine_installed(engine_id: str, lang: Optional[str] = None) -> bool:
    eid = str(engine_id or "").strip()
    if eid == "qwen3_tts":
        return is_qwen3_tts_installed(lang=lang)
    if eid == "zonos3_mini":
        return is_zonos3_installed()
    if eid == "kokoro_82m":
        return is_kokoro_installed()
    if eid == "soprano_1_1":
        return is_soprano_installed()
    return False


def is_any_llama_tts_installed() -> bool:
    return (
        is_qwen3_tts_installed()
        or is_zonos3_installed()
        or is_kokoro_installed()
        or is_soprano_installed()
    )


def get_llama_engine_downloads(engine_id: str, lang: Optional[str] = None) -> list[Tuple[str, Path, str, int, int]]:
    """Повертає список файлів (url, dest_path, fname, base_pct, span_pct) для завантаження GGUF-рушія."""
    _ = lang
    eid = str(engine_id or "").strip()
    if eid == "zonos3_mini":
        return [
            (ZONOS3_MODEL_URL, ZONOS3_DIR / ZONOS3_MODEL_FILE, ZONOS3_MODEL_FILE, 25, 35),
            (ZONOS3_MMPROJ_URL, ZONOS3_DIR / ZONOS3_MMPROJ_FILE, ZONOS3_MMPROJ_FILE, 60, 39),
        ]
    if eid == "kokoro_82m":
        return [
            (KOKORO_MODEL_URL, KOKORO_DIR / KOKORO_MODEL_FILE, KOKORO_MODEL_FILE, 25, 25),
            (KOKORO_MMPROJ_URL, KOKORO_DIR / KOKORO_MMPROJ_FILE, KOKORO_MMPROJ_FILE, 50, 49),
        ]
    if eid == "soprano_1_1":
        return [
            (SOPRANO_MODEL_URL, SOPRANO_DIR / SOPRANO_MODEL_FILE, SOPRANO_MODEL_FILE, 25, 42),
            (SOPRANO_MMPROJ_URL, SOPRANO_DIR / SOPRANO_MMPROJ_FILE, SOPRANO_MMPROJ_FILE, 67, 32),
        ]
    q_spec = get_qwen3_model_spec(lang=lang)
    return [
        (q_spec["url"], QWEN3_TTS_DIR / q_spec["file"], q_spec["file"], 25, 45),
        (QWEN3_MMPROJ_URL, QWEN3_TTS_DIR / QWEN3_MMPROJ_FILE, QWEN3_MMPROJ_FILE, 70, 29),
    ]


def resolve_llama_cpp_cuda_asset_urls(
    proxies: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """Find the newest official Windows x64 CUDA 12.x llama.cpp zip URL and matching cudart zip URL."""
    try:
        resp = requests.get(
            "https://api.github.com/repos/ggml-org/llama.cpp/releases",
            params={"per_page": 8},
            proxies=proxies,
            timeout=10.0,
        )
        if resp.status_code == 200:
            releases = resp.json()
            if isinstance(releases, list):
                for rel in releases:
                    cuda_url = ""
                    cudart_url = ""
                    for asset in rel.get("assets", []) or []:
                        name = str(asset.get("name", "") or "").lower()
                        url = str(asset.get("browser_download_url", "") or "").strip()
                        if not url or not name.endswith("-x64.zip") or "bin-win-cuda-12" not in name:
                            continue
                        if name.startswith("cudart-llama-"):
                            cudart_url = url
                        elif name.startswith("llama-"):
                            cuda_url = url
                    if cuda_url:
                        _checksums.register_release_asset_hashes(rel, proxies=proxies)
                        return cuda_url, (cudart_url or FALLBACK_CUDART_ZIP_URL)
    except Exception:
        pass
    return FALLBACK_CUDA_ZIP_URL, FALLBACK_CUDART_ZIP_URL


def resolve_llama_cpp_win_asset_url(
    prefer_vulkan: bool = True,
    proxies: Optional[Dict[str, str]] = None,
    prefer_cuda: Optional[bool] = None,
) -> str:
    """Find the newest official Windows x64 zip URL containing llama-tts/llama-server."""
    if prefer_cuda:
        return resolve_llama_cpp_cuda_asset_urls(proxies=proxies)[0]
    token = "win-vulkan-x64.zip" if prefer_vulkan else "win-cpu-x64.zip"
    try:
        resp = requests.get(
            "https://api.github.com/repos/ggml-org/llama.cpp/releases",
            params={"per_page": 8},
            proxies=proxies,
            timeout=10.0,
        )
        if resp.status_code == 200:
            releases = resp.json()
            if isinstance(releases, list):
                for rel in releases:
                    for asset in rel.get("assets", []) or []:
                        name = str(asset.get("name", "") or "").lower()
                        url = str(asset.get("browser_download_url", "") or "").strip()
                        if token in name and url:
                            _checksums.register_release_asset_hashes(rel, proxies=proxies)
                            return url
    except Exception:
        pass
    return FALLBACK_VULKAN_ZIP_URL if prefer_vulkan else FALLBACK_CPU_ZIP_URL


def _extract_binaries_from_zip(zip_path: Path, target_dir: Path) -> None:
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            base_name = Path(member.filename).name
            if not base_name.lower().endswith((".exe", ".dll")):
                continue
            target = target_dir / base_name
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def install_llama_tts_runtime(
    engine_id: str,
    progress_cb: Callable[[int, str], None],
    download_fn: Callable[[str, Path, str, int, int, str], None],
    cancel_check: Callable[[], None],
    proxies: Optional[Dict[str, str]] = None,
) -> None:
    """Download and extract official llama.cpp CUDA (for NVIDIA) or Vulkan (for AMD/Intel) binaries."""
    use_cuda = has_nvidia_gpu()
    if is_runtime_installed():
        try:
            marker_txt = LLAMA_TTS_READY_MARKER.read_text(encoding="utf-8", errors="ignore").strip().lower()
        except Exception:
            marker_txt = ""
        if use_cuda:
            has_all_cuda_dlls = all((LLAMA_TTS_DIR / dll_name).is_file() for dll_name in CUDA_REQUIRED_DLLS)
            if marker_txt == "cuda-ok" and has_all_cuda_dlls:
                return
            if marker_txt == "ok" and not (LLAMA_TTS_DIR / "ggml-vulkan.dll").is_file():
                return
        else:
            if marker_txt in ("vulkan-ok", "ok"):
                return

    shutdown_llama_tts()
    LLAMA_TTS_DIR.mkdir(parents=True, exist_ok=True)
    LLAMA_TTS_READY_MARKER.unlink(missing_ok=True)

    if use_cuda:
        cuda_url, cudart_url = resolve_llama_cpp_cuda_asset_urls(proxies=proxies)
        zip_path = LLAMA_TTS_DIR / "llama_cuda_bin.zip"
        cancel_check()
        download_fn(
            cuda_url,
            zip_path,
            engine_id,
            2,
            10,
            tr("tts.dl.llama_runtime_cuda", "Завантаження рушія llama.cpp (NVIDIA CUDA)..."),
        )
        cancel_check()
        expected_cuda_sha = _checksums.get_registered_url_sha256(cuda_url)
        if expected_cuda_sha:
            _checksums.verify_file_sha256(zip_path, expected_cuda_sha, label=zip_path.name, unlink_on_error=True)
        progress_cb(12, tr("tts.dl.extract_runtime", "Розпакування бінарників llama.cpp..."))
        _extract_binaries_from_zip(zip_path, LLAMA_TTS_DIR)
        zip_path.unlink(missing_ok=True)

        need_cudart = not all(
            (LLAMA_TTS_DIR / dll_name).is_file()
            for dll_name in ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")
        )
        if need_cudart and cudart_url:
            cudart_zip = LLAMA_TTS_DIR / "cudart_bin.zip"
            cancel_check()
            download_fn(
                cudart_url,
                cudart_zip,
                engine_id,
                13,
                8,
                tr("tts.dl.llama_cudart", "Завантаження бібліотек NVIDIA CUDA Runtime..."),
            )
            cancel_check()
            expected_cudart_sha = _checksums.get_registered_url_sha256(cudart_url)
            if expected_cudart_sha:
                _checksums.verify_file_sha256(cudart_zip, expected_cudart_sha, label=cudart_zip.name, unlink_on_error=True)
            progress_cb(21, tr("tts.dl.extract_runtime", "Розпакування бінарників llama.cpp..."))
            _extract_binaries_from_zip(cudart_zip, LLAMA_TTS_DIR)
            cudart_zip.unlink(missing_ok=True)
        marker_value = "cuda-ok"
    else:
        zip_path = LLAMA_TTS_DIR / "llama_bin.zip"
        url = resolve_llama_cpp_win_asset_url(prefer_vulkan=True, proxies=proxies)
        cancel_check()
        download_fn(
            url,
            zip_path,
            engine_id,
            2,
            18,
            tr("tts.dl.llama_runtime", "Завантаження рушія llama.cpp (Vulkan GPU) (~37 МБ)..."),
        )
        cancel_check()
        expected_vulkan_sha = _checksums.get_registered_url_sha256(url)
        if expected_vulkan_sha:
            _checksums.verify_file_sha256(zip_path, expected_vulkan_sha, label=zip_path.name, unlink_on_error=True)
        progress_cb(21, tr("tts.dl.extract_runtime", "Розпакування бінарників llama.cpp..."))
        _extract_binaries_from_zip(zip_path, LLAMA_TTS_DIR)
        zip_path.unlink(missing_ok=True)
        marker_value = "vulkan-ok"

    if not (LLAMA_TTS_EXE.is_file() and LLAMA_TTS_SERVER_EXE.is_file()):
        raise RuntimeError("Downloaded llama.cpp archive does not contain llama-tts.exe / llama-server.exe")
    LLAMA_TTS_READY_MARKER.write_text(marker_value, encoding="utf-8")


def prepare_reference_wav(
    audio_path: Path,
    *,
    target_sr: int = QWEN3_NATIVE_SR,
    max_sec: float = 10.0,
) -> Path:
    """Ensure any reference audio (.wav/.mp3/.ogg/.flac) is stored as mono 16-bit WAV <= 10s (pause-aware) at target_sr."""
    if not audio_path.is_file():
        raise FileNotFoundError(f"Reference audio not found: {audio_path}")
    dst_sr = max(8000, int(target_sr))
    clamped_max_s = max(3.0, min(15.0, float(max_sec)))
    sr_tag = f"{dst_sr // 1000}k" if dst_sr % 1000 == 0 else str(dst_sr)
    st = audio_path.stat()
    digest = hashlib.sha256(
        f"{audio_path.resolve()}|{st.st_mtime_ns}|{st.st_size}|smart_{clamped_max_s:.1f}s|{sr_tag}".encode("utf-8")
    ).hexdigest()[:16]
    _REF_WAV_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached_wav = _REF_WAV_CACHE_DIR / f"ref_{digest}.wav"
    if cached_wav.is_file() and cached_wav.stat().st_size > 100:
        return cached_wav

    data, sr = sf.read(str(audio_path), dtype="float32", always_2d=False)
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    src_sr = max(1, int(sr))
    max_samples = int(src_sr * clamped_max_s)
    if len(arr) > max_samples:
        # Pause-aware trim within [max_sec - 3s, max_sec] so we avoid cutting mid-word
        win = max(1, int(src_sr * 0.08))
        hop = max(1, int(src_sr * 0.01))
        lo_i = max(int(src_sr * 2.5), int(src_sr * (clamped_max_s - 3.0)))
        hi_i = min(len(arr) - win, max_samples - win)
        cut_idx = max_samples
        if hi_i > lo_i:
            best_rms = float("inf")
            best_pos = max_samples
            for pos in range(lo_i, hi_i, hop):
                seg = arr[pos : pos + win]
                rms = float(np.sqrt(np.mean(seg * seg)))
                if rms < best_rms - 1e-6:
                    best_rms = rms
                    best_pos = pos + win // 2
            cut_idx = best_pos
        arr = arr[:cut_idx]
        fade_n = min(len(arr), int(src_sr * 0.03))
        if fade_n > 1:
            arr = arr.copy()
            arr[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
    out_sr = src_sr
    if src_sr != dst_sr and len(arr) > 0:
        from scipy.signal import resample_poly

        g = math.gcd(src_sr, dst_sr)
        arr = resample_poly(arr, dst_sr // g, src_sr // g).astype(np.float32, copy=False)
        out_sr = dst_sr
    peak = float(np.max(np.abs(arr))) if len(arr) else 0.0
    if peak > 0.98:
        arr = arr * (0.95 / peak)
    tmp_wav = cached_wav.with_suffix(".tmp.wav")
    sf.write(str(tmp_wav), arr, int(out_sr), subtype="PCM_16")
    os.replace(tmp_wav, cached_wav)
    return cached_wav


def _resolve_default_sample_for_lang(lang: str) -> Optional[Path]:
    lang_low = str(lang or "en").strip().lower()
    candidates = {
        "en": ("piper/en_amy.ogg", "silero/en_0.ogg"),
        "ru": ("silero/ru_xenia.ogg", "piper/ru_irina.ogg"),
        "de": ("piper/de_eva.ogg", "silero/de_eva.ogg"),
        "fr": ("piper/fr_siwis.ogg",),
        "es": ("piper/es_sharvard_f.ogg",),
        "pl": ("piper/pl_gosia.ogg",),
    }.get(lang_low, ("piper/en_amy.ogg",))
    for rel in candidates:
        p = SAMPLES_DIR / rel
        if p.is_file():
            return p
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _read_wav_bytes(wav_bytes: bytes) -> Tuple[np.ndarray, int]:
    import io

    data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    return arr, int(sr)


def _parse_pcm_content_type(content_type: str) -> Tuple[int, str, int, int]:
    """Parse `audio/pcm;rate=24000;encoding=float;bits=32;channels=1` headers."""
    rate = QWEN3_NATIVE_SR
    encoding = "float"
    bits = 32
    channels = 1
    for key, raw_val in _PCM_PARAM_RE.findall(str(content_type or "")):
        k = key.strip().lower()
        v = raw_val.strip().strip('"').lower()
        if k == "rate":
            try:
                rate = max(1, int(v))
            except ValueError:
                pass
        elif k == "encoding":
            encoding = v
        elif k == "bits":
            try:
                bits = int(v)
            except ValueError:
                pass
        elif k == "channels":
            try:
                channels = max(1, int(v))
            except ValueError:
                pass
    return rate, encoding, bits, channels


def _pcm_bytes_to_float32(raw_bytes: bytes, encoding: str, bits: int, channels: int) -> np.ndarray:
    sample_bytes = 2 if (encoding == "signed-int" and bits == 16) else 4
    frame_bytes = sample_bytes * max(1, int(channels))
    usable = (len(raw_bytes) // frame_bytes) * frame_bytes
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    view = memoryview(raw_bytes)[:usable]
    if sample_bytes == 2:
        arr = np.frombuffer(view, dtype="<i2").astype(np.float32) / 32768.0
    else:
        arr = np.frombuffer(view, dtype="<f4").copy()
    if channels > 1:
        arr = arr.reshape(-1, channels).mean(axis=1, dtype=np.float32)
    return arr


def _decode_audio_response(raw_bytes: bytes, content_type: str) -> Tuple[np.ndarray, int]:
    ct_low = str(content_type or "").lower()
    if "audio/pcm" in ct_low:
        sr, encoding, bits, channels = _parse_pcm_content_type(ct_low)
        return _pcm_bytes_to_float32(raw_bytes, encoding, bits, channels), sr
    return _read_wav_bytes(raw_bytes)


def _decode_llama_tts_failure(res: subprocess.CompletedProcess, engine_name: str) -> str:
    tail = (res.stderr or res.stdout or "").strip()
    if len(tail) > 500:
        tail = tail[-500:]
    return tail or f"{engine_name} exited with code {res.returncode}"


def _force_close_socket(sock: Any) -> None:
    """Force-abort an in-flight blocking socket immediately on Windows (even with makefile refs)."""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    real_close = getattr(sock, "_real_close", None)
    if callable(real_close):
        try:
            real_close()
            return
        except OSError:
            pass
    try:
        sock.close()
    except OSError:
        pass


def _build_qwen3_http_session(manager: "_Qwen3ServerManager") -> Any:
    """Ліниво створює HTTP-сесію llama-server із відстеженням сокетів для миттєвої зупинки."""
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection

    class _TrackedHTTPConnection(HTTPConnection):
        def connect(conn_self) -> None:
            super().connect()
            manager._register_current_thread_socket(conn_self.sock)

        def endheaders(conn_self, *args, **kwargs) -> None:
            manager._register_current_thread_socket(conn_self.sock)
            super().endheaders(*args, **kwargs)

        def close(conn_self) -> None:
            manager._unregister_socket(conn_self.sock)
            super().close()

    class _CancellableHTTPAdapter(HTTPAdapter):
        def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
            pool = super().get_connection_with_tls_context(request, verify, proxies=proxies, cert=cert)
            pool.ConnectionCls = _TrackedHTTPConnection
            return pool

    sess = requests.Session()
    sess.mount("http://", _CancellableHTTPAdapter())
    return sess


class _Qwen3ServerManager:
    """Manages a persistent `llama-server.exe` process for Qwen3-TTS (0.6B and 1.7B)."""

    IDLE_UNLOAD_SEC = 30.0

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._startup_lock = threading.Lock()
        self._req_lock = threading.Lock()
        self._req_local = threading.local()
        self._proc: Optional[subprocess.Popen] = None
        self._port: int = 0
        self._device_mode: str = ""
        self._engine_id: str = ""
        self._model_path: str = ""
        self._target_engine_id: str = "qwen3_tts"
        self._start_gen: int = 0
        self._cancel_gen: int = 0
        self._warmed_port: int = 0
        self._active_user_requests: int = 0
        self._active_sockets: Dict[int, Tuple[Set[Any], bool]] = {}
        self._active_responses: Dict[int, Tuple[Any, bool]] = {}
        self._session_lock = threading.Lock()
        self._session_obj: Any = None
        self._stderr_tail: deque[str] = deque(maxlen=30)
        self._idle_timer: Optional[threading.Timer] = None
        self._idle_timeout_sec: float = self.IDLE_UNLOAD_SEC
        self._ref_bytes_cache: Tuple[str, bytes] = ("", b"")

    @property
    def _session(self) -> Any:
        if self._session_obj is None:
            with self._session_lock:
                if self._session_obj is None:
                    self._session_obj = _build_qwen3_http_session(self)
        return self._session_obj

    @_session.setter
    def _session(self, value: Any) -> None:
        self._session_obj = value

    def _register_current_thread_socket(self, sock: Any) -> None:
        if sock is None or not getattr(self._req_local, "active", False):
            return
        tid = threading.get_ident()
        is_warmup = bool(getattr(self._req_local, "is_warmup", False))
        with self._req_lock:
            entry = self._active_sockets.get(tid)
            if entry is None:
                self._active_sockets[tid] = ({sock}, is_warmup)
            else:
                entry[0].add(sock)

    def _unregister_socket(self, sock: Any) -> None:
        if sock is None:
            return
        with self._req_lock:
            empty_tids = []
            for tid, (socks, _is_w) in self._active_sockets.items():
                socks.discard(sock)
                if not socks:
                    empty_tids.append(tid)
            for tid in empty_tids:
                self._active_sockets.pop(tid, None)

    def _clear_thread_tracking(self, tid: int) -> None:
        with self._req_lock:
            self._active_sockets.pop(tid, None)
            self._active_responses.pop(tid, None)

    def cancel_active(self, *, only_warmup: bool = False) -> None:
        """Immediately abort active /tts HTTP requests and sockets so llama-server halts GPU work."""
        socks_to_close = []
        resps_to_close = []
        with self._req_lock:
            if not only_warmup:
                self._cancel_gen += 1
            for tid, (socks, is_w) in list(self._active_sockets.items()):
                if only_warmup and not is_w:
                    continue
                socks_to_close.extend(socks)
                self._active_sockets.pop(tid, None)
            for tid, (resp, is_w) in list(self._active_responses.items()):
                if only_warmup and not is_w:
                    continue
                resps_to_close.append(resp)
                self._active_responses.pop(tid, None)
        for sock in socks_to_close:
            _force_close_socket(sock)
        for resp in resps_to_close:
            try:
                resp.close()
            except Exception:
                pass

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            try:
                self._idle_timer.cancel()
            except Exception:
                pass
            self._idle_timer = None

    def _is_qwen3_selected_in_config(self) -> bool:
        active = str(config.get("active_engine", "") or "").strip()
        fallback = str(config.get("fallback_engine", "") or "").strip()
        cur_eng = self._engine_id or "qwen3_tts"
        return active == cur_eng or fallback == cur_eng

    def _on_idle_timeout(self) -> None:
        if self._is_qwen3_selected_in_config():
            return
        with self._req_lock:
            if self._active_user_requests > 0:
                self._reset_idle_timer()
                return
        self.stop()

    def _reset_idle_timer(self) -> None:
        with self._lock:
            self._cancel_idle_timer()
            if self._proc is None or self._proc.poll() is not None or self._idle_timeout_sec <= 0:
                return
            if self._is_qwen3_selected_in_config():
                return
            t = threading.Timer(self._idle_timeout_sec, self._on_idle_timeout)
            t.daemon = True
            t.name = "Qwen3IdleUnload"
            self._idle_timer = t
            t.start()

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        pipe = proc.stderr
        if pipe is None:
            return
        try:
            for raw_line in iter(pipe.readline, b""):
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr_tail.append(line)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def stop(self, *, _bump_cancel: bool = True) -> None:
        if _bump_cancel:
            self.cancel_active(only_warmup=False)
        else:
            self.cancel_active(only_warmup=True)
        with self._lock:
            self._start_gen += 1
            self._warmed_port = 0
            self._cancel_idle_timer()
            proc = self._proc
            self._proc = None
            self._port = 0
            self._device_mode = ""
            self._engine_id = ""
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

    def _wait_ready(
        self,
        proc: subprocess.Popen,
        port: int,
        timeout: float = 90.0,
        start_gen: Optional[int] = None,
    ) -> None:
        deadline = time.monotonic() + timeout
        url = f"http://127.0.0.1:{port}/health"
        while time.monotonic() < deadline:
            if start_gen is not None and (self._start_gen != start_gen or self._proc is not proc):
                raise RuntimeError("Qwen3-TTS server startup cancelled")
            if proc.poll() is not None:
                tail = " | ".join(self._stderr_tail)[-300:]
                suffix = f": {tail}" if tail else ""
                raise RuntimeError(f"Qwen3-TTS server exited early (code {proc.returncode}){suffix}")
            try:
                r = self._session.get(url, timeout=0.6)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.15)
        raise RuntimeError("Timed out waiting for Qwen3-TTS server startup")

    @staticmethod
    def _resolve_engine_files(eng_id: str, lang: str = "") -> Tuple[Path, Path, str]:
        if eng_id == "zonos3_mini":
            if not is_zonos3_installed():
                raise RuntimeError(
                    tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="ZONOS3-Mini")
                )
            return ZONOS3_DIR / ZONOS3_MODEL_FILE, ZONOS3_DIR / ZONOS3_MMPROJ_FILE, "ZONOS3-Mini"
        if eng_id == "kokoro_82m":
            if not is_kokoro_installed():
                raise RuntimeError(
                    tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="Kokoro-82M")
                )
            return KOKORO_DIR / KOKORO_MODEL_FILE, KOKORO_DIR / KOKORO_MMPROJ_FILE, "Kokoro-82M"
        if eng_id == "soprano_1_1":
            if not is_soprano_installed():
                raise RuntimeError(
                    tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="Soprano-1.1-80M")
                )
            return SOPRANO_DIR / SOPRANO_MODEL_FILE, SOPRANO_DIR / SOPRANO_MMPROJ_FILE, "Soprano-1.1-80M"
        eff_lang = str(lang or "").strip().lower() or None
        if not is_qwen3_tts_installed(lang=eff_lang):
            raise RuntimeError(
                tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="Qwen3-TTS")
            )
        default_file = QWEN3_RU_MODEL_FILE if eff_lang == "ru" else QWEN3_MODEL_FILE
        model_path = find_installed_qwen3_model_file(lang=eff_lang) or (QWEN3_TTS_DIR / default_file)
        return model_path, QWEN3_TTS_DIR / QWEN3_MMPROJ_FILE, "Qwen3-TTS"

    def ensure_started(self, device_mode: str, engine_id: Optional[str] = None, lang: str = "") -> int:
        with self._startup_lock:
            with self._lock:
                eng_id = str(engine_id or self._target_engine_id or "qwen3_tts").strip() or "qwen3_tts"
                model_path, mmproj_path, _title = self._resolve_engine_files(eng_id, lang=lang)
                eff_device = "cpu" if (device_mode == "cpu" or (eng_id == "soprano_1_1" and not has_hardware_gpu())) else "gpu"

                if (
                    self._proc is not None
                    and self._proc.poll() is None
                    and self._device_mode == eff_device
                    and self._engine_id == eng_id
                    and self._model_path == str(model_path)
                    and self._port > 0
                ):
                    return self._port
                self.stop(_bump_cancel=False)
                self._stderr_tail.clear()
                port = _pick_free_port()
                ngl = "0" if eff_device == "cpu" else "99"
                threads = str(max(2, (os.cpu_count() or 8) // 2))
                ctx_size = 512 if eng_id in ("soprano_1_1", "kokoro_82m") else QWEN3_CTX_SIZE
                cmd = [
                    str(LLAMA_TTS_SERVER_EXE),
                    "--host", "127.0.0.1",
                    "--port", str(port),
                    "-m", str(model_path),
                    "-mm", str(mmproj_path),
                    "-ngl", ngl,
                    "-t", threads,
                    "-c", str(ctx_size),
                    "-np", "1",
                    "-fa", "on",
                ]
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(LLAMA_TTS_DIR),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    **_hidden_process_kwargs(),
                )
                assign_process_to_kill_on_close_job(proc)
                self._proc = proc
                self._port = 0
                self._device_mode = eff_device
                self._engine_id = eng_id
                self._model_path = str(model_path)
                my_gen = self._start_gen
                threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True, name="LlamaTTSStderrDrain").start()

            try:
                self._wait_ready(proc, port, timeout=90.0, start_gen=my_gen)
            except Exception:
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
                        self._port = 0
                        self._device_mode = ""
                        self._engine_id = ""
                try:
                    proc.kill()
                except Exception:
                    pass
                raise

            with self._lock:
                if self._proc is not proc or self._start_gen != my_gen:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    raise RuntimeError("Llama-TTS server stopped during startup")
                self._port = port
                self._warmed_port = 0
                self._reset_idle_timer()
                return port

    def _get_ref_wav_bytes(self, ref_wav: Path) -> bytes:
        ref_key = str(ref_wav)
        if self._ref_bytes_cache[0] == ref_key and self._ref_bytes_cache[1]:
            return self._ref_bytes_cache[1]
        raw = ref_wav.read_bytes()
        self._ref_bytes_cache = (ref_key, raw)
        return raw

    def _build_tts_request_kwargs(
        self,
        text: str,
        lang: str,
        ref_wav: Optional[Path],
        ref_text: str,
        *,
        n_predict: Optional[int],
        stream: bool,
        voice: str = "",
        use_lang: bool = True,
        speed: Optional[float] = None,
        temperature: Optional[float] = None,
    ) -> Dict[str, Any]:
        clean_ref_text = str(ref_text or "").strip()
        clean_voice = str(voice or "").strip()
        eff_speed = float(speed) if (speed is not None and abs(float(speed) - 1.0) > 0.04) else None
        if ref_wav is not None and ref_wav.is_file():
            wav_bytes = self._get_ref_wav_bytes(ref_wav)
            form_data: Dict[str, str] = {
                "input": text,
                "response_format": "pcm",
                "stream": "true" if stream else "false",
            }
            if use_lang and lang:
                form_data["lang"] = lang
            if clean_voice:
                form_data["voice"] = clean_voice
            if n_predict is not None:
                form_data["n_predict"] = str(int(n_predict))
            if clean_ref_text:
                form_data["speaker_ref_text"] = clean_ref_text
            if eff_speed is not None:
                form_data["speed"] = f"{max(0.5, min(2.0, eff_speed)):.3f}"
            if temperature is not None:
                form_data["temperature"] = f"{max(0.0, float(temperature)):.3f}"
            return {
                "data": form_data,
                "files": {"speaker_ref": ("ref.wav", wav_bytes, "audio/wav")},
            }
        payload: Dict[str, Any] = {
            "input": text,
            "response_format": "pcm",
            "stream": bool(stream),
        }
        if use_lang and lang:
            payload["lang"] = lang
        if clean_voice:
            payload["voice"] = clean_voice
        if n_predict is not None:
            payload["n_predict"] = int(n_predict)
        if eff_speed is not None:
            payload["speed"] = round(max(0.5, min(2.0, eff_speed)), 3)
        if temperature is not None:
            payload["temperature"] = round(max(0.0, float(temperature)), 3)
        return {"json": payload}

    def _is_cancelled(self, my_cancel_gen: int) -> bool:
        with self._req_lock:
            return self._cancel_gen != my_cancel_gen

    def warmup_inference(
        self,
        *,
        port: int,
        ref_wav: Optional[Path],
        lang: str,
        ref_text: str = "",
        voice: str = "",
        use_lang: bool = True,
        n_predict: Optional[int] = 2,
    ) -> bool:
        """Run a tiny warmup /tts request to compile GPU shaders/graphs before first phrase."""
        if port <= 0:
            return False
        with self._req_lock:
            if self._warmed_port == port or self._active_user_requests > 0:
                return False
        tid = threading.get_ident()
        self._req_local.active = True
        self._req_local.is_warmup = True
        resp = None
        try:
            req_kwargs = self._build_tts_request_kwargs(
                "a.",
                lang,
                ref_wav,
                ref_text,
                n_predict=n_predict,
                stream=False,
                voice=voice,
                use_lang=use_lang,
            )
            resp = self._session.post(
                f"http://127.0.0.1:{port}/tts",
                timeout=30.0,
                **req_kwargs,
            )
            with self._req_lock:
                self._active_responses[tid] = (resp, True)
            ok = getattr(resp, "status_code", 0) == 200
            if ok:
                with self._req_lock:
                    self._warmed_port = port
            return ok
        except Exception:
            return False
        finally:
            self._req_local.active = False
            self._req_local.is_warmup = False
            self._clear_thread_tracking(tid)
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            self._reset_idle_timer()

    def synthesize(
        self,
        text: str,
        lang: str,
        ref_wav: Optional[Path],
        ref_text: str,
        device_mode: str,
        engine_id: str = "qwen3_tts",
        *,
        voice: str = "",
        use_lang: bool = True,
        include_n_predict: bool = True,
        n_predict_fps: float = 12.5,
        speed: Optional[float] = None,
        temperature: Optional[float] = None,
    ) -> Tuple[np.ndarray, int]:
        self.cancel_active(only_warmup=True)
        with self._req_lock:
            my_cancel_gen = self._cancel_gen
            self._active_user_requests += 1
        tid = threading.get_ident()
        resp = None
        try:
            self._target_engine_id = engine_id
            try:
                port = self.ensure_started(device_mode, engine_id=engine_id, lang=lang)
            finally:
                self._target_engine_id = "qwen3_tts"
            if self._is_cancelled(my_cancel_gen):
                raise Qwen3SynthesisCancelledError("Llama-TTS synthesis cancelled")

            n_predict: Optional[int] = None
            if include_n_predict:
                scale = max(1.0, float(n_predict_fps) / 12.5)
                base_n = estimate_qwen3_n_predict(text, ref_text=ref_text, ctx_size=QWEN3_CTX_SIZE)
                n_predict = base_n if abs(scale - 1.0) < 0.01 else min(1400, int(math.ceil(base_n * scale)))
            req_kwargs = self._build_tts_request_kwargs(
                text,
                lang,
                ref_wav,
                ref_text,
                n_predict=n_predict,
                stream=False,
                voice=voice,
                use_lang=use_lang,
                speed=speed,
                temperature=temperature,
            )
            self._req_local.active = True
            self._req_local.is_warmup = False
            try:
                resp = self._session.post(
                    f"http://127.0.0.1:{port}/tts",
                    timeout=120.0,
                    **req_kwargs,
                )
            except Exception as exc:
                if self._is_cancelled(my_cancel_gen):
                    raise Qwen3SynthesisCancelledError("Llama-TTS synthesis cancelled") from exc
                raise

            with self._req_lock:
                self._active_responses[tid] = (resp, False)
            if self._is_cancelled(my_cancel_gen):
                raise Qwen3SynthesisCancelledError("Llama-TTS synthesis cancelled")
            if resp.status_code != 200:
                raise RuntimeError(f"Llama-TTS server error ({resp.status_code}): {resp.text[:300]}")
            with self._req_lock:
                self._warmed_port = port
            headers = getattr(resp, "headers", None)
            content_type = str(headers.get("Content-Type", "") or "") if hasattr(headers, "get") else ""
            return _decode_audio_response(resp.content, content_type)
        finally:
            self._req_local.active = False
            self._req_local.is_warmup = False
            self._clear_thread_tracking(tid)
            with self._req_lock:
                self._active_user_requests = max(0, self._active_user_requests - 1)
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            self._reset_idle_timer()

    def synthesize_stream(
        self,
        text: str,
        lang: str,
        ref_wav: Optional[Path],
        ref_text: str,
        device_mode: str,
        engine_id: str = "qwen3_tts",
        *,
        voice: str = "",
        use_lang: bool = True,
        include_n_predict: bool = True,
        n_predict_fps: float = 12.5,
        speed: Optional[float] = None,
        temperature: Optional[float] = None,
    ) -> Iterator[Tuple[np.ndarray, int]]:
        """Stream raw float32 PCM audio chunks from llama-server /tts as soon as frames decode."""
        self.cancel_active(only_warmup=True)
        with self._req_lock:
            my_cancel_gen = self._cancel_gen
            self._active_user_requests += 1
        tid = threading.get_ident()
        resp = None
        try:
            self._target_engine_id = engine_id
            try:
                port = self.ensure_started(device_mode, engine_id=engine_id, lang=lang)
            finally:
                self._target_engine_id = "qwen3_tts"
            if self._is_cancelled(my_cancel_gen):
                raise Qwen3SynthesisCancelledError("Llama-TTS synthesis cancelled")

            n_predict: Optional[int] = None
            if include_n_predict:
                scale = max(1.0, float(n_predict_fps) / 12.5)
                base_n = estimate_qwen3_n_predict(text, ref_text=ref_text, ctx_size=QWEN3_CTX_SIZE)
                n_predict = base_n if abs(scale - 1.0) < 0.01 else min(1400, int(math.ceil(base_n * scale)))
            req_kwargs = self._build_tts_request_kwargs(
                text,
                lang,
                ref_wav,
                ref_text,
                n_predict=n_predict,
                stream=True,
                voice=voice,
                use_lang=use_lang,
                speed=speed,
                temperature=temperature,
            )
            self._req_local.active = True
            self._req_local.is_warmup = False
            try:
                resp = self._session.post(
                    f"http://127.0.0.1:{port}/tts",
                    timeout=120.0,
                    stream=True,
                    **req_kwargs,
                )
            except Exception as exc:
                if self._is_cancelled(my_cancel_gen):
                    raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled") from exc
                raise

            with self._req_lock:
                self._active_responses[tid] = (resp, False)
            if self._is_cancelled(my_cancel_gen):
                raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled")
            if resp.status_code != 200:
                raise RuntimeError(f"Qwen3-TTS server error ({resp.status_code}): {resp.text[:300]}")
            with self._req_lock:
                self._warmed_port = port

            headers = getattr(resp, "headers", None)
            content_type = str(headers.get("Content-Type", "") or "") if hasattr(headers, "get") else ""
            if "audio/pcm" not in content_type.lower() or not hasattr(resp, "iter_content"):
                samples, sr = _decode_audio_response(resp.content, content_type)
                if len(samples) > 0:
                    yield samples, sr
                return

            sr, encoding, bits, channels = _parse_pcm_content_type(content_type)
            sample_bytes = 2 if (encoding == "signed-int" and bits == 16) else 4
            frame_bytes = sample_bytes * max(1, int(channels))
            carry = bytearray()
            try:
                for raw_part in resp.iter_content(chunk_size=32768):
                    if self._is_cancelled(my_cancel_gen):
                        raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled")
                    if not raw_part:
                        continue
                    carry.extend(raw_part)
                    usable = (len(carry) // frame_bytes) * frame_bytes
                    if usable <= 0:
                        continue
                    chunk_bytes = bytes(carry[:usable])
                    del carry[:usable]
                    arr = _pcm_bytes_to_float32(chunk_bytes, encoding, bits, channels)
                    if len(arr) > 0:
                        yield arr, sr
            except Qwen3SynthesisCancelledError:
                raise
            except Exception as exc:
                if self._is_cancelled(my_cancel_gen):
                    raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled") from exc
                raise
        finally:
            self._req_local.active = False
            self._req_local.is_warmup = False
            self._clear_thread_tracking(tid)
            with self._req_lock:
                self._active_user_requests = max(0, self._active_user_requests - 1)
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            self._reset_idle_timer()


_qwen3_server = _Qwen3ServerManager()
atexit.register(_qwen3_server.stop)


def is_qwen3_server_running() -> bool:
    return _qwen3_server.is_running()


def cancel_qwen3_synthesis() -> None:
    """Immediately cancel any active Qwen3-TTS HTTP synthesis request."""
    _qwen3_server.cancel_active(only_warmup=False)


def shutdown_llama_tts() -> None:
    _qwen3_server.stop()
    unload_qwen3_ruaccent()


def _resolve_qwen3_warmup_lang() -> str:
    active_voice = str(config.get("active_voice", "") or "").strip().lower()
    if active_voice.startswith("qwen3_") and "_" in active_voice:
        cand = active_voice.rsplit("_", 1)[-1]
        if cand in QWEN3_SUPPORTED_LANGS:
            return cand
    app_lang = str(config.get("app_language", "en") or "en").strip().lower()
    if app_lang in QWEN3_SUPPORTED_LANGS:
        return app_lang
    return "en"


def _resolve_qwen3_reference(lang: str) -> Tuple[Optional[Path], str]:
    ref_raw = str(config.get("qwen3_tts_ref_path", "") or "").strip()
    ref_text = str(config.get("qwen3_tts_ref_text", "") or "").strip()
    ref_wav: Optional[Path] = None
    if ref_raw and Path(ref_raw).is_file():
        ref_wav = prepare_reference_wav(Path(ref_raw))
    else:
        default_sample = _resolve_default_sample_for_lang(lang)
        if default_sample is not None:
            ref_wav = prepare_reference_wav(default_sample)
            ref_text = ""
    return ref_wav, ref_text


def warmup_qwen3_tts(lang: Optional[str] = None) -> bool:
    warmup_lang = str(lang or "").strip().lower() or _resolve_qwen3_warmup_lang()
    if not is_qwen3_tts_installed(lang=warmup_lang):
        return False
    ref_wav: Optional[Path] = None
    ref_text = ""
    try:
        ref_wav, ref_text = _resolve_qwen3_reference(warmup_lang)
    except Exception:
        pass
    if warmup_lang == "ru":
        try:
            _load_qwen3_ruaccent()
        except Exception as exc:
            print(f"[TTSWarmup] Qwen3-TTS RUAccent warmup failed: {exc}", file=sys.stderr, flush=True)
    try:
        port = _qwen3_server.ensure_started("gpu", engine_id="qwen3_tts", lang=warmup_lang)
    except Exception as exc:
        print(f"[TTSWarmup] Qwen3-TTS server startup failed: {exc}", file=sys.stderr, flush=True)
        return False
    try:
        warmed = _qwen3_server.warmup_inference(
            port=port,
            ref_wav=ref_wav,
            lang=warmup_lang,
            ref_text=ref_text,
        )
        return bool(warmed or _qwen3_server._warmed_port == port)
    except Qwen3SynthesisCancelledError:
        return False
    except Exception as exc:
        print(f"[TTSWarmup] Qwen3-TTS warmup inference failed: {exc}", file=sys.stderr, flush=True)
        return False


def _prepare_qwen3_text(text: str, lang_code: str) -> str:
    if lang_code == "ru":
        # Зберігаємо ручні наголоси користувача (+ / U+0301), решту розставить RUAccent -> U+0301
        preserved = format_stress_marks(text, "plus")
        adapted = adapt_text_for_local_tts(preserved, lang_code, uk_to_ru=True)
        return apply_qwen3_ru_stress(adapted)
    return adapt_text_for_local_tts(format_stress_marks(text, "strip"), lang_code, uk_to_ru=False)


def synthesize_qwen3_tts(
    text: str,
    lang: str,
    speed: float = 1.0,
) -> Tuple[np.ndarray, int]:
    lang_code = str(lang or "en").strip().lower() or "en"
    if not is_qwen3_tts_installed(lang=lang_code):
        raise RuntimeError(tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="Qwen3-TTS"))

    ref_wav, ref_text = _resolve_qwen3_reference(lang_code)
    adapted_text = _prepare_qwen3_text(text, lang_code)
    samples, sr = _qwen3_server.synthesize(adapted_text, lang_code, ref_wav, ref_text, "gpu")

    if abs(speed - 1.0) > 0.04 and len(samples) > 100:
        from scipy.signal import resample

        new_len = max(1, int(len(samples) / speed))
        samples = resample(samples, new_len).astype(np.float32)
    return samples, sr


def synthesize_qwen3_tts_stream(
    text: str,
    lang: str,
    speed: float = 1.0,
) -> Iterator[Tuple[np.ndarray, int]]:
    lang_code = str(lang or "en").strip().lower() or "en"
    if not is_qwen3_tts_installed(lang=lang_code):
        raise RuntimeError(tr("tts.err.model_not_installed", "Модель {name} не встановлена. Натисніть «Встановити» у списку локальних TTS.", name="Qwen3-TTS"))

    if abs(speed - 1.0) > 0.04:
        samples, sr = synthesize_qwen3_tts(text, lang=lang_code, speed=speed)
        if len(samples) > 0:
            yield samples, sr
        return

    ref_wav, ref_text = _resolve_qwen3_reference(lang_code)
    adapted_text = _prepare_qwen3_text(text, lang_code)
    yield from _qwen3_server.synthesize_stream(adapted_text, lang_code, ref_wav, ref_text, "gpu")


def is_llama_server_running() -> bool:
    return _qwen3_server.is_running()


def _resolve_optional_ref_wav(
    engine_id: str,
    lang: str,
    fallback_to_default_sample: bool = False,
    *,
    target_sr: int = QWEN3_NATIVE_SR,
) -> Optional[Path]:
    ref_raw = str(config.get(f"{engine_id}_ref_path", "") or "").strip()
    if ref_raw and Path(ref_raw).is_file():
        return prepare_reference_wav(Path(ref_raw), target_sr=target_sr)
    if fallback_to_default_sample:
        sample = _resolve_default_sample_for_lang(lang)
        if sample is not None:
            return prepare_reference_wav(sample, target_sr=target_sr)
    return None


def resolve_kokoro_device() -> str:
    """Автоматично обирає пристрій для Kokoro-82M ('gpu' для GGUF за наявності GPU або 'cpu' для ONNX FP32)."""
    return "gpu" if has_hardware_gpu() else "cpu"


def resolve_soprano_device() -> str:
    """Автоматично обирає пристрій для Soprano-1.1-80M ('gpu' за наявності GPU або 'cpu')."""
    return "gpu" if has_hardware_gpu() else "cpu"


def _resolve_llama_call_params(
    engine_id: str,
    text: str,
    lang: str,
    voice: str,
) -> Tuple[str, str, Optional[Path], str, str, bool, bool, float]:
    """Повертає (clean_text, req_lang, ref_wav, req_voice, device_mode, use_lang, include_n_predict, fps)."""
    eid = str(engine_id or "").strip()
    clean_text = str(text or "").strip()
    lang_code = str(lang or "en").strip().lower() or "en"
    clean_voice = str(voice or "").strip()

    if eid == "zonos3_mini":
        ref_wav = _resolve_optional_ref_wav("zonos3_mini", lang_code, fallback_to_default_sample=False)
        req_voice = "" if ref_wav is not None else clean_voice
        adapted = adapt_text_for_local_tts(clean_text, lang_code, uk_to_ru=(lang_code == "ru"))
        # Завжди передаємо код мови (вкл. uk/ru/pl), інакше при порожньому lang шаблон ZONOS3 вмикає англійську нормалізацію чисел!
        return adapted, lang_code, ref_wav, req_voice, "gpu", True, True, 15.0

    if eid == "kokoro_82m":
        # У Kokoro 'b*' — British English (en-gb), 'a*' — American English (en-us); працює на GPU
        req_voice = clean_voice or "af_heart"
        req_lang = "en-gb" if req_voice.startswith("b") else "en-us"
        return adapt_text_for_local_tts(clean_text, "en"), req_lang, None, req_voice, "gpu", True, False, 12.5

    if eid == "soprano_1_1":
        return adapt_text_for_local_tts(clean_text, "en"), "", None, "", resolve_soprano_device(), False, False, 12.5

    raise RuntimeError(f"Unsupported llama.cpp TTS engine: {eid}")


def warmup_llama_tts(engine_id: str, lang: str = "", voice: str = "") -> bool:
    eid = str(engine_id or "").strip()
    if eid == "qwen3_tts":
        return warmup_qwen3_tts()
    if eid == "kokoro_82m" and resolve_kokoro_device() == "cpu":
        return True
    eff_lang = str(lang or config.get("app_language", "en") or "en").strip().lower() or "en"
    if not is_llama_engine_installed(eid, lang=eff_lang):
        return False
    try:
        _, req_lang, ref_wav, req_voice, dev, use_lang, include_n_predict, _ = _resolve_llama_call_params(
            eid, "a.", eff_lang, voice
        )
        port = _qwen3_server.ensure_started(dev, engine_id=eid, lang=eff_lang)
        warmed = _qwen3_server.warmup_inference(
            port=port,
            ref_wav=ref_wav,
            lang=req_lang,
            ref_text="",
            voice=req_voice,
            use_lang=use_lang,
            n_predict=2 if include_n_predict else None,
        )
        return bool(warmed or _qwen3_server._warmed_port == port)
    except Qwen3SynthesisCancelledError:
        return False
    except Exception as exc:
        print(f"[TTSWarmup] {eid} warmup failed: {exc}", file=sys.stderr, flush=True)
        return False


def synthesize_llama_tts(
    engine_id: str,
    text: str,
    lang: str = "en",
    voice: str = "",
    speed: float = 1.0,
) -> Tuple[np.ndarray, int]:
    eid = str(engine_id or "").strip()
    if eid == "qwen3_tts":
        return synthesize_qwen3_tts(text, lang=lang, speed=speed)

    clean_text, req_lang, ref_wav, req_voice, dev, use_lang, include_n_predict, fps = _resolve_llama_call_params(
        eid, text, lang, voice
    )
    use_native_speed = eid in ("zonos3_mini", "kokoro_82m")
    eff_temp = 0.3 if eid == "soprano_1_1" else None
    samples, sr = _qwen3_server.synthesize(
        clean_text,
        req_lang or lang,
        ref_wav,
        "",
        dev,
        engine_id=eid,
        voice=req_voice,
        use_lang=use_lang,
        include_n_predict=include_n_predict,
        n_predict_fps=fps,
        speed=speed if use_native_speed else None,
        temperature=eff_temp,
    )
    if not use_native_speed and abs(speed - 1.0) > 0.04 and len(samples) > 100:
        from scipy.signal import resample

        new_len = max(1, int(len(samples) / speed))
        samples = resample(samples, new_len).astype(np.float32)
    return samples, sr


def synthesize_llama_tts_stream(
    engine_id: str,
    text: str,
    lang: str = "en",
    voice: str = "",
    speed: float = 1.0,
) -> Iterator[Tuple[np.ndarray, int]]:
    eid = str(engine_id or "").strip()
    if eid == "qwen3_tts":
        yield from synthesize_qwen3_tts_stream(text, lang=lang, speed=speed)
        return
    use_native_speed = eid in ("zonos3_mini", "kokoro_82m")
    eff_temp = 0.3 if eid == "soprano_1_1" else None
    if not use_native_speed and abs(speed - 1.0) > 0.04:
        samples, sr = synthesize_llama_tts(eid, text, lang=lang, voice=voice, speed=speed)
        if len(samples) > 0:
            yield samples, sr
        return
    clean_text, req_lang, ref_wav, req_voice, dev, use_lang, include_n_predict, fps = _resolve_llama_call_params(
        eid, text, lang, voice
    )
    yield from _qwen3_server.synthesize_stream(
        clean_text,
        req_lang or lang,
        ref_wav,
        "",
        dev,
        engine_id=eid,
        voice=req_voice,
        use_lang=use_lang,
        include_n_predict=include_n_predict,
        n_predict_fps=fps,
        speed=speed if use_native_speed else None,
        temperature=eff_temp,
    )
