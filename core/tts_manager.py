"""
core/tts_manager.py — Асинхронний менеджер синтезу мовлення (TTS) та керування моделями:
- Локальні рушії винесені в пакет ``core/tts/engines/`` за спільним інтерфейсом ``TTSEngineAdapter``
- DSP-обробка в ``core/tts/dsp.py``, специфікації та каталог семплів в ``core/tts/specs.py``
- Багатопотоковий завантажувач та проксі-пул в ``core/tts/downloader.py`` і ``core/tts/proxy_pool.py``
"""

from __future__ import annotations

import base64
from collections import deque
import copy
import gc
import gzip
import importlib
import io
import json
import os
import queue
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from core.lazy_import import lazy_module
from PySide6.QtCore import QObject, Signal

concurrent_futures = lazy_module("concurrent.futures")
np = lazy_module("numpy")
requests = lazy_module("requests")
sf = lazy_module("soundfile")

from core.audio_router import audio_router
from core.config import BASE_DIR, BUNDLE_DIR, DATA_DIR, ENGINES_DIR, SAMPLES_DIR, TTS_CACHE_DIR, config
from core.i18n import get_ui_language, tr
from core.local_tts_worker import (
    WORKER_ENGINE_IDS,
    LocalTTSWorkerClient,
    LocalWorkerCrashError,
)
from core.obs_server import obs_server
from core.proxy_helper import (
    get_active_api_proxies,
    get_active_socks5_url,
    get_edge_tts_connector,
    get_edge_tts_proxy_config,
)
from core.text_normalizer import (
    adapt_text_for_local_tts,
    apply_default_stress_fixes,
    apply_piper_uk_stress_phonemes,
    apply_word_replacements,
    format_stress_marks,
    normalize_tts_text,
    strip_plus_stress_marks,
)
from core.tts_cache import TTSAudioCache
from core.tts.base import TTSEngineAdapter
from core.tts.downloader import HttpDownloaderMixin
from core.tts.dsp import (
    CUSTOM_EDGE_UK_DSP,
    DEFAULT_DSP_SETTINGS,
    _apply_volume_and_limiter,
    _fx_deesser,
    _fx_denoise,
    _fx_highpass,
    _fx_noise_gate,
    _fx_speed_and_pitch_array,
    _resolve_dsp_key_and_defaults,
    _time_stretch_ola,
    apply_engine_dsp,
    ensure_forced_noise_gate_dsp,
    get_engine_dsp_settings,
    save_engine_dsp_settings,
)
from core.tts.engines import (
    HolosEngine,
    LlamaGroupEngine,
    OmniVoiceEngine,
    PiperEngine,
    SileroEngine,
    TeraTTSEngine,
    _get_torch,
)
from core.tts.engines.online import OnlineTTSEnginesMixin
from core.tts.engines.silero import _GLOBAL_IMPORT_LOCK
from core.tts.installer import ModelInstallerMixin
from core.tts.proxy_pool import ProxyPoolMixin
from core.tts.specs import (
    AZURE_REGIONS,
    AZURE_STYLED_LANGS,
    CLONE_DEMO_SAMPLES_SUBDIR,
    CLONE_ENGINE_IDS,
    DEEPGRAM_SUPPORTED_LANGS,
    ENGINE_SPECS,
    FFMPEG_DIR,
    FFMPEG_DOWNLOAD_URLS,
    FFMPEG_ENGINE_ID,
    FFMPEG_EXE,
    FISH_AUDIO_API_MODELS,
    FISH_AUDIO_SUPPORTED_LANGS,
    GOOGLE_FREE_SAFE_LIMITS,
    GOOGLE_USAGE_FILE,
    LOCAL_TTS_API_PRESETS,
    ONLINE_PROVIDERS,
    ONLINE_SAMPLES_SUBDIR,
    SHARED_CLONE_SAMPLES_SUBDIR,
    _SAMPLE_FEMALE_DIR_NAMES,
    _SAMPLE_FEMALE_TOKEN_RE,
    _SAMPLE_MALE_DIR_NAMES,
    _SAMPLE_MALE_TOKEN_RE,
    _current_google_month_key,
    _find_ffmpeg_exe,
    _google_usage_lock,
    _has_whisper_marker,
    _infer_sample_gender,
    _is_path_under_dir,
    _normalize_sample_lang,
    _sample_scan_keys,
    _sample_storage_key,
    check_google_quota,
    classify_google_voice_model,
    compute_speech_char_delays,
    format_exception_message,
    get_clone_demo_samples,
    get_online_samples_for_provider,
    get_samples_for_engine,
    get_supported_online_providers_for_lang,
    is_azure_supported_for_lang,
    is_deepgram_supported_for_lang,
    is_ffmpeg_installed,
    is_fish_audio_supported_for_lang,
    is_network_or_download_error,
    is_online_tts_error,
    is_online_provider_supported_for_lang,
    load_google_month_usage_map,
    record_google_usage,
    register_custom_clone_sample,
    remove_custom_clone_sample,
    split_into_sentences_punct,
    translate_error_message,
)


class TTSEngineManager(
    OnlineTTSEnginesMixin,
    ModelInstallerMixin,
    HttpDownloaderMixin,
    ProxyPoolMixin,
    QObject,
):
    """
    Головний координатор черги озвучення, кешування, DSP та реєстру TTS-рушіїв.
    """

    INPROCESS_IDLE_UNLOAD_SEC = 300.0

    speech_started = Signal(str, float)              # (text, duration_sec)
    speech_finished = Signal(str)                    # (text)
    phrase_spoken = Signal(str)                      # (повна фраза для дублювання в чат, 1 раз за репліку)
    status_changed = Signal(str)                     # Рядок статусу для UI
    error_occurred = Signal(str)                     # Повідомлення про помилку
    download_progress = Signal(str, int, str)        # (engine_id, percent, status_text)
    download_failed = Signal(str, str)               # (engine_id, error_text)
    download_cancelled = Signal(str)                 # (engine_id)
    model_status_changed = Signal(str, bool)         # (engine_id, is_installed)
    history_updated = Signal()                       # Оновлено список недавніх фраз

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[Optional[Tuple[Any, ...]]] = queue.Queue()
        self._running = True
        self._cancel_batch = False
        self._last_spoken_text: str = ""
        self._last_spoken_audio_file: str = ""
        self._last_spoken_skip_spellcheck: bool = False
        self._last_spoken_mirror_twitch: bool = True
        self._last_corrected_pair: Optional[Tuple[str, str]] = None

        # Розумний двошаровий кеш (L1 RAM + L2 диск із закріпленням частих фраз)
        self._audio_cache = TTSAudioCache(TTS_CACHE_DIR)

        # Кеш ініціалізованих моделей у пам'яті
        self._piper_cache: Dict[str, Any] = {}
        self._silero_cache: Dict[str, Any] = {}
        self._silero_importers: Dict[str, Any] = {}
        self._holos_model: Any = None
        self._holos_stress: Any = None
        self._holos_stanza_stress: Any = None
        self._holos_stanza_started: bool = False
        self._holos_first_inference_logged = False
        self._teratts_model: Any = None
        self._teratts_accent: Any = None
        self._edge_dynamic_cache: Dict[str, List[Dict[str, Any]]] = {}
        self._piper_dynamic_cache: Dict[str, Dict[str, Any]] = {}
        self._piper_dynamic_failed_ts: float = 0.0
        self._model_lock = threading.Lock()
        self._import_lock = _GLOBAL_IMPORT_LOCK
        self._proxy_cache: Dict[str, Tuple[float, List[str]]] = {}
        self._proxy_meta: Dict[str, Dict[str, Any]] = {}
        self._url_probe_meta: Dict[str, Dict[str, Any]] = {}
        self._bad_proxies: Dict[str, float] = {}
        self._proxy_lock = threading.Lock()
        self._warmed_models: set = set()
        self._warmup_lock = threading.Lock()
        self._warmup_exec_lock = threading.Lock()
        self._warmup_timer: Optional[threading.Timer] = None
        self._is_synthesizing: bool = False
        self._current_is_viewer_chat: bool = False
        self._current_is_selection_reader: bool = False
        self._pause_selection_requested: bool = False
        self._stop_tap_times: deque = deque(maxlen=4)
        self._stop_tap_lock = threading.Lock()
        self._current_chat_user: str = ""
        self._current_chat_msg_id: str = ""
        self._active_downloads: int = 0
        self._download_cancel_flags: Dict[str, threading.Event] = {}
        self._download_lock = threading.RLock()
        self._downloading_engines: set[str] = set()
        self._download_progress_state: Dict[str, Tuple[int, str]] = {}
        self._install_status_batch_lock = threading.Lock()
        self._install_status_batch_depth: int = 0
        self._install_status_batch_cache: Optional[Dict[Tuple[str, str], bool]] = None

        # Постійна HTTP/TLS-сесія (Keep-Alive) створюється ліниво при першому зверненні
        self._http_session_obj: Any = None
        self._http_session_lock = threading.Lock()
        _prewarm_timer = threading.Timer(1.5, self._prewarm_http_connections)
        _prewarm_timer.daemon = True
        _prewarm_timer.start()

        self._engines_dir = ENGINES_DIR
        self._use_local_worker: bool = True
        self._force_local_worker: bool = False
        self._local_worker = LocalTTSWorkerClient()
        self._remote_loaded_engines: set[str] = set()
        self._engines: Dict[str, TTSEngineAdapter] = {
            "piper": PiperEngine(self),
            "silero": SileroEngine(self),
            "holos": HolosEngine(self),
            "teratts": TeraTTSEngine(self),
            "kokoro_82m": LlamaGroupEngine("kokoro_82m", self),
            "soprano_1_1": LlamaGroupEngine("soprano_1_1", self),
            "zonos3_mini": LlamaGroupEngine("zonos3_mini", self),
            "qwen3_tts": LlamaGroupEngine("qwen3_tts", self),
            "omnivoice": OmniVoiceEngine(self),
        }
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True, name="TTSWorkerThread")
        self._worker_thread.start()


    @property
    def _http_session(self) -> Any:
        if self._http_session_obj is None:
            with self._http_session_lock:
                if self._http_session_obj is None:
                    from requests.adapters import HTTPAdapter

                    sess = requests.Session()
                    adapter = HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=1)
                    sess.mount("https://", adapter)
                    sess.mount("http://", adapter)
                    self._http_session_obj = sess
        return self._http_session_obj

    @_http_session.setter
    def _http_session(self, value: Any) -> None:
        self._http_session_obj = value

    def _prewarm_http_connections(self) -> None:
        """Прогріває TLS Keep-Alive з'єднання для активних онлайн-провайдерів."""
        if not self._running:
            return
        hosts = {
            "google": "https://texttospeech.googleapis.com",
            "fish_audio": "https://api.fish.audio",
            "elevenlabs": "https://api.elevenlabs.io",
            "openai": "https://api.openai.com",
            "deepgram": "https://api.deepgram.com",
        }
        try:
            items = [
                item
                for item in config.get("online_items", [])
                if isinstance(item, dict) and str(item.get("api_key", "")).strip()
            ]
            if not items:
                return
            proxies = get_active_api_proxies()
            for item in items:
                prov = str(item.get("provider", "")).strip()
                if prov == "azure":
                    raw_reg = str(item.get("region", "eastus") or "eastus").strip().lower()
                    reg = re.sub(r"[^a-z0-9-]", "", raw_reg) or "eastus"
                    target_url = f"https://{reg}.tts.speech.microsoft.com"
                elif prov in hosts:
                    target_url = hosts[prov]
                else:
                    continue
                try:
                    self._http_session.head(target_url, proxies=proxies, timeout=4)
                except Exception:
                    pass
        except Exception:
            pass


    @staticmethod
    def _get_system_resources_for_warmup() -> Tuple[int, bool, float]:
        """
        Повертає (вільна_RAM_МБ, низький_заряд_або_енергозбереження, завантаження_CPU_%).
        Використовує лише Win32 API без важких зовнішніх залежностей.
        """
        avail_mb = 4096
        low_power = False
        cpu_pct = 0.0
        try:
            import ctypes
            from ctypes import wintypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("sullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            class SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_uint32),
                    ("BatteryFullLifeTime", ctypes.c_uint32),
                ]

            mem = MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                avail_mb = int(mem.ullAvailPhys // (1024 * 1024))

            pwr = SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(pwr)):
                # SystemStatusFlag == 1 означає увімкнений режим економії заряду Windows
                battery_low = (pwr.ACLineStatus == 0 and pwr.BatteryLifePercent <= 20 and pwr.BatteryLifePercent != 255)
                low_power = bool(pwr.SystemStatusFlag == 1 or battery_low)

            def _read_times():
                idle, kern, usr = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
                if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(usr)):
                    return None
                to_int = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime
                return to_int(idle), to_int(kern), to_int(usr)

            t1 = _read_times()
            if t1 is not None:
                time.sleep(0.08)
                t2 = _read_times()
                if t2 is not None:
                    d_idle = max(0, t2[0] - t1[0])
                    d_total = max(1, (t2[1] - t1[1]) + (t2[2] - t1[2]))
                    cpu_pct = max(0.0, min(100.0, (1.0 - d_idle / float(d_total)) * 100.0))
        except Exception:
            pass
        return avail_mb, low_power, cpu_pct


    def _resolve_local_target_for(self, engine_id: str, voice_id: str) -> Optional[Tuple[str, str, str]]:
        eng = str(engine_id or "").strip()
        if eng not in ("piper", "silero", "holos", "teratts", "kokoro_82m", "soprano_1_1", "omnivoice", "zonos3_mini", "qwen3_tts"):
            return None
        if not self.is_engine_installed(eng):
            return None

        v_id = str(voice_id or "").strip()
        voices = self.get_voices_for_engine(eng)
        valid_ids = [str(v.get("id", "")) for v in voices if v.get("id")]
        if v_id not in valid_ids:
            v_id = valid_ids[0] if valid_ids else ""
        if not v_id:
            return None

        if eng == "piper":
            all_v = list(ENGINE_SPECS["piper"]["voices"])
            v_cfg = next((v for v in all_v if v["id"] == v_id), None)
            if v_cfg is None:
                dyn_v, _ = self._get_dynamic_piper_for_lang(self._current_lang())
                if dyn_v:
                    all_v.extend(dyn_v)
                v_cfg = next((v for v in all_v if v["id"] == v_id), None)
            if not v_cfg:
                return None
            p = ENGINES_DIR / "piper" / v_cfg["onnx"]
            if not p.exists():
                return None
            cache_key = str(p)
        elif eng == "silero":
            v_cfg = next((v for v in ENGINE_SPECS["silero"]["voices"] if v["id"] == v_id), None)
            if not v_cfg:
                return None
            p = ENGINES_DIR / "silero" / v_cfg["model"]
            if not p.exists():
                return None
            cache_key = str(p)
        elif eng == "kokoro_82m":
            from core.llama_tts import resolve_kokoro_device

            cache_key = f"kokoro_82m:{resolve_kokoro_device()}"
        elif eng == "soprano_1_1":
            from core.llama_tts import resolve_soprano_device

            cache_key = f"soprano_1_1:{resolve_soprano_device()}"
        elif eng == "omnivoice":
            from core.omnivoice_tts import get_omnivoice_cache_signature

            cache_key = f"omnivoice:{get_omnivoice_cache_signature()}"
        elif eng == "qwen3_tts":
            ref_p = str(config.get("qwen3_tts_ref_path", "") or "").strip()
            cache_key = f"qwen3_tts:{ref_p}"
        elif eng == "zonos3_mini":
            ref_p = str(config.get("zonos3_mini_ref_path", "") or "").strip()
            cache_key = f"zonos3_mini:{v_id}:{ref_p}"
        else:
            cache_key = eng

        return eng, v_id, cache_key


    def _resolve_local_warmup_target(self) -> Optional[Tuple[str, str, str]]:
        """
        Визначає, чи активний локальний TTS-движок, чи він встановлений,
        та повертає (engine_id, voice_id, cache_key), інакше None.
        """
        engine_id = str(config.get("active_engine", "") or "").strip()
        voice_id = str(config.get("active_voice", "") or "").strip()
        if not engine_id:
            available = self.get_available_active_engines()
            if available:
                engine_id = str(available[0].get("id", "") or "").strip()
                voices = available[0].get("voices") or []
                if not voice_id and voices:
                    voice_id = str(voices[0].get("id", "") or "").strip()
        return self._resolve_local_target_for(engine_id, voice_id)


    @staticmethod
    def _is_selection_reader_warmup_active() -> bool:
        """Чи активне озвучення виділеного тексту або OCR (що використовує той самий обраний рушій/голос)."""
        if bool(config.get("selection_reader_enabled", False)):
            return True
        if bool(config.get("ocr_enabled", False)):
            try:
                from core.ocr_engine import is_ocr_installed

                return bool(is_ocr_installed())
            except Exception:
                return False
        return False

    def _resolve_local_warmup_targets(self) -> List[Tuple[str, str, str, str]]:
        """
        Повертає пріоритезований список локальних TTS для фонового прогріву:
        (engine_id, voice_id, cache_key, role) для основного, запасного та чат-рушіїв.
        """
        targets: List[Tuple[str, str, str, str]] = []
        seen: set[Tuple[str, str]] = set()

        prim = self._resolve_local_warmup_target()
        if prim is not None:
            targets.append((prim[0], prim[1], prim[2], "primary"))
            seen.add((prim[0], prim[2]))

        fb_eng = str(config.get("fallback_engine", "") or "").strip()
        fb_voice = str(config.get("fallback_voice", "") or "").strip()
        fb = self._resolve_local_target_for(fb_eng, fb_voice)
        if fb is not None and (fb[0], fb[2]) not in seen:
            targets.append((fb[0], fb[1], fb[2], "fallback"))
            seen.add((fb[0], fb[2]))

        if bool(config.get("twitch_read_viewers", False)):
            tw_eng = str(config.get("twitch_chat_tts_engine", "") or "").strip()
            tw_voice = str(config.get("twitch_chat_tts_voice", "") or "").strip()
            tw = self._resolve_local_target_for(tw_eng, tw_voice)
            if tw is not None and (tw[0], tw[2]) not in seen:
                targets.append((tw[0], tw[1], tw[2], "twitch"))
                seen.add((tw[0], tw[2]))

        if self._is_selection_reader_warmup_active():
            sr_eng = str(config.get("selection_reader_tts_engine", "") or "").strip()
            sr_voice = str(config.get("selection_reader_tts_voice", "") or "").strip()
            if sr_eng:
                sr_tgt = self._resolve_local_target_for(sr_eng, sr_voice)
                if sr_tgt is not None and (sr_tgt[0], sr_tgt[2]) not in seen:
                    targets.append((sr_tgt[0], sr_tgt[1], sr_tgt[2], "selection_reader"))
                    seen.add((sr_tgt[0], sr_tgt[2]))

        return targets


    @staticmethod
    def _dsp_uses_scipy(engine_id: str, voice_id: str) -> bool:
        dsp = get_engine_dsp_settings(engine_id, voice_id)
        return (
            bool(dsp.get("denoise_enabled", False))
            or bool(dsp.get("deess_enabled", False))
            or bool(dsp.get("speed_enabled", False))
            or bool(dsp.get("pitch_enabled", False))
        )

    @classmethod
    def _dsp_needs_prewarm(cls, engine_id: str, voice_id: str) -> bool:
        if cls._dsp_uses_scipy(engine_id, voice_id) and (
            "scipy.signal" not in sys.modules or "scipy.ndimage" not in sys.modules
        ):
            return True
        return False

    @classmethod
    def _prewarm_dsp_libs(cls, engine_id: str, voice_id: str) -> None:
        any_scipy_fx = cls._dsp_uses_scipy(engine_id, voice_id)
        try:
            with _GLOBAL_IMPORT_LOCK:
                if any_scipy_fx:
                    import scipy.ndimage  # noqa: F401
                    import scipy.signal  # noqa: F401
                # noisereduce imports PyTorch on some installations. Keep that
                # heavy dependency lazy until denoising is actually used.
        except Exception:
            pass


    def _resolve_online_target_for(self, engine_id: str, voice_id: str) -> Optional[Tuple[str, str, str]]:
        eng = str(engine_id or "").strip()
        if not eng.startswith("online:"):
            return None
        item_id = eng.split(":", 1)[1]
        items = list(config.get("online_items", []) or [])
        item = next((x for x in items if str(x.get("id", "")) == item_id), None)
        if not item or not bool(item.get("enabled", True)):
            return None
        provider = str(item.get("provider", "") or "").strip().lower()
        if provider == "edge" and not bool(item.get("installed", False)):
            return None
        if provider == "silero_bot":
            from core.telegram_silero import is_telethon_installed
            if not (bool(item.get("installed", False)) or is_telethon_installed()):
                return None
        return eng, str(voice_id or "").strip(), provider


    def _resolve_online_warmup_targets(self) -> List[Tuple[str, str, str, str]]:
        """
        Повертає пріоритезований список активних онлайн-TTS для легкого фонового прогріву:
        (engine_id, voice_id, provider, role).
        """
        targets: List[Tuple[str, str, str, str]] = []
        seen: set[Tuple[str, str]] = set()

        prim_eng = str(config.get("active_engine", "") or "").strip()
        prim_voice = str(config.get("active_voice", "") or "").strip()
        if not prim_eng:
            available = self.get_available_active_engines()
            if available:
                prim_eng = str(available[0].get("id", "") or "").strip()
                voices = available[0].get("voices") or []
                if not prim_voice and voices:
                    prim_voice = str(voices[0].get("id", "") or "").strip()
        prim = self._resolve_online_target_for(prim_eng, prim_voice)
        if prim is not None:
            targets.append((prim[0], prim[1], prim[2], "primary"))
            seen.add((prim[0], prim[1]))

        fb_eng = str(config.get("fallback_engine", "") or "").strip()
        fb_voice = str(config.get("fallback_voice", "") or "").strip()
        fb = self._resolve_online_target_for(fb_eng, fb_voice)
        if fb is not None and (fb[0], fb[1]) not in seen:
            targets.append((fb[0], fb[1], fb[2], "fallback"))
            seen.add((fb[0], fb[1]))

        if bool(config.get("twitch_read_viewers", False)):
            tw_eng = str(config.get("twitch_chat_tts_engine", "") or "").strip()
            tw_voice = str(config.get("twitch_chat_tts_voice", "") or "").strip()
            tw = self._resolve_online_target_for(tw_eng, tw_voice)
            if tw is not None and (tw[0], tw[1]) not in seen:
                targets.append((tw[0], tw[1], tw[2], "twitch"))
                seen.add((tw[0], tw[1]))

        if self._is_selection_reader_warmup_active():
            sr_eng = str(config.get("selection_reader_tts_engine", "") or "").strip()
            sr_voice = str(config.get("selection_reader_tts_voice", "") or "").strip()
            if sr_eng:
                sr_tgt = self._resolve_online_target_for(sr_eng, sr_voice)
                if sr_tgt is not None and (sr_tgt[0], sr_tgt[1]) not in seen:
                    targets.append((sr_tgt[0], sr_tgt[1], sr_tgt[2], "selection_reader"))
                    seen.add((sr_tgt[0], sr_tgt[1]))

        return targets


    @staticmethod
    def _prewarm_online_provider(provider: str) -> None:
        """
        Прогріває клієнтські модулі, проксі-конектор та DNS для онлайн-провайдера
        без витрати платних символів/лімітів.
        """
        try:
            get_active_api_proxies()
        except Exception:
            pass

        host_map = {
            "edge": "speech.platform.bing.com",
            "elevenlabs": "api.elevenlabs.io",
            "openai": "api.openai.com",
            "google": "texttospeech.googleapis.com",
            "fish_audio": "api.fish.audio",
            "fish": "api.fish.audio",
        }
        if provider == "edge":
            with _GLOBAL_IMPORT_LOCK:
                import edge_tts  # noqa: F401
            try:
                get_active_socks5_url()
            except Exception:
                pass
        elif provider == "silero_bot":
            try:
                with _GLOBAL_IMPORT_LOCK:
                    import telethon  # noqa: F401
            except Exception:
                pass

        host = host_map.get(provider)
        if not host and provider == "azure":
            reg = "eastus"
            for entry in config.get("online_items", []):
                if isinstance(entry, dict) and str(entry.get("provider", "")).strip() == "azure":
                    raw_reg = str(entry.get("region", "eastus") or "eastus").strip().lower()
                    reg = re.sub(r"[^a-z0-9-]", "", raw_reg) or "eastus"
                    break
            host = f"{reg}.tts.speech.microsoft.com"
        if host:
            try:
                socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            except Exception:
                pass


    def invalidate_warmup(self, engine_id: str) -> None:
        """Скидає позначку прогріву для вказаного движка (наприклад, після зміни GPU/CPU)."""
        self._warmed_models = {item for item in self._warmed_models if item[0] != engine_id}
        if engine_id in getattr(self, "_remote_loaded_engines", set()):
            self._remote_loaded_engines.discard(engine_id)
            worker = getattr(self, "_local_worker", None)
            if worker is not None:
                worker.unload(engine_id)

    def _should_use_local_worker(self, engine_id: str) -> bool:
        """Повертає True, якщо важкий локальний рушій має працювати в ізольованому дочірньому процесі."""
        if engine_id not in WORKER_ENGINE_IDS:
            return False
        if not getattr(self, "_use_local_worker", True):
            return False
        if getattr(self, "_force_local_worker", False):
            return True
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
            return False
        engines = getattr(self, "_engines", {})
        eng = engines.get(engine_id)
        expected_cls = {
            "piper": PiperEngine,
            "silero": SileroEngine,
            "holos": HolosEngine,
            "teratts": TeraTTSEngine,
        }.get(engine_id)
        if expected_cls is None or type(eng) is not expected_cls:
            return False
        return True


    def notify_ui_interaction(self) -> None:
        """Фіксує час останньої активної дії користувача в GUI, щоб фоновий прогрів не заважав клікам/повзункам."""
        self._last_ui_interaction_ts = time.monotonic()

    def _is_ui_recently_active(self, idle_sec: float = 2.5) -> bool:
        last_ts = float(getattr(self, "_last_ui_interaction_ts", 0.0) or 0.0)
        if last_ts <= 0.0:
            return False
        return (time.monotonic() - last_ts) < idle_sec

    def schedule_smart_warmup(self, delay_sec: float = 2.5, reason: str = "startup", _retry: int = 0) -> None:
        """
        Планує розумний фоновий прогрів TTS-рушіїв (локальних та онлайн) і DSP-бібліотек
        з дебаунсом: пропускає вже прогріті компоненти, високе навантаження на ПК, нестачу ОЗП
        або активний синтез/завантаження.
        """
        with self._warmup_lock:
            if self._warmup_timer is not None:
                try:
                    self._warmup_timer.cancel()
                except Exception:
                    pass
                self._warmup_timer = None
            if not self._running:
                return
            t = threading.Timer(max(0.05, float(delay_sec)), self._run_smart_warmup, args=(reason, _retry))
            t.daemon = True
            t.name = "TTSWarmupTimer"
            self._warmup_timer = t
            t.start()


    def _run_smart_warmup(self, reason: str, retry: int) -> None:
        if not self._warmup_exec_lock.acquire(blocking=False):
            if retry < 6 and self._running:
                self.schedule_smart_warmup(delay_sec=3.0, reason=f"{reason}:overlap", _retry=retry + 1)
            return
        from core.win_api import set_current_thread_low_priority

        prev_switch = sys.getswitchinterval()
        try:
            sys.setswitchinterval(0.001)
        except Exception:
            pass
        set_current_thread_low_priority(True)
        try:
            self._run_smart_warmup_locked(reason, retry)
        finally:
            set_current_thread_low_priority(False)
            try:
                sys.setswitchinterval(prev_switch)
            except Exception:
                pass
            self._warmup_exec_lock.release()


    def _run_smart_warmup_locked(self, reason: str, retry: int) -> None:
        targets = self._resolve_local_warmup_targets()
        online_targets = self._resolve_online_warmup_targets()
        _llama_eids = ("qwen3_tts", "zonos3_mini", "kokoro_82m", "soprano_1_1")
        _kokoro_uses_cpu = False
        try:
            from core.llama_tts import resolve_kokoro_device
            _kokoro_uses_cpu = resolve_kokoro_device() == "cpu"
        except Exception:
            pass
        _active_llama_targets = [
            item for item in targets
            if item[0] in _llama_eids and not (item[0] == "kokoro_82m" and _kokoro_uses_cpu)
        ]
        _primary_uses_llama_server = any(item[3] == "primary" for item in _active_llama_targets)
        if not _active_llama_targets:
            try:
                from core.llama_tts import is_qwen3_server_running, shutdown_llama_tts

                if is_qwen3_server_running():
                    shutdown_llama_tts()
                self._warmed_models = {
                    item for item in self._warmed_models
                    if item[0] not in _llama_eids or (item[0] == "kokoro_82m" and _kokoro_uses_cpu)
                }
            except Exception:
                pass
        if not any(item[0] == "omnivoice" for item in targets):
            try:
                from core.omnivoice_tts import is_omnivoice_server_running, shutdown_omnivoice_tts

                if is_omnivoice_server_running():
                    shutdown_omnivoice_tts()
                self._warmed_models = {item for item in self._warmed_models if item[0] != "omnivoice"}
            except Exception:
                pass
        pending_targets = [
            item for item in targets if (item[0], item[2]) not in self._warmed_models
        ]
        pending_dsp_local = [
            item for item in targets
            if (item[0], item[2]) in self._warmed_models and self._dsp_needs_prewarm(item[0], item[1])
        ]
        pending_online = [
            item for item in online_targets
            if ("online", f"prov:{item[2]}") not in self._warmed_models or self._dsp_needs_prewarm(item[0], item[1])
        ]

        if not pending_targets and not pending_dsp_local and not pending_online:
            return

        if (
            not self._running
            or self._is_synthesizing
            or self._active_downloads > 0
            or audio_router.is_playing
            or not self._queue.empty()
        ):
            if retry < 6:
                self.schedule_smart_warmup(delay_sec=5.0, reason=f"{reason}:busy", _retry=retry + 1)
            return

        has_worker_or_ext_targets = any(
            self._should_use_local_worker(item[0])
            or item[0] == "omnivoice"
            or (item[0] in _llama_eids and not (item[0] == "kokoro_82m" and _kokoro_uses_cpu))
            for item in pending_targets
        )
        has_inprocess_pending = (
            any(
                item[0] in ("silero", "holos", "teratts", "piper") and not self._should_use_local_worker(item[0])
                for item in pending_targets
            )
            or bool(pending_dsp_local)
            or (bool(pending_online) and not has_worker_or_ext_targets)
        )

        if has_inprocess_pending and self._is_ui_recently_active(2.5):
            if retry < 20:
                next_reason = reason if reason.endswith(":ui_active") else f"{reason}:ui_active"
                self.schedule_smart_warmup(delay_sec=2.5, reason=next_reason, _retry=retry + 1)
            return

        avail_mb, low_power, cpu_pct = self._get_system_resources_for_warmup()
        if cpu_pct > 92.0:
            if retry < 6:
                print(f"[TTSWarmup] CPU зайнятий ({cpu_pct:.0f}%), відкладаємо прогрів...", flush=True)
                self.schedule_smart_warmup(delay_sec=5.0, reason=f"{reason}:cpu", _retry=retry + 1)
            else:
                print(f"[TTSWarmup] Пропущено прогрів: високе завантаження CPU ({cpu_pct:.0f}%)", flush=True)
            return

        emitted_status = False
        llama_server_occupied = False
        try:
            for engine_id, voice_id, _cache_key, _role in pending_dsp_local:
                if not self._running or self._is_synthesizing or self._active_downloads > 0 or not self._queue.empty():
                    break
                self._prewarm_dsp_libs(engine_id, voice_id)
                time.sleep(0.04)

            for engine_id, voice_id, provider, role in pending_online:
                if (
                    not self._running
                    or self._is_synthesizing
                    or self._active_downloads > 0
                    or not self._queue.empty()
                ):
                    if retry < 6:
                        self.schedule_smart_warmup(delay_sec=5.0, reason=f"{reason}:busy", _retry=retry + 1)
                    return
                if role != "primary" and low_power:
                    continue
                t0 = time.perf_counter()
                try:
                    prov_key = ("online", f"prov:{provider}")
                    if prov_key not in self._warmed_models:
                        self._prewarm_online_provider(provider)
                        self._warmed_models.add(prov_key)
                    self._prewarm_dsp_libs(engine_id, voice_id)
                    dt_ms = int((time.perf_counter() - t0) * 1000)
                    print(f"[TTSWarmup] Онлайн-рушій {provider} ({voice_id}) [{role}] прогрітий за {dt_ms} мс [{reason}]", flush=True)
                except Exception as exc:
                    print(f"[TTSWarmup] Попередній прогрів {provider} пропущено: {exc}", file=sys.stderr, flush=True)
                time.sleep(0.04)

            if has_inprocess_pending and any(
                item[0] in ("silero", "holos", "teratts", "omnivoice", "qwen3_tts", "zonos3_mini")
                and not self._should_use_local_worker(item[0])
                for item in pending_targets
            ):
                # Перед завантаженням важких C-розширень (torch/CUDA) підтягуємо легкі чисті Python-модулі UI/логіки,
                # щоб перемикання вкладок (напр. AI Орфографія) не чекало глобальний import-lock PyTorch.
                for _mod_name in (
                    "core.ai_corrector",
                    "core.local_llm",
                    "core.voice_presets",
                    "core.selection_reader",
                    "core.ocr_engine",
                    "core.telegram_silero",
                ):
                    try:
                        if _mod_name not in sys.modules:
                            importlib.import_module(_mod_name)
                    except Exception:
                        pass

            for engine_id, voice_id, cache_key, role in pending_targets:
                uses_worker = self._should_use_local_worker(engine_id)
                uses_llama_server = engine_id in _llama_eids and not (engine_id == "kokoro_82m" and _kokoro_uses_cpu)
                if (
                    not uses_worker
                    and not uses_llama_server
                    and engine_id != "omnivoice"
                    and self._is_ui_recently_active(2.0)
                ):
                    if retry < 20:
                        next_reason = reason if reason.endswith(":ui_active") else f"{reason}:ui_active"
                        self.schedule_smart_warmup(delay_sec=2.5, reason=next_reason, _retry=retry + 1)
                    return
                if (
                    not self._running
                    or self._is_synthesizing
                    or self._active_downloads > 0
                    or not self._queue.empty()
                ):
                    if retry < 6:
                        self.schedule_smart_warmup(delay_sec=5.0, reason=f"{reason}:busy", _retry=retry + 1)
                    return

                # Єдиний процес llama-server.exe може тримати у VRAM лише одну GGUF-модель:
                # ніколи не витісняємо основний (primary) llama-рушій прогрівом запасного/чат-рушія.
                if uses_llama_server and role != "primary" and (_primary_uses_llama_server or llama_server_occupied):
                    continue

                is_heavy = engine_id in ("silero", "holos", "teratts", "omnivoice", "qwen3_tts", "zonos3_mini")
                min_ram_mb = 2048 if engine_id in ("omnivoice", "qwen3_tts", "zonos3_mini") else (1024 if is_heavy else 350)
                req_ram = min_ram_mb if role == "primary" else (min_ram_mb + 1024)
                if role != "primary" and low_power:
                    continue
                if avail_mb < req_ram:
                    print(f"[TTSWarmup] Пропущено прогрів {engine_id} ({role}): мало вільної ОЗП ({avail_mb} MB < {req_ram} MB)", flush=True)
                    continue

                title = ENGINE_SPECS.get(engine_id, {}).get("title", engine_id)
                if is_heavy and not self._is_synthesizing and self._active_downloads == 0:
                    emitted_status = True
                    self.status_changed.emit(tr("tts.status.warming_up", "⏳ Підготовка голосу ({title})...", title=title))

                t0 = time.perf_counter()
                time.sleep(0.05)
                try:
                    voices = ENGINE_SPECS.get(engine_id, {}).get("voices", [])
                    v_entry = next((v for v in voices if str(v.get("id")) == voice_id), None)
                    v_lang = str((v_entry or {}).get("lang") or self._current_lang() or "uk").strip().lower()
                    warmed_ok = True
                    if engine_id == "qwen3_tts":
                        from core.llama_tts import warmup_qwen3_tts
                        warmed_ok = bool(warmup_qwen3_tts(lang=v_lang))
                    elif engine_id == "omnivoice":
                        from core.omnivoice_tts import warmup_omnivoice_tts
                        warmed_ok = bool(warmup_omnivoice_tts(lang=v_lang))
                    elif uses_llama_server:
                        from core.llama_tts import warmup_llama_tts
                        spk = str((v_entry or {}).get("speaker") or "")
                        warmed_ok = bool(warmup_llama_tts(engine_id, lang=v_lang, voice=spk))
                    elif uses_worker:
                        worker = getattr(self, "_local_worker", None)
                        if worker is not None:
                            try:
                                warmed_ok = bool(
                                    worker.warmup(
                                        engine_id,
                                        voice_id,
                                        lang=v_lang,
                                        app_language=self._current_lang(),
                                    )
                                )
                                if warmed_ok:
                                    self._remote_loaded_engines.add(engine_id)
                                    eng_obj = self._engines.get(engine_id)
                                    if eng_obj is not None:
                                        eng_obj.touch_used()
                            except LocalWorkerCrashError as w_exc:
                                print(f"[TTSWarmup] Перехід прогріву {engine_id} in-process після збою воркера: {w_exc}", flush=True)
                                probe_text = "а." if v_lang in ("uk", "ru") else "a."
                                self._synthesize_dispatch(engine_id, voice_id, probe_text, 1.0)
                        else:
                            probe_text = "а." if v_lang in ("uk", "ru") else "a."
                            self._synthesize_dispatch(engine_id, voice_id, probe_text, 1.0)
                    else:
                        probe_text = "a." if engine_id == "kokoro_82m" else ("а." if v_lang in ("uk", "ru") else "a.")
                        self._synthesize_dispatch(engine_id, voice_id, probe_text, 1.0)
                    if not warmed_ok:
                        print(f"[TTSWarmup] Попередній прогрів {engine_id} ({voice_id}) [{role}] не завершився [{reason}]", file=sys.stderr, flush=True)
                        continue
                    if uses_llama_server:
                        llama_server_occupied = True
                    self._prewarm_dsp_libs(engine_id, voice_id)
                    self._warmed_models.add((engine_id, cache_key))
                    dt_ms = int((time.perf_counter() - t0) * 1000)
                    print(f"[TTSWarmup] Модель {engine_id} ({voice_id}) [{role}] прогріта за {dt_ms} мс [{reason}]", flush=True)
                    # Оновлюємо оцінку вільної ОЗП перед вторинним прогрівом
                    avail_mb, _, _ = self._get_system_resources_for_warmup()
                except Exception as exc:
                    print(f"[TTSWarmup] Попередній прогрів {engine_id} пропущено: {exc}", file=sys.stderr, flush=True)
        finally:
            if emitted_status and self._running and not self._is_synthesizing and self._active_downloads == 0:
                self.status_changed.emit(tr("ui_113", "Система готова"))


    @property
    def last_spoken_text(self) -> str:
        return self._last_spoken_text


    @staticmethod
    def _current_lang() -> str:
        return str(config.get("app_language", "uk")).strip().lower() or "uk"


    def _get_dynamic_piper_for_lang(self, target_lang: str) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
        """
        Сканує каталог rhasspy/piper-voices (voices.json) на Hugging Face для будь-якої мови,
        якої немає в базовому списку ENGINE_SPECS['piper'], і кешує в data/piper_voices_cache.json.
        Повертає (voices_list, files_list).
        """
        lang = str(target_lang or "").strip().lower()
        if not lang:
            return [], []

        if lang in self._piper_dynamic_cache:
            entry = self._piper_dynamic_cache[lang]
            return list(entry.get("voices", [])), list(entry.get("files", []))

        cache_file = DATA_DIR / "piper_voices_cache.json"
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    for k, v in cached.items():
                        if isinstance(v, dict):
                            self._piper_dynamic_cache[str(k).lower()] = v
                    if lang in self._piper_dynamic_cache:
                        entry = self._piper_dynamic_cache[lang]
                        return list(entry.get("voices", [])), [tuple(x) for x in entry.get("files", [])]
            except Exception:
                pass

        if (time.monotonic() - self._piper_dynamic_failed_ts) < 600.0:
            return [], []

        try:
            base_urls = ["https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json"]
            if bool(config.get("use_download_bypass", True)):
                base_urls.append("https://hf-mirror.com/rhasspy/piper-voices/resolve/main/voices.json")
            resp = None
            for url in base_urls:
                try:
                    cand_resp = self._http_session.get(url, proxies=get_active_api_proxies(), timeout=4.5)
                    if cand_resp.status_code == 200:
                        resp = cand_resp
                        break
                except Exception:
                    continue
            if resp is None or resp.status_code != 200:
                self._piper_dynamic_failed_ts = time.monotonic()
                return [], []
            raw_catalog = resp.json()
            if not isinstance(raw_catalog, dict):
                return [], []

            quality_rank = {"high": 0, "medium": 1, "low": 2, "x_low": 3}
            by_lang: Dict[str, List[Tuple[int, str, Dict[str, Any]]]] = {}
            for key, info in raw_catalog.items():
                if not isinstance(info, dict):
                    continue
                fam = str((info.get("language") or {}).get("family", "")).strip().lower()
                if not fam:
                    continue
                q = str(info.get("quality", "medium")).strip().lower()
                by_lang.setdefault(fam, []).append((quality_rank.get(q, 2), str(key), info))

            built_cache: Dict[str, Dict[str, Any]] = {}
            for fam, entries in by_lang.items():
                entries.sort(key=lambda t: (t[0], t[1]))
                picked = entries[:2]  # до 2 найкращих моделей на мову
                v_list: List[Dict[str, Any]] = []
                f_list: List[List[str]] = []
                seen_files = set()
                for _, model_key, info in picked:
                    files_map = info.get("files") or {}
                    onnx_rel = next((p for p in files_map if p.endswith(".onnx")), "")
                    json_rel = next((p for p in files_map if p.endswith(".onnx.json")), "")
                    if not onnx_rel or not json_rel:
                        continue
                    onnx_name = Path(onnx_rel).name
                    json_name = Path(json_rel).name
                    for rel_p, fname in ((onnx_rel, onnx_name), (json_rel, json_name)):
                        if fname not in seen_files:
                            seen_files.add(fname)
                            f_list.append([fname, f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{rel_p}"])

                    pretty_name = str(info.get("name", model_key)).replace("_", " ").title()
                    q_label = str(info.get("quality", "medium")).capitalize()
                    num_spk = int(info.get("num_speakers") or 1)
                    if num_spk > 1:
                        for spk_idx in range(min(num_spk, 4)):
                            v_list.append({
                                "id": f"piper_{fam}_{model_key}_s{spk_idx}",
                                "name": f"{pretty_name} #{spk_idx + 1} ({q_label})",
                                "gender": None,
                                "lang": fam,
                                "onnx": onnx_name,
                                "speaker": spk_idx,
                            })
                    else:
                        v_list.append({
                            "id": f"piper_{fam}_{model_key}",
                            "name": f"{pretty_name} ({q_label})",
                            "gender": None,
                            "lang": fam,
                            "onnx": onnx_name,
                            "speaker": None,
                        })
                if v_list and f_list:
                    built_cache[fam] = {"voices": v_list, "files": f_list}

            if built_cache:
                self._piper_dynamic_cache.update(built_cache)
                try:
                    cache_file.parent.mkdir(parents=True, exist_ok=True)
                    cache_file.write_text(json.dumps(built_cache, ensure_ascii=False), encoding="utf-8")
                except Exception:
                    pass
                entry = self._piper_dynamic_cache.get(lang, {})
                return list(entry.get("voices", [])), [tuple(x) for x in entry.get("files", [])]
        except Exception:
            self._piper_dynamic_failed_ts = time.monotonic()
        return [], []


    def get_files_for_engine(self, engine_id: str, lang: Optional[str] = None) -> List[Tuple[str, str]]:
        """Повертає список файлів (fname, url) локального движка тільки для обраної мови."""
        spec = ENGINE_SPECS.get(engine_id, {})
        raw_files = spec.get("files", [])
        target_lang = (lang or self._current_lang()).strip().lower()
        filtered: List[Tuple[str, str]] = []
        for entry in raw_files:
            if len(entry) >= 3:
                fname, url, f_lang = entry[0], entry[1], str(entry[2]).lower()
                if f_lang in (target_lang, "multi"):
                    filtered.append((fname, url))
            else:
                filtered.append((entry[0], entry[1]))
        if engine_id == "piper" and not filtered:
            _, dyn_files = self._get_dynamic_piper_for_lang(target_lang)
            return dyn_files
        return filtered


    def _filter_voices_by_lang(self, voices: List[Dict[str, Any]], lang: Optional[str] = None) -> List[Dict[str, Any]]:
        target_lang = (lang or self._current_lang()).strip().lower()
        res: List[Dict[str, Any]] = []
        for v in voices:
            langs_list = [str(x).lower() for x in (v.get("languages") or [])]
            if langs_list:
                if target_lang in langs_list or "multi" in langs_list:
                    res.append(v)
            elif str(v.get("lang", "multi")).lower() in (target_lang, "multi"):
                res.append(v)
        return res


    def _release_silero_cache_locked(self) -> None:
        """Звільняє кеш моделей Silero та закриває дескриптори zip_reader (PyTorchFileReader) на Windows."""
        for imp in self._silero_importers.values():
            try:
                if hasattr(imp, "zip_reader"):
                    imp.zip_reader = None
            except Exception:
                pass
        self._silero_importers.clear()
        self._silero_cache.clear()


    def clear_silero_cache(self) -> None:
        """Потокобезпечно очищає кеш Silero і звільняє відкриті .pt-файли."""
        with self._model_lock:
            self._release_silero_cache_locked()
        gc.collect()


    def cleanup_unused_language_files(self, keep_lang: Optional[str] = None) -> None:
        """Видаляє з папки data/engines файли моделей, які не відносяться до обраної мови."""
        target_lang = (keep_lang or self._current_lang()).strip().lower()
        with self._model_lock:
            self._piper_cache.clear()
            self._release_silero_cache_locked()
        gc.collect()
        for eng_id, spec in ENGINE_SPECS.items():
            eng_dir = ENGINES_DIR / eng_id
            if not eng_dir.exists():
                continue
            raw_files = spec.get("files", [])
            if raw_files:
                for entry in raw_files:
                    if len(entry) >= 3:
                        fname, _, f_lang = entry[0], entry[1], str(entry[2]).lower()
                        if f_lang not in (target_lang, "multi"):
                            fp = eng_dir / fname
                            if fp.exists():
                                try:
                                    fp.unlink()
                                except Exception:
                                    pass
            if eng_id == "holos" and target_lang != "uk":
                for legacy_name in ("holos.pt", "voices.pt", "ready.marker"):
                    try:
                        (eng_dir / legacy_name).unlink(missing_ok=True)
                    except Exception:
                        pass
                shutil.rmtree(eng_dir / "onnx-int8", ignore_errors=True)
            elif eng_id == "teratts" and target_lang != "ru":
                try:
                    shutil.rmtree(eng_dir, ignore_errors=True)
                except Exception:
                    pass


    def _resolve_engine_voices_for_lang(
        self, eng_id: str, spec: Dict[str, Any], cur_lang: str
    ) -> List[Dict[str, Any]]:
        lang_voices = self._filter_voices_by_lang(spec.get("voices", []), cur_lang)
        if eng_id == "piper" and not lang_voices:
            lang_voices, _ = self._get_dynamic_piper_for_lang(cur_lang)
        return lang_voices


    def get_visible_local_engines(self) -> List[Dict[str, Any]]:
        """
        Повертає список локальних TTS для вкладки «Завантажити на ПК», які підтримують обрану мову.
        """
        cur_lang = self._current_lang()
        items: List[Dict[str, Any]] = []
        for eng_id, spec in ENGINE_SPECS.items():
            if not self._resolve_engine_voices_for_lang(eng_id, spec, cur_lang):
                continue
            items.append(spec)
        return items


    def get_available_active_engines(self, lang_override: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Повертає список доступних систем TTS для верхнього блоку «Ваш активний голос»
        (відфільтрований за обраною мовою користувача):
        1) Встановлені локальні движки
        2) Додані користувачем онлайн-сервіси
        """
        available: List[Dict[str, Any]] = []
        cur_lang = str(lang_override or "").strip().lower() or self._current_lang()

        # 1. Встановлені локальні TTS
        for eng_id, spec in ENGINE_SPECS.items():
            lang_voices = self._resolve_engine_voices_for_lang(eng_id, spec, cur_lang)
            if not lang_voices:
                continue
            if self.is_engine_installed(eng_id):
                available.append({
                    "id": eng_id,
                    "title": spec["title"],
                    "voices": lang_voices,
                })

        # 2. Додані онлайн-провайдери
        online_items: List[Dict[str, Any]] = config.get("online_items", [])
        for item in online_items:
            item_id = str(item.get("id", "")).strip()
            provider = str(item.get("provider", "")).strip()
            if not item_id or provider not in ONLINE_PROVIDERS:
                continue
            if provider == "edge" and not bool(item.get("installed", False)):
                continue
            prov_spec = ONLINE_PROVIDERS[provider]
            if not is_online_provider_supported_for_lang(provider, cur_lang):
                continue
            if provider == "silero_bot":
                from core.telegram_silero import is_telethon_installed, telegram_silero
                tg_st = telegram_silero.get_cached_status()
                if not is_telethon_installed() or not (tg_st["connected"] or tg_st.get("session_exists", False)):
                    continue
                saved_v = list(item.get("saved_voices") or [])
                bot_cur = {
                    "id": "__bot_current__",
                    "name": tr("tg.voice_current_bot", "Поточний голос бота (/speaker)"),
                    "gender": None,
                    "lang": "multi",
                }
                if saved_v:
                    raw_voices = [
                        {
                            "id": str(v.get("id", "")).strip(),
                            "name": (
                                f"{v['id']} ({v['description']})"
                                if str(v.get("description", "")).strip()
                                else str(v.get("id", ""))
                            ),
                            "gender": None,
                            "lang": "multi",
                        }
                        for v in saved_v
                        if str(v.get("id", "")).strip()
                    ] + [bot_cur]
                else:
                    raw_voices = [bot_cur]
                title = str(item.get("title", prov_spec["title"])).strip() or prov_spec["title"]
                available.append({
                    "id": f"online:{item_id}",
                    "title": title,
                    "voices": raw_voices,
                })
                continue
            raw_voices = list(item.get("custom_voices") or [])
            if raw_voices:
                if provider == "fish_audio":
                    ref_custom = str(item.get("reference_id", "")).strip()
                    if ref_custom:
                        raw_voices = [{
                            "id": "default",
                            "name": tr("tts.fish_custom_id", "Власний ID ({id}...)", id=ref_custom[:10]),
                            "gender": None,
                            "lang": "multi",
                        }] + raw_voices
            else:
                if provider == "fish_audio":
                    raw_voices = [dict(v) for v in prov_spec.get("voices", [])]
                    ref_custom = str(item.get("reference_id", "")).strip()
                    if ref_custom:
                        raw_voices = [{
                            "id": "default",
                            "name": tr("tts.fish_custom_id", "Власний ID ({id}...)", id=ref_custom[:10]),
                            "gender": None,
                            "lang": "multi",
                        }] + raw_voices
                else:
                    raw_voices = list(prov_spec.get("voices", []))
                if provider == "google":
                    for v in raw_voices:
                        vid = str(v.get("id", ""))
                        if "is_free" not in v:
                            v["is_free"] = ("Wavenet" in vid or "Standard" in vid)
                        if "model" not in v:
                            v["model"] = "WaveNet" if "Wavenet" in vid else ("Standard" if "Standard" in vid else "Other")

            if provider == "google":
                paid_enabled = bool(item.get("paid_enabled", False))
                if not paid_enabled:
                    raw_voices = [v for v in raw_voices if bool(v.get("is_free", True))]
                model_filter = str(item.get("model_filter", "all")).strip()
                if model_filter and model_filter != "all":
                    raw_voices = [v for v in raw_voices if str(v.get("model", "")) == model_filter]

            if provider == "edge":
                by_id = {str(v.get("id", "")): v for v in raw_voices}
                for cv in prov_spec.get("voices", []):
                    cv_id = str(cv.get("id", ""))
                    if cv_id.endswith("::custom"):
                        if cv_id in by_id:
                            by_id[cv_id]["name"] = cv["name"]
                        else:
                            raw_voices.append(dict(cv))

            if provider == "local_tts_api":
                custom_v = str(item.get("custom_voice", "") or "").strip()
                if custom_v and not any(str(v.get("id", "")) == custom_v for v in raw_voices):
                    raw_voices = [{
                        "id": custom_v,
                        "name": custom_v,
                        "gender": None,
                        "lang": "multi",
                    }] + raw_voices

            lang_voices = self._filter_voices_by_lang(raw_voices, cur_lang)
            if provider == "fish_audio":
                curated_for_lang = [
                    dict(v)
                    for v in prov_spec.get("voices", [])
                    if str(v.get("lang", "")).strip().lower() == cur_lang
                ]
                if curated_for_lang:
                    seen_vids = {str(v.get("id", "")).strip() for v in lang_voices}
                    for cv in curated_for_lang:
                        cv_id = str(cv.get("id", "")).strip()
                        if cv_id and cv_id not in seen_vids:
                            seen_vids.add(cv_id)
                            lang_voices.append(cv)
                if not lang_voices:
                    lang_voices = [{
                        "id": "default",
                        "name": tr("tts.fish_default_voice", "Стандартний голос (M)"),
                        "gender": "male",
                        "lang": "multi",
                    }]
            if provider == "edge" and not lang_voices:
                lang_voices = self._get_dynamic_edge_voices(cur_lang)
            if not lang_voices:
                continue
            title = (
                tr("local_tts.card.title", "Локальний TTS-сервер (OpenAI API)")
                if provider == "local_tts_api"
                else str(item.get("title", prov_spec["title"])).strip() or prov_spec["title"]
            )
            available.append({
                "id": f"online:{item_id}",
                "title": title,
                "voices": lang_voices,
            })

        return available


    def _get_dynamic_edge_voices(self, target_lang: str) -> List[Dict[str, Any]]:
        """Динамічно підтягує голоси Microsoft Edge-TTS для будь-якої мови (наприклад, ja, it, ko) із кешем на диску."""
        lang = str(target_lang or "").strip().lower()
        if not lang:
            return []
        if lang in self._edge_dynamic_cache:
            return list(self._edge_dynamic_cache[lang])

        cache_file = DATA_DIR / "edge_voices_cache.json"
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    for k, v in cached.items():
                        if isinstance(v, list):
                            self._edge_dynamic_cache[str(k).lower()] = v
                    if lang in self._edge_dynamic_cache:
                        return list(self._edge_dynamic_cache[lang])
            except Exception:
                pass

        try:
            voices_raw = self._fetch_edge_tts_voices_raw()
            grouped = self._group_edge_voices_by_lang(voices_raw)
            if grouped:
                self._edge_dynamic_cache.update(grouped)
                try:
                    cache_file.write_text(json.dumps(grouped, ensure_ascii=False), encoding="utf-8")
                except Exception:
                    pass
                return list(self._edge_dynamic_cache.get(lang, []))
        except Exception:
            pass
        return []


    def get_voices_for_engine(self, engine_id: str, *, ignore_gender_filter: bool = False) -> List[Dict[str, Any]]:
        gender_filter = (
            "both"
            if ignore_gender_filter
            else str(config.get("voice_gender_filter", "both")).strip().lower()
        )
        for entry in self.get_available_active_engines():
            if entry["id"] == engine_id:
                voices = list(entry.get("voices", []))
                if gender_filter in ("female", "male"):
                    filtered = [v for v in voices if v.get("gender") in (gender_filter, None)]
                    return filtered
                return voices
        return []


    def pending_queue_size(self) -> int:
        """Повертає поточну кількість фраз у черзі озвучення."""
        return int(self._queue.qsize())


    def speak(
        self,
        text: str,
        save_history: bool = True,
        audio_file: str = "",
        skip_spellcheck: bool = False,
        mirror_twitch: bool = True,
        is_viewer_chat: bool = False,
        engine_override: str = "",
        voice_override: str = "",
        volume_override: Optional[int] = None,
        chat_user: str = "",
        chat_msg_id: str = "",
        speed_override: Optional[float] = None,
        broadcast_obs: bool = True,
        update_last_spoken: bool = True,
        is_selection_reader: bool = False,
    ) -> None:
        """Додає текст або готовий аудіофайл швидкої фрази у чергу на озвучення."""
        clean = text.strip()
        if not clean and not audio_file:
            return
        # Якщо аудіофайл не передано напряму, перевіряємо, чи є серед швидких фраз записаний файл для цього тексту
        resolved_audio = audio_file.strip()
        if not resolved_audio and clean and not is_selection_reader:
            for qp in config.get("quick_phrases", []):
                if str(qp.get("text", "")).strip() == clean and qp.get("audio_file"):
                    cand = Path(str(qp["audio_file"]))
                    if not cand.is_absolute():
                        cand = BASE_DIR / cand
                    if cand.exists():
                        resolved_audio = str(cand)
                        break

        if not is_viewer_chat and update_last_spoken:
            self._last_spoken_text = clean or Path(resolved_audio).stem
            self._last_spoken_audio_file = resolved_audio
            self._last_spoken_skip_spellcheck = bool(skip_spellcheck)
            self._last_spoken_mirror_twitch = bool(mirror_twitch)
        if save_history and clean:
            config.add_recent_phrase(clean)
            self.history_updated.emit()
        queue_snapshot = self._capture_queue_snapshot(
            engine_override=str(engine_override or "").strip(),
            voice_override=str(voice_override or "").strip(),
            speed_override=speed_override,
            broadcast_obs=broadcast_obs,
            is_selection_reader=is_selection_reader,
            is_viewer_chat=is_viewer_chat,
        )
        payload = (
            f"__FILE__{resolved_audio}||{clean}" if resolved_audio else clean,
            False,
            bool(skip_spellcheck),
            bool(mirror_twitch),
            bool(is_viewer_chat),
            str(engine_override or "").strip(),
            str(voice_override or "").strip(),
            int(volume_override) if volume_override is not None else None,
            str(chat_user or "").strip().lower(),
            str(chat_msg_id or "").strip(),
            queue_snapshot,
        )
        self.status_changed.emit(tr("tts.status.queued", "⏳ У черзі на озвучення..."))
        if (
            not is_viewer_chat
            and not is_selection_reader
            and bool(config.get("selection_reader_pause_on_own_speech", True))
        ):
            self._put_own_speech_ahead_of_selection(payload)
            if self._current_is_selection_reader:
                self._pause_selection_requested = True
                self._cancel_batch = True
                self._cancel_active_synthesis_backends()
                audio_router.stop()
        else:
            self._queue.put(payload)

    def _capture_queue_snapshot(
        self,
        engine_override: str = "",
        voice_override: str = "",
        speed_override: Optional[float] = None,
        broadcast_obs: bool = True,
        is_selection_reader: bool = False,
        is_viewer_chat: bool = False,
    ) -> Dict[str, Any]:
        """Знімає копію активних налаштувань TTS/DSP для фрази в момент постановки в чергу."""
        snap_eng = str(engine_override or config.get("active_engine", "") or "").strip()
        snap_voice = str(voice_override or ("" if engine_override else config.get("active_voice", "")) or "").strip()
        snap_dsp = copy.deepcopy(get_engine_dsp_settings(snap_eng, snap_voice)) if snap_eng else None
        force_noisy_gate = bool(is_selection_reader or is_viewer_chat)
        if force_noisy_gate and snap_eng:
            snap_dsp = ensure_forced_noise_gate_dsp(snap_dsp, snap_eng, snap_voice)
        if speed_override is not None:
            spd = max(0.5, min(2.0, float(speed_override)))
            if abs(spd - 1.0) > 0.01:
                if not isinstance(snap_dsp, dict):
                    snap_dsp = copy.deepcopy(DEFAULT_DSP_SETTINGS)
                if bool(snap_dsp.get("speed_enabled", False)):
                    base_rate = float(snap_dsp.get("speed_rate", 1.0) or 1.0)
                    snap_dsp["speed_rate"] = round(max(0.5, min(2.5, base_rate * spd)), 2)
                else:
                    snap_dsp["speed_enabled"] = True
                    snap_dsp["speed_rate"] = round(spd, 2)
        online_item_snap: Optional[Dict[str, Any]] = None
        if snap_eng.startswith("online:"):
            tag = snap_eng.split(":", 1)[1] if ":" in snap_eng else "edge"
            if tag != "edge":
                for entry in config.get("online_items", []):
                    if isinstance(entry, dict) and str(entry.get("id", "")) == tag:
                        online_item_snap = {
                            str(k): copy.deepcopy(v)
                            for k, v in entry.items()
                            if k != "custom_voices"
                        }
                        break
        return {
            "engine": snap_eng,
            "voice": snap_voice,
            "app_language": str(config.get("app_language", "uk") or "uk").strip().lower() or "uk",
            "normalize_numbers_enabled": bool(config.get("normalize_numbers_enabled", True)),
            "split_sentences_enabled": bool(config.get("split_sentences_enabled", True)),
            "word_replacements_enabled": bool(config.get("word_replacements_enabled", True)),
            "word_replacements": copy.deepcopy(config.get("word_replacements", []) or []),
            "dsp": snap_dsp,
            "online_item": online_item_snap,
            "broadcast_obs": bool(broadcast_obs),
            "is_selection_reader": bool(is_selection_reader),
            "force_noisy_gate": bool(force_noisy_gate),
        }

    def _resolve_sentence_split_bounds(self, engine_id: str, snapshot: Optional[Dict[str, Any]] = None) -> Tuple[int, int]:
        """Повертає `(first_min_len, rest_min_len)` для швидкого старту 1-го речення та захисту від RPM на решті."""
        eng = str(engine_id or "").strip()
        if not eng and isinstance(snapshot, dict):
            eng = str(snapshot.get("engine", "") or "").strip()
        if eng.startswith("online:"):
            tag = eng.split(":", 1)[1] if ":" in eng else ""
            prov = ""
            online_snap = snapshot.get("online_item") if isinstance(snapshot, dict) else None
            if isinstance(online_snap, dict):
                prov = str(online_snap.get("provider", "") or "").strip().lower()
            if not prov and tag:
                for entry in config.get("online_items", []):
                    if isinstance(entry, dict) and str(entry.get("id", "")).strip() == tag:
                        prov = str(entry.get("provider", "") or "").strip().lower()
                        break
            if not prov and tag == "edge":
                prov = "edge"
            if prov == "azure":
                return 25, 150
            if prov == "silero_bot":
                return 25, 180
            if prov and prov != "local_tts_api":
                return 25, 90
        return 25, 25

    def _resolve_sentence_split_min_len(self, engine_id: str, snapshot: Optional[Dict[str, Any]] = None) -> int:
        """Підбирає мінімальну довжину наступних речень перед поділом з урахуванням RPM/лімітів провайдера."""
        return self._resolve_sentence_split_bounds(engine_id, snapshot)[1]

    def _prepare_tts_synth_text(self, text: str, snap: Optional[Dict[str, Any]] = None) -> str:
        """Застосовує словник вимови, нормалізацію чисел/знаків та базові наголоси перед синтезом."""
        s = snap if isinstance(snap, dict) else {}
        snap_lang = str(s.get("app_language") or config.get("app_language", "uk")).strip().lower() or "uk"
        snap_wr_enabled = (
            bool(s["word_replacements_enabled"])
            if "word_replacements_enabled" in s
            else bool(config.get("word_replacements_enabled", True))
        )
        snap_wr_rules = s.get("word_replacements") if "word_replacements" in s else config.get("word_replacements", [])
        snap_norm = (
            bool(s["normalize_numbers_enabled"])
            if "normalize_numbers_enabled" in s
            else bool(config.get("normalize_numbers_enabled", True))
        )
        out = apply_word_replacements(text, snap_wr_rules if isinstance(snap_wr_rules, list) else [], enabled=snap_wr_enabled)
        out = normalize_tts_text(out, snap_lang) if snap_norm else out
        return apply_default_stress_fixes(out)

    @staticmethod
    def _apply_dsp_with_snapshot(
        samples: np.ndarray,
        sr: int,
        engine_id: str,
        voice_id: str,
        dsp_override: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        if isinstance(dsp_override, dict):
            return apply_engine_dsp(samples, sr, engine_id, voice_id, dsp_override)
        return apply_engine_dsp(samples, sr, engine_id, voice_id)


    def speak_quick_phrase(self, qp: Dict[str, Any]) -> None:
        """Озвучує швидку фразу: якщо є збережений аудіофайл — відтворює його миттєво без повторного синтезу."""
        text = str(qp.get("text", "")).strip()
        audio_file = str(qp.get("audio_file", "")).strip()
        if audio_file:
            cand = Path(audio_file)
            if not cand.is_absolute():
                cand = BASE_DIR / cand
            if cand.exists():
                self.speak(
                    text or str(qp.get("title", "")),
                    save_history=bool(text),
                    audio_file=str(cand),
                    skip_spellcheck=True,
                )
                return
        if text:
            self.speak(text, save_history=True, skip_spellcheck=True)


    def speak_quick_text(self, text: str) -> None:
        """Озвучує швидку фразу з гарячої клавіші без AI-перевірки орфографії."""
        clean = str(text or "").strip()
        if clean:
            self.speak(clean, save_history=True, skip_spellcheck=True)


    def synthesize_to_file(self, text: str, dest_path: Path) -> Tuple[bool, str]:
        """Синтезує текст активним голосом (або запасним при збої) та зберігає результат у .wav файл."""
        clean = text.strip()
        if not clean:
            return False, tr("tts.err.enter_text_record", "Введіть текст для запису озвучки.")
        try:
            samples, sr, _ = self._synthesize_with_fallback(clean)
            if samples is None or len(samples) == 0:
                return False, tr("tts.err.gen_audio_failed", "Не вдалося згенерувати звук.")
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(dest_path), samples, sr, subtype="PCM_16")
            return True, str(dest_path)
        except Exception as exc:
            return False, translate_error_message(format_exception_message(exc))


    def clear_audio_cache(self) -> None:
        """Очищає кеш синтезованих аудіофрагментів у пам'яті та на диску."""
        self._audio_cache.clear()


    def flush_audio_cache(self) -> None:
        """Зберігає індекс дискового кешу на диск."""
        self._audio_cache.flush()


    def shutdown(self) -> None:
        """Зупиняє фонові таймери прогріву, чергу синтезу та вивантажує всі локальні моделі/сервери при виході."""
        self._running = False
        self._cancel_batch = True
        with self._warmup_lock:
            if self._warmup_timer is not None:
                try:
                    self._warmup_timer.cancel()
                except Exception:
                    pass
                self._warmup_timer = None
        for evt in list(self._download_cancel_flags.values()):
            try:
                evt.set()
            except Exception:
                pass
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        try:
            from core.llama_tts import shutdown_llama_tts
            shutdown_llama_tts()
        except Exception:
            pass
        try:
            from core.omnivoice_tts import shutdown_omnivoice_tts
            shutdown_omnivoice_tts()
        except Exception:
            pass
        try:
            from core.kokoro_onnx_tts import kokoro_onnx_engine
            kokoro_onnx_engine.unload()
        except Exception:
            pass
        try:
            worker = getattr(self, "_local_worker", None)
            if worker is not None:
                worker.shutdown()
            remote = getattr(self, "_remote_loaded_engines", None)
            if remote is not None:
                remote.clear()
        except Exception:
            pass
        with self._model_lock:
            self._piper_cache.clear()
            self._release_silero_cache_locked()
            self._holos_model = None
            for obj in (
                getattr(self._teratts_accent, "accents", None),
                getattr(getattr(self._teratts_model, "tokenizer", None), "dic", None),
            ):
                if obj is not None and hasattr(obj, "close"):
                    try:
                        obj.close()
                    except Exception:
                        pass
            self._teratts_accent = None
            self._teratts_model = None
            self._warmed_models.clear()


    def _build_audio_cache_key(
        self,
        synth_text: str,
        engine_id: str,
        voice_id: str,
        dsp_override: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Any, ...]:
        dsp = dsp_override if isinstance(dsp_override, dict) else get_engine_dsp_settings(engine_id, voice_id)
        dsp_sig = tuple(sorted((str(k), str(v)) for k, v in dsp.items()))
        lang = str((snapshot or {}).get("app_language") or config.get("app_language", "uk")).strip().lower()
        wr_enabled = (
            bool(snapshot["word_replacements_enabled"])
            if isinstance(snapshot, dict) and "word_replacements_enabled" in snapshot
            else bool(config.get("word_replacements_enabled", True))
        )
        wr_rules = (
            snapshot.get("word_replacements")
            if isinstance(snapshot, dict) and "word_replacements" in snapshot
            else config.get("word_replacements", [])
        )
        wr_sig = (
            tuple(
                (str(r.get("source", "")), str(r.get("target", "")), bool(r.get("whole_word", True)))
                for r in (wr_rules or [])
                if isinstance(r, dict) and bool(r.get("enabled", True)) and str(r.get("source", "")).strip()
            )
            if wr_enabled
            else ()
        )
        online_sig = ""
        if engine_id.startswith("online:"):
            tag = engine_id.split(":", 1)[1] if ":" in engine_id else "edge"
            if tag != "edge":
                snap_item = (snapshot or {}).get("online_item") if isinstance(snapshot, dict) else None
                item_src: Optional[Dict[str, Any]] = (
                    snap_item if (isinstance(snap_item, dict) and str(snap_item.get("id", "")) == tag) else None
                )
                if item_src is None:
                    for entry in config.get("online_items", []):
                        if isinstance(entry, dict) and str(entry.get("id")) == tag:
                            item_src = entry
                            break
                if item_src is not None:
                    safe_item = {
                        str(k): v
                        for k, v in item_src.items()
                        if str(k).lower() not in {"api_key", "apikey", "token", "secret", "secret_key", "password"}
                        and str(k) != "custom_voices"
                    }
                    online_sig = json.dumps(safe_item, sort_keys=True, ensure_ascii=False, default=str)
        ov_sig = ""
        if engine_id == "omnivoice":
            from core.omnivoice_tts import get_omnivoice_cache_signature

            ov_sig = get_omnivoice_cache_signature()
        elif engine_id in ("qwen3_tts", "zonos3_mini"):
            ref_path_val = str(config.get(f"{engine_id}_ref_path", "") or "").strip()
            ref_stat = ""
            if ref_path_val:
                try:
                    st = Path(ref_path_val).stat()
                    ref_stat = f"{ref_path_val}|{st.st_size}|{st.st_mtime_ns}"
                except OSError:
                    ref_stat = ref_path_val
            ref_txt = str(config.get("qwen3_tts_ref_text", "") or "").strip() if engine_id == "qwen3_tts" else ""
            ov_sig = f"{engine_id}:{ref_stat}:{ref_txt}"
        if engine_id == "kokoro_82m":
            from core.llama_tts import resolve_kokoro_device

            ov_sig = f"{ov_sig}|dev:{resolve_kokoro_device()}"
        elif engine_id == "soprano_1_1":
            from core.llama_tts import resolve_soprano_device

            ov_sig = f"{ov_sig}|dev:{resolve_soprano_device()}"
        return (synth_text, engine_id, voice_id, dsp_sig, lang, wr_sig, online_sig, ov_sig)


    def _cache_lookup(self, key: Tuple[Any, ...]) -> Optional[Tuple[np.ndarray, int, str]]:
        return self._audio_cache.lookup(key)


    def _cache_store(self, key: Tuple[Any, ...], samples: np.ndarray, sr: int, title: str) -> None:
        self._audio_cache.store(key, samples, sr, title)


    def _synthesize_with_fallback(
        self,
        text: str,
        engine_override: str = "",
        voice_override: str = "",
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int, str]:
        """
        Виконує синтез через Головний TTS + його налаштування DSP (з розумним кешем повтору).
        Якщо Головний TTS дав збій і обрано Запасний TTS — автоматично перемикається на Запасний TTS + його DSP.
        """
        snap = snapshot if isinstance(snapshot, dict) else {}
        engine_id = str(engine_override or snap.get("engine") or config.get("active_engine", "")).strip()
        voice_id = str(
            voice_override
            or (snap.get("voice") if (not engine_override or engine_override == snap.get("engine")) else "")
            or ("" if engine_override else config.get("active_voice", ""))
        ).strip()

        snap_lang = str(snap.get("app_language") or "").strip().lower()
        available = (
            self.get_available_active_engines(lang_override=snap_lang)
            if snap_lang and snap_lang != self._current_lang()
            else self.get_available_active_engines()
        )
        if not available:
            raise RuntimeError(tr("tts.err.no_active_tts", "Не вибрано жодного активного TTS. Встановіть голос або додайте онлайн-голос."))

        eng_entry = next((a for a in available if a["id"] == engine_id), available[0])
        primary_id = eng_entry["id"]
        voices = eng_entry.get("voices", [])
        valid_voice_ids = [v["id"] for v in voices]
        primary_voice = voice_id if voice_id in valid_voice_ids else (valid_voice_ids[0] if valid_voice_ids else "")
        primary_title = eng_entry["title"]

        snap_dsp = (
            snap.get("dsp")
            if isinstance(snap.get("dsp"), dict) and primary_id == str(snap.get("engine") or "")
            else None
        )
        force_noisy_gate = bool(snap.get("force_noisy_gate", False))
        if force_noisy_gate:
            base_dsp = snap_dsp if isinstance(snap_dsp, dict) else get_engine_dsp_settings(primary_id, primary_voice)
            forced_dsp = ensure_forced_noise_gate_dsp(base_dsp, primary_id, primary_voice)
            if forced_dsp is not None and (isinstance(snap_dsp, dict) or forced_dsp.get("gate_enabled")):
                snap_dsp = forced_dsp
        snap_item = (
            snap.get("online_item")
            if isinstance(snap.get("online_item"), dict) and primary_id == str(snap.get("engine") or "")
            else None
        )

        synth_text = self._prepare_tts_synth_text(text, snap)

        from core.omnivoice_tags import (
            build_active_reaction_specs,
            expand_omnivoice_tags,
            strip_omnivoice_tags,
        )

        ui_lang_cur = str(snap.get("app_language") or config.get("app_language") or config.get("ui_language") or "uk")

        def _for_engine_tags(raw_txt: str, target_eng: str) -> str:
            if target_eng == "omnivoice" and bool(config.get("reaction_omnivoice_enabled", True)):
                specs = build_active_reaction_specs(config.data, engine_id="omnivoice", ui_lang=ui_lang_cur, base_dir=BASE_DIR)
                return expand_omnivoice_tags(raw_txt, specs=specs, ui_lang=ui_lang_cur)
            stripped = strip_omnivoice_tags(raw_txt)
            return stripped if stripped else raw_txt

        primary_synth_text = _for_engine_tags(synth_text, primary_id)
        cache_key = (
            self._build_audio_cache_key(primary_synth_text, primary_id, primary_voice, dsp_override=snap_dsp, snapshot=snap)
            if snap
            else self._build_audio_cache_key(primary_synth_text, primary_id, primary_voice)
        )
        cached = self._cache_lookup(cache_key)
        if cached is not None:
            return cached

        fb_id = str(config.get("fallback_engine", "")).strip()
        fb_voice = str(config.get("fallback_voice", "")).strip()
        fb_entry = next((a for a in available if a["id"] == fb_id), None) if fb_id else None
        fb_voices = fb_entry.get("voices", []) if fb_entry else []
        fb_valid_ids = [v["id"] for v in fb_voices]
        resolved_fb_voice = fb_voice if fb_voice in fb_valid_ids else (fb_valid_ids[0] if fb_valid_ids else "")
        has_fallback = bool(fb_entry and resolved_fb_voice and (fb_id != primary_id or resolved_fb_voice != primary_voice))

        try:
            self.status_changed.emit(tr("tts.status.synth", "Синтез ({title})...", title=primary_title))
            samples, sr = (
                self._synthesize_dispatch(primary_id, primary_voice, primary_synth_text, 1.0, item_override=snap_item)
                if snap_item is not None
                else self._synthesize_dispatch(primary_id, primary_voice, primary_synth_text, 1.0)
            )
            samples, sr = self._apply_dsp_with_snapshot(samples, sr, primary_id, primary_voice, snap_dsp)
            self._cache_store(cache_key, samples, sr, primary_title)
            return samples, sr, primary_title
        except Exception as primary_exc:
            from core.llama_tts import Qwen3SynthesisCancelledError
            from core.omnivoice_tts import OmniVoiceSynthesisCancelledError
            from core.telegram_silero import SynthesisCancelledError

            if self._cancel_batch or isinstance(primary_exc, (SynthesisCancelledError, Qwen3SynthesisCancelledError, OmniVoiceSynthesisCancelledError)):
                raise
            if has_fallback and fb_entry:
                fb_title = fb_entry["title"]
                print(
                    f"[TTSManager] Збій основного TTS ({primary_title}: {primary_exc}). Перемикання на запасний TTS ({fb_title})...",
                    file=sys.stderr,
                )
                fb_synth_text = _for_engine_tags(synth_text, fb_id)
                fb_dsp = (
                    ensure_forced_noise_gate_dsp(
                        get_engine_dsp_settings(fb_id, resolved_fb_voice), fb_id, resolved_fb_voice
                    )
                    if force_noisy_gate
                    else None
                )
                fb_cache_key = (
                    self._build_audio_cache_key(fb_synth_text, fb_id, resolved_fb_voice, dsp_override=fb_dsp, snapshot=snap)
                    if snap
                    else self._build_audio_cache_key(fb_synth_text, fb_id, resolved_fb_voice, dsp_override=fb_dsp)
                )
                fb_cached = self._cache_lookup(fb_cache_key)
                if fb_cached is not None:
                    return fb_cached
                self.status_changed.emit(tr("tts.status.fallback_synth", "⚡ Запасний TTS ({title})...", title=fb_title))
                samples, sr = self._synthesize_dispatch(fb_id, resolved_fb_voice, fb_synth_text, 1.0)
                samples, sr = self._apply_dsp_with_snapshot(samples, sr, fb_id, resolved_fb_voice, fb_dsp)
                self._cache_store(fb_cache_key, samples, sr, fb_title)
                return samples, sr, fb_title
            # Retry the selected engine once when no usable backup is configured.
            # This shared path covers local engines and every online provider.
            self.status_changed.emit(
                tr("tts.status.retrying", "Не вдалося озвучити. Повторна спроба ({title})...", title=primary_title)
            )
            print(
                f"[TTSManager] Повторна спроба синтезу через {primary_title} після помилки: {primary_exc}",
                file=sys.stderr,
                flush=True,
            )
            try:
                samples, sr = (
                    self._synthesize_dispatch(primary_id, primary_voice, primary_synth_text, 1.0, item_override=snap_item)
                    if snap_item is not None
                    else self._synthesize_dispatch(primary_id, primary_voice, primary_synth_text, 1.0)
                )
                samples, sr = self._apply_dsp_with_snapshot(samples, sr, primary_id, primary_voice, snap_dsp)
                self._cache_store(cache_key, samples, sr, primary_title)
                return samples, sr, primary_title
            except Exception as retry_exc:
                if self._cancel_batch or isinstance(retry_exc, (SynthesisCancelledError, Qwen3SynthesisCancelledError, OmniVoiceSynthesisCancelledError)):
                    raise
                print(
                    f"[TTSManager] Повторна спроба через {primary_title} також завершилась помилкою: {retry_exc}",
                    file=sys.stderr,
                    flush=True,
                )
                raise retry_exc


    def repeat_last(self) -> None:
        """Повторює останню озвучену фразу (із кешу, якщо голос/DSP не змінилися)."""
        if self._last_spoken_audio_file and Path(self._last_spoken_audio_file).exists():
            self.speak(
                self._last_spoken_text,
                save_history=False,
                audio_file=self._last_spoken_audio_file,
                skip_spellcheck=True,
                mirror_twitch=self._last_spoken_mirror_twitch,
            )
        elif self._last_spoken_text:
            if (
                bool(config.get("ai_spellcheck_enabled", False))
                and not self._last_spoken_skip_spellcheck
                and self._last_corrected_pair is not None
                and self._last_corrected_pair[0] == self._last_spoken_text
            ):
                self._queue.put((
                    self._last_corrected_pair[1],
                    False,
                    True,
                    self._last_spoken_mirror_twitch,
                    False,
                    "",
                    "",
                    None,
                    "",
                    "",
                    self._capture_queue_snapshot(),
                ))
                return
            self.speak(
                self._last_spoken_text,
                save_history=False,
                skip_spellcheck=self._last_spoken_skip_spellcheck,
                mirror_twitch=self._last_spoken_mirror_twitch,
            )
        else:
            recents = config.get("recent_phrases", [])
            if recents:
                self.speak(recents[0], save_history=False)


    @staticmethod
    def _is_selection_queue_item(q: Any) -> bool:
        if not (isinstance(q, tuple) and len(q) >= 11 and isinstance(q[10], dict)):
            return False
        return bool(q[10].get("is_selection_reader", False))

    def _put_own_speech_ahead_of_selection(self, payload: Any) -> None:
        """Вставляє власну фразу перед елементами читання виділеного тексту в черзі."""
        with self._queue.mutex:
            items = list(self._queue.queue)
            insert_idx = None
            for idx, item in enumerate(items):
                if self._is_selection_queue_item(item):
                    insert_idx = idx
                    break
            if insert_idx is not None:
                items.insert(insert_idx, payload)
                self._queue.queue.clear()
                self._queue.queue.extend(items)
                self._queue.unfinished_tasks += 1
                self._queue.not_empty.notify()
                return
        self._queue.put(payload)

    def _put_selection_resume_after_own_speech(self, payload: Any) -> None:
        """Повертає призупинене читання одразу після власних фраз і перед новими задачами читання."""
        with self._queue.mutex:
            items = list(self._queue.queue)
            insert_idx = len(items)
            for idx, item in enumerate(items):
                if self._is_selection_queue_item(item):
                    insert_idx = idx
                    break
            items.insert(insert_idx, payload)
            self._queue.queue.clear()
            self._queue.queue.extend(items)
            self._queue.unfinished_tasks += 1
            self._queue.not_empty.notify()

    @staticmethod
    def _cancel_active_synthesis_backends() -> None:
        try:
            from core.telegram_silero import telegram_silero

            telegram_silero.cancel_active_synthesis()
        except Exception:
            pass
        try:
            from core.llama_tts import cancel_qwen3_synthesis

            cancel_qwen3_synthesis()
        except Exception:
            pass
        try:
            from core.omnivoice_tts import cancel_omnivoice_synthesis

            cancel_omnivoice_synthesis()
        except Exception:
            pass

    def stop_current(self) -> None:
        """
        1 натискання зупиняє поточну озвучку без видалення черги;
        3 швидких натискання підряд (протягом 0.9 с) зупиняють усе та очищують чергу.
        """
        now = time.monotonic()
        lock = getattr(self, "_stop_tap_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._stop_tap_lock = lock
        with lock:
            taps = getattr(self, "_stop_tap_times", None)
            if taps is None:
                taps = deque(maxlen=4)
                self._stop_tap_times = taps
            while taps and (now - taps[0]) > 0.9:
                taps.popleft()
            taps.append(now)
            clear_all = len(taps) >= 3
            if clear_all:
                taps.clear()

        self._pause_selection_requested = False
        self._cancel_batch = True
        if clear_all:
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                except queue.Empty:
                    break
        self._cancel_active_synthesis_backends()
        audio_router.stop()
        obs_server.broadcast_clear()
        if clear_all:
            self.status_changed.emit(tr("tts.status.stopped_all", "Зупинено (чергу очищено)"))
        else:
            self.status_changed.emit(tr("tts.status.stopped", "Зупинено"))


    def _cancel_active_chat_playback(self, status_text: str, *, clear_obs: bool = True) -> None:
        self._cancel_batch = True
        self._cancel_active_synthesis_backends()
        audio_router.stop()
        if clear_obs:
            obs_server.broadcast_clear()
        self.status_changed.emit(status_text)


    def _prune_queue(self, should_drop) -> int:
        removed = 0
        with self._queue.mutex:
            kept: List[Any] = []
            while self._queue.queue:
                queued = self._queue.queue.popleft()
                if queued is not None and should_drop(queued):
                    removed += 1
                    self._queue.unfinished_tasks = max(0, self._queue.unfinished_tasks - 1)
                else:
                    kept.append(queued)
            self._queue.queue.extend(kept)
            if self._queue.unfinished_tasks == 0:
                self._queue.all_tasks_done.notify_all()
        return removed


    def stop_chat_tts(self) -> None:
        """Зупиняє поточну озвучку повідомлення чату та очищає чергу чату (не перериває власну мову)."""
        self._prune_queue(lambda q: bool(q[4]) if isinstance(q, tuple) and len(q) >= 5 else False)
        if self._current_is_viewer_chat:
            self._cancel_active_chat_playback(tr("tts.status.chat_stopped", "Озвучку чату зупинено"))

    def stop_selection_tts(self) -> None:
        """Зупиняє озвучку виділеного тексту / буфера та прибирає лише її задачі з черги."""
        self._pause_selection_requested = False
        self._prune_queue(self._is_selection_queue_item)
        if self._current_is_selection_reader:
            self._cancel_active_chat_playback(
                tr("tts.status.selection_stopped", "Читання тексту зупинено"),
                clear_obs=False,
            )


    def cancel_chat_by_moderation(self, event_type: str, target_user: str = "", target_msg_id: str = "") -> int:
        """Скасовує озвучку в черзі або в ефірі, якщо повідомлення/користувача замутили або видалили."""
        ev = str(event_type or "").strip().lower()
        t_user = str(target_user or "").strip().lower()
        t_id = str(target_msg_id or "").strip()

        def _matches_tuple(is_chat: bool, q_user: str, q_id: str) -> bool:
            if not is_chat:
                return False
            if ev == "clearchat":
                return True if not t_user else (q_user == t_user)
            if ev == "clearmsg":
                if t_id and q_id:
                    return q_id == t_id
                return bool(t_user and q_user == t_user)
            return False

        removed = self._prune_queue(
            lambda q: _matches_tuple(
                bool(q[4]) if isinstance(q, tuple) and len(q) >= 5 else False,
                str(q[8]).lower() if isinstance(q, tuple) and len(q) >= 9 else "",
                str(q[9]) if isinstance(q, tuple) and len(q) >= 10 else "",
            )
        )
        if _matches_tuple(self._current_is_viewer_chat, self._current_chat_user, self._current_chat_msg_id):
            removed += 1
            self._cancel_active_chat_playback(tr("tts.status.chat_moderated", "Повідомлення чату видалено модератором"))
        return removed


    def play_sample_preview(self, sample_filename: str, monitor_only: bool = True) -> None:
        """Відтворює заготовлений .wav-зразок голосу в окремому потоці."""
        p = Path(sample_filename)
        sample_path = p if p.is_absolute() and p.exists() else (SAMPLES_DIR / sample_filename)
        if not sample_path.exists() and getattr(sys, "frozen", False):
            bundled_alt = BUNDLE_DIR / "data" / "samples" / sample_filename
            if bundled_alt.exists():
                sample_path = bundled_alt
        if not sample_path.exists():
            alt = BASE_DIR / sample_filename
            if alt.exists():
                sample_path = alt
        if not sample_path.exists():
            self.error_occurred.emit(tr("tts.err.sample_not_found", "Зразок не знайдено: {name}", name=sample_filename))
            return

        # Новий запит одразу зупиняє поточне прослуховування і скасовує всі попередні,
        # що ще чекають у черзі (раніше кожне натискання ставало в чергу і програвалося по колу).
        gen = audio_router.begin_exclusive_playback()

        def _run():
            if gen != audio_router.current_generation:
                return
            try:
                self.status_changed.emit(tr("tts.status.previewing", "Прослуховування: {name}...", name=sample_path.name))
            except RuntimeError:
                return
            try:
                audio_router.play_wav_file(
                    sample_path,
                    monitor_only=monitor_only,
                    generation=gen,
                    trim_leading_silence=True,
                )
            except Exception as exc:
                try:
                    self.error_occurred.emit(
                        tr("tts.err.sample_play_failed", "Не вдалося відтворити {name}: {err}", name=sample_path.name, err=str(exc))
                    )
                except RuntimeError:
                    pass
            finally:
                if gen == audio_router.current_generation:
                    try:
                        self.status_changed.emit(tr("ui_113", "Система готова"))
                    except RuntimeError:
                        pass

        threading.Thread(target=_run, daemon=True).start()


    @staticmethod
    def _load_reaction_audio_samples(audio_path: Path) -> Tuple[np.ndarray, int]:
        """Завантажує аудіофайл звукової команди (.wav/.mp3/.ogg/.flac) у float32-масив."""
        if not audio_path.is_file():
            raise RuntimeError(
                tr("tts.err.quick_audio_missing", "Аудіофайл швидкої фрази не знайдено: {name}", name=audio_path.name)
            )
        try:
            data, sr = sf.read(str(audio_path), dtype="float32", always_2d=False)
            samples = np.asarray(data, dtype=np.float32)
            if samples.ndim == 2 and samples.shape[1] > 2:
                samples = np.mean(samples, axis=1).astype(np.float32)
            return samples, int(sr)
        except Exception:
            # Резервне декодування через ffmpeg (напр. для m4a / нестандартного mp3)
            ff = _find_ffmpeg_exe()
            if not ff:
                raise
            proc = subprocess.run(
                [ff, "-v", "error", "-i", str(audio_path), "-f", "wav", "-acodec", "pcm_f32le", "pipe:1"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
            )
            if proc.returncode != 0 or not proc.stdout:
                raise RuntimeError(proc.stderr.decode("utf-8", errors="ignore").strip() or f"Decode failed: {audio_path.name}")
            data, sr = sf.read(io.BytesIO(proc.stdout), dtype="float32", always_2d=False)
            samples = np.asarray(data, dtype=np.float32)
            if samples.ndim == 2 and samples.shape[1] > 2:
                samples = np.mean(samples, axis=1).astype(np.float32)
            return samples, int(sr)


    @staticmethod
    def _play_with_synced_obs(
        samples: np.ndarray,
        sr: int,
        *,
        subtitle_text: str,
        duration: float,
        monitor_only: bool,
        send_primary: bool,
        vban_stream_override: Optional[str],
        extra_gain_pct: int,
    ) -> None:
        """Queue audio first, then broadcast OBS subtitles offset by real PortAudio buffer latency."""
        def _on_queued(lat_ms: float) -> None:
            from core.omnivoice_tags import strip_whisper_tags

            clean_sub = strip_whisper_tags(strip_plus_stress_marks(subtitle_text))
            if not clean_sub:
                return
            delays = compute_speech_char_delays(
                clean_sub,
                samples,
                int(sr),
                start_offset_ms=max(85.0, float(lat_ms)),
            )
            obs_server.broadcast_speech(clean_sub, duration, char_delays=delays)

        audio_router.play_samples(
            samples,
            int(sr),
            monitor_only=monitor_only,
            send_primary=send_primary,
            vban_stream_override=vban_stream_override,
            extra_gain_pct=extra_gain_pct,
            on_playback_queued=_on_queued if subtitle_text else None,
        )


    def _resolve_qwen3_stream_plan(
        self,
        text: str,
        engine_override: str = "",
        voice_override: str = "",
        snapshot: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Повертає план стримінг-синтезу для Qwen3-TTS, якщо чанк не в кеші та немає важких full-clip DSP."""
        snap = snapshot if isinstance(snapshot, dict) else {}
        engine_id = str(engine_override or snap.get("engine") or config.get("active_engine", "")).strip()
        voice_id = str(
            voice_override
            or (snap.get("voice") if (not engine_override or engine_override == snap.get("engine")) else "")
            or ("" if engine_override else config.get("active_voice", ""))
        ).strip()
        snap_lang = str(snap.get("app_language") or "").strip().lower()
        available = (
            self.get_available_active_engines(lang_override=snap_lang)
            if snap_lang and snap_lang != self._current_lang()
            else self.get_available_active_engines()
        )
        if not available:
            return None
        eng_entry = next((a for a in available if a["id"] == engine_id), available[0])
        primary_id = eng_entry["id"]
        if primary_id not in ("qwen3_tts", "zonos3_mini", "omnivoice"):
            return None
        if primary_id == "omnivoice":
            from core.omnivoice_tts import normalize_omnivoice_mode

            own_ref = str(config.get("omnivoice_ref_path", "") or "").strip()
            if normalize_omnivoice_mode() != "clone" or not (own_ref and Path(own_ref).is_file()):
                # Voice Design uses buffered WAV for full peak normalisation (+6..12 dB cleaner level)
                return None
        voices = eng_entry.get("voices", [])
        valid_voice_ids = [v["id"] for v in voices]
        primary_voice = voice_id if voice_id in valid_voice_ids else (valid_voice_ids[0] if valid_voice_ids else "")
        primary_title = eng_entry["title"]

        voice_entry_for_lang = next((v for v in voices if v["id"] == primary_voice), None)
        plan_lang = str(
            (voice_entry_for_lang or {}).get("lang")
            or (primary_voice.rsplit("_", 1)[-1] if "_" in primary_voice else "")
            or snap.get("app_language")
            or config.get("app_language")
            or "en"
        ).strip().lower()
        stress_mode = "plus" if (primary_id == "qwen3_tts" and plan_lang == "ru") else "strip"
        synth_text = format_stress_marks(self._prepare_tts_synth_text(text, snap), stress_mode)
        from core.omnivoice_tags import (
            build_active_reaction_specs,
            expand_omnivoice_tags,
            strip_omnivoice_tags,
        )

        ui_lang_cur = str(snap.get("app_language") or config.get("app_language") or config.get("ui_language") or "uk")
        if primary_id == "omnivoice" and bool(config.get("reaction_omnivoice_enabled", True)):
            specs = build_active_reaction_specs(config.data, engine_id="omnivoice", ui_lang=ui_lang_cur, base_dir=BASE_DIR)
            synth_text = expand_omnivoice_tags(synth_text, specs=specs, ui_lang=ui_lang_cur)
        else:
            stripped = strip_omnivoice_tags(synth_text)
            if stripped:
                synth_text = stripped
        snap_dsp = (
            snap.get("dsp")
            if isinstance(snap.get("dsp"), dict) and primary_id == str(snap.get("engine") or "")
            else None
        )
        force_noisy_gate = bool(snap.get("force_noisy_gate", False))
        if force_noisy_gate:
            base_dsp = snap_dsp if isinstance(snap_dsp, dict) else get_engine_dsp_settings(primary_id, primary_voice)
            forced_dsp = ensure_forced_noise_gate_dsp(base_dsp, primary_id, primary_voice)
            if forced_dsp is not None and (isinstance(snap_dsp, dict) or forced_dsp.get("gate_enabled")):
                snap_dsp = forced_dsp
        cache_key = (
            self._build_audio_cache_key(synth_text, primary_id, primary_voice, dsp_override=snap_dsp, snapshot=snap)
            if snap
            else self._build_audio_cache_key(synth_text, primary_id, primary_voice)
        )
        if self._cache_lookup(cache_key) is not None:
            return None

        dsp = snap_dsp if isinstance(snap_dsp, dict) else get_engine_dsp_settings(primary_id, primary_voice)
        any_fx = (
            bool(dsp.get("denoise_enabled", False))
            or bool(dsp.get("deess_enabled", False))
            or bool(dsp.get("speed_enabled", False))
            or bool(dsp.get("pitch_enabled", False))
            or bool(dsp.get("gate_enabled", False))
        )
        if any_fx:
            return None

        voice_entry = next((v for v in voices if str(v.get("id")) == primary_voice), None)
        lang = str((voice_entry or {}).get("lang") or (primary_voice.rsplit("_", 1)[-1] if "_" in primary_voice else "en") or "en")
        speaker = str((voice_entry or {}).get("speaker") or "")
        return {
            "primary_id": primary_id,
            "primary_voice": primary_voice,
            "primary_title": primary_title,
            "synth_text": synth_text,
            "cache_key": cache_key,
            "lang": lang,
            "speaker": speaker,
            "dsp": snap_dsp,
        }


    def _speak_qwen3_streaming_chunk(
        self,
        chunk_text: str,
        full_phrase_text: str,
        *,
        plan: Dict[str, Any],
        emit_phrase_spoken: bool,
        monitor_only: bool,
        send_primary: bool,
        vban_stream_override: Optional[str],
        extra_gain_pct: int,
        broadcast_obs: bool = True,
        on_ready_for_next: Optional[Callable[[], None]] = None,
    ) -> bool:
        """
        Стримить Qwen3-TTS / ZONOS3-Mini по мірі декодування аудіо-блоків і починає відтворення одразу з 1-го чанка.
        Повертає False, якщо сталася помилка ДО першого звуку (щоб викликач міг відпрацювати fallback/retry).
        """
        from core.llama_tts import Qwen3SynthesisCancelledError, synthesize_llama_tts_stream, synthesize_qwen3_tts_stream
        from core.omnivoice_tags import strip_omnivoice_tags
        from core.omnivoice_tts import OmniVoiceSynthesisCancelledError, synthesize_omnivoice_tts_stream
        from core.telegram_silero import SynthesisCancelledError

        primary_id = plan["primary_id"]
        primary_voice = plan["primary_voice"]
        primary_title = plan["primary_title"]
        synth_text = plan["synth_text"]
        cache_key = plan["cache_key"]
        lang = plan["lang"]
        speaker = str(plan.get("speaker") or "")

        self.status_changed.emit(tr("tts.status.synth", "Синтез ({title})...", title=primary_title))
        t0 = time.perf_counter()
        first_chunk_played = False
        first_ms = 0
        clean_chunk_text = strip_plus_stress_marks(chunk_text)
        spoken_disp = strip_plus_stress_marks(full_phrase_text)
        if primary_id == "omnivoice":
            clean_chunk_text = strip_omnivoice_tags(clean_chunk_text)
            spoken_disp = strip_omnivoice_tags(spoken_disp)

        def _dsp_chunks():
            if primary_id == "qwen3_tts":
                stream_iter = synthesize_qwen3_tts_stream(synth_text, lang=lang, speed=1.0)
            elif primary_id == "omnivoice":
                stream_iter = synthesize_omnivoice_tts_stream(synth_text, lang=lang, speed=1.0)
            else:
                stream_iter = synthesize_llama_tts_stream(primary_id, synth_text, lang=lang, voice=speaker, speed=1.0)
            for raw_chunk, sr in stream_iter:
                if self._cancel_batch or not self._running:
                    raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled")
                if raw_chunk is None or len(raw_chunk) == 0:
                    continue
                proc_chunk, proc_sr = self._apply_dsp_with_snapshot(
                    raw_chunk, sr, primary_id, primary_voice, plan.get("dsp")
                )
                if proc_chunk is not None and len(proc_chunk) > 0:
                    yield proc_chunk, proc_sr

        def _on_first_chunk(first_samples: np.ndarray, sr: int, lat_ms: float) -> None:
            nonlocal first_chunk_played, first_ms
            first_chunk_played = True
            first_ms = int((time.perf_counter() - t0) * 1000)
            self.status_changed.emit(tr("tts.status.speaking_ms", "Озвучення ({ms} мс)...", ms=first_ms))
            if emit_phrase_spoken:
                self.phrase_spoken.emit(spoken_disp)
            est_dur = max(len(first_samples) / float(max(1, sr)), len(clean_chunk_text) / 13.0)
            self.speech_started.emit(clean_chunk_text, est_dur)
            if broadcast_obs and clean_chunk_text:
                n_chars = len(clean_chunk_text)
                base_ms = max(85.0, float(lat_ms))
                step_ms = (est_dur * 1000.0) / float(max(1, n_chars))
                delays = [int(round(base_ms + i * step_ms)) for i in range(n_chars)]
                obs_server.broadcast_speech(clean_chunk_text, est_dur, char_delays=delays)

        def _on_generation_done(full_samples: np.ndarray, sr: int) -> None:
            if not self._cancel_batch and self._running and full_samples is not None and len(full_samples) > 0:
                self._cache_store(cache_key, full_samples, sr, primary_title)
            if on_ready_for_next is not None and not self._cancel_batch and self._running:
                on_ready_for_next()

        try:
            full_samples, _sr = audio_router.play_stream(
                _dsp_chunks(),
                monitor_only=monitor_only,
                send_primary=send_primary,
                vban_stream_override=vban_stream_override,
                extra_gain_pct=extra_gain_pct,
                adaptive_prebuffer=True,
                on_first_chunk=_on_first_chunk,
                on_generation_done=_on_generation_done,
            )
        except (Qwen3SynthesisCancelledError, OmniVoiceSynthesisCancelledError, SynthesisCancelledError):
            if first_chunk_played:
                self.speech_finished.emit(clean_chunk_text)
            raise
        except Exception:
            if not first_chunk_played and not self._cancel_batch:
                return False
            if first_chunk_played:
                self.speech_finished.emit(clean_chunk_text)
            raise

        if not first_chunk_played:
            if self._cancel_batch:
                raise Qwen3SynthesisCancelledError("Qwen3-TTS synthesis cancelled")
            return False

        self.speech_finished.emit(clean_chunk_text)
        if not self._cancel_batch and full_samples is not None and len(full_samples) > 0:
            self.status_changed.emit(tr("tts.status.done_ms", "Готово ({ms} мс)", ms=first_ms))
        return True


    def _worker_loop(self) -> None:
        while self._running:
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                break

            snapshot: Optional[Dict[str, Any]] = None
            if len(item) >= 11:
                text, monitor_only, skip_spellcheck, mirror_twitch, is_viewer_chat, eng_ovr, voice_ovr, vol_ovr, chat_user, chat_msg_id, raw_snap = item[:11]
                snapshot = raw_snap if isinstance(raw_snap, dict) else None
            elif len(item) >= 10:
                text, monitor_only, skip_spellcheck, mirror_twitch, is_viewer_chat, eng_ovr, voice_ovr, vol_ovr, chat_user, chat_msg_id = item[:10]
            elif len(item) >= 8:
                text, monitor_only, skip_spellcheck, mirror_twitch, is_viewer_chat, eng_ovr, voice_ovr, vol_ovr = item[:8]
                chat_user, chat_msg_id = "", ""
            elif len(item) >= 5:
                text, monitor_only, skip_spellcheck, mirror_twitch, is_viewer_chat = item[:5]
                eng_ovr, voice_ovr, vol_ovr, chat_user, chat_msg_id = "", "", None, "", ""
            elif len(item) >= 4:
                text, monitor_only, skip_spellcheck, mirror_twitch = item[:4]
                is_viewer_chat = False
                eng_ovr, voice_ovr, vol_ovr, chat_user, chat_msg_id = "", "", None, "", ""
            else:
                text, monitor_only, skip_spellcheck = item[:3]
                mirror_twitch = True
                is_viewer_chat = False
                eng_ovr, voice_ovr, vol_ovr, chat_user, chat_msg_id = "", "", None, "", ""

            send_primary = True
            vban_stream_override: Optional[str] = None
            extra_gain_pct = 100
            if is_viewer_chat:
                send_primary = bool(config.get("twitch_chat_send_vbcable", False))
                send_vban_cfg = config.get("twitch_chat_send_vban", None)
                vban_mode = str(config.get("twitch_chat_vban_mode", "same") or "same").strip().lower()
                send_vban = (vban_mode in ("same", "separate")) if send_vban_cfg is None else bool(send_vban_cfg)
                if not send_vban or vban_mode == "off":
                    vban_stream_override = ""
                elif vban_mode == "separate":
                    vban_stream_override = (
                        str(config.get("twitch_chat_vban_stream", "SilentChat") or "SilentChat").strip()[:16]
                        or "SilentChat"
                    )
                if vol_ovr is not None:
                    extra_gain_pct = max(0, min(200, int(vol_ovr)))
                else:
                    extra_gain_pct = max(0, min(200, int(config.get("twitch_chat_volume", 100))))
            elif vol_ovr is not None:
                extra_gain_pct = max(0, min(200, int(vol_ovr)))

            broadcast_obs = bool(snapshot.get("broadcast_obs", True)) if isinstance(snapshot, dict) else True
            is_selection_reader = bool(snapshot.get("is_selection_reader", False)) if isinstance(snapshot, dict) else False

            self._pause_selection_requested = False
            self._cancel_batch = False
            self._is_synthesizing = True
            self._current_is_viewer_chat = bool(is_viewer_chat)
            self._current_is_selection_reader = is_selection_reader
            self._current_chat_user = str(chat_user or "").lower()
            self._current_chat_msg_id = str(chat_msg_id or "")
            chunks: List[str] = []
            current_chunk_idx = 0

            def _enqueue_resume(
                rem_audio: Optional[Tuple[np.ndarray, int]],
                rem_chunks: List[str],
                _snap: Any = snapshot,
                _text: str = text,
                _monitor_only: bool = monitor_only,
                _eng_ovr: str = eng_ovr,
                _voice_ovr: str = voice_ovr,
                _vol_ovr: Any = vol_ovr,
            ) -> None:
                if rem_audio is None and not rem_chunks:
                    return
                snap_copy = (
                    {k: copy.deepcopy(v) for k, v in _snap.items() if k != "resume_audio"}
                    if isinstance(_snap, dict)
                    else {}
                )
                snap_copy["resume_audio"] = rem_audio
                snap_copy["resume_chunks"] = list(rem_chunks)
                snap_copy["is_selection_reader"] = True
                snap_copy["broadcast_obs"] = False
                resume_text = " ".join(rem_chunks) if rem_chunks else str(_text or "")
                resume_payload = (
                    resume_text,
                    bool(_monitor_only),
                    True,
                    False,
                    False,
                    str(_eng_ovr or ""),
                    str(_voice_ovr or ""),
                    _vol_ovr,
                    "",
                    "",
                    snap_copy,
                )
                self._put_selection_resume_after_own_speech(resume_payload)
                self.status_changed.emit(
                    tr("tts.status.selection_paused", "⏸️ Читання призупинено на час вашої фрази...")
                )

            try:
                if text.startswith("__FILE__"):
                    rest = text[len("__FILE__") :]
                    file_part, _, caption_part = rest.partition("||")
                    wav_path = Path(file_part)
                    if not wav_path.exists():
                        raise RuntimeError(tr("tts.err.quick_audio_missing", "Аудіофайл швидкої фрази не знайдено: {name}", name=wav_path.name))
                    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
                    samples = np.asarray(data, dtype=np.float32)
                    if samples.ndim == 2 and samples.shape[1] > 2:
                        samples = np.mean(samples, axis=1).astype(np.float32)
                    duration = len(samples) / float(sr) if sr > 0 else 0.0
                    display_txt = caption_part or wav_path.stem
                    self.status_changed.emit(tr("tts.status.playing_rec", "Відтворення запису..."))
                    self.speech_started.emit(display_txt, duration)
                    if caption_part and mirror_twitch:
                        self.phrase_spoken.emit(caption_part)
                    self._play_with_synced_obs(
                        samples,
                        int(sr),
                        subtitle_text=caption_part,
                        duration=duration,
                        monitor_only=monitor_only,
                        send_primary=send_primary,
                        vban_stream_override=vban_stream_override,
                        extra_gain_pct=extra_gain_pct,
                    )
                    self.speech_finished.emit(display_txt)
                    if not self._cancel_batch:
                        self.status_changed.emit(tr("tts.status.done_rec", "Готово (із запису)"))
                        if self._queue.empty():
                            self.status_changed.emit(tr("ui_113", "Система готова"))
                    continue

                # Перевіряємо, чи містить фраза активні звукові команди з прикріпленими аудіофайлами
                from core.omnivoice_tags import (
                    build_active_reaction_specs,
                    expand_omnivoice_tags,
                    format_tags_for_display,
                    split_text_for_reaction_playback,
                )

                eff_eng_id = str(eng_ovr or (snapshot or {}).get("engine") or config.get("active_engine", "") or "").strip()
                eff_voice_ovr = str(
                    voice_ovr or ((snapshot or {}).get("voice") if not eng_ovr else "") or ""
                ).strip()
                ui_lang_cur = str(
                    (snapshot or {}).get("app_language")
                    or config.get("app_language")
                    or config.get("ui_language")
                    or "uk"
                )
                split_enabled = (
                    bool(snapshot["split_sentences_enabled"])
                    if (isinstance(snapshot, dict) and "split_sentences_enabled" in snapshot)
                    else bool(config.get("split_sentences_enabled", True))
                )
                active_rc_specs = (
                    []
                    if is_selection_reader
                    else build_active_reaction_specs(
                        config.data,
                        engine_id=eff_eng_id,
                        ui_lang=ui_lang_cur,
                        base_dir=BASE_DIR,
                    )
                )
                rc_segments = (
                    split_text_for_reaction_playback(
                        text,
                        active_rc_specs,
                        is_omnivoice_engine=(
                            eff_eng_id == "omnivoice"
                            and bool(config.get("reaction_omnivoice_enabled", True))
                        ),
                        ui_lang=ui_lang_cur,
                    )
                    if active_rc_specs
                    else []
                )
                if any(kind == "audio" for kind, _, _ in rc_segments):
                    display_full = format_tags_for_display(
                        expand_omnivoice_tags(
                            strip_plus_stress_marks(text),
                            specs=active_rc_specs,
                            ui_lang=ui_lang_cur,
                        ),
                        specs=active_rc_specs,
                        ui_lang=ui_lang_cur,
                    )
                    if mirror_twitch and display_full:
                        self.phrase_spoken.emit(display_full)
                    for seg_kind, seg_val, seg_disp in rc_segments:
                        if self._cancel_batch or not self._running:
                            break
                        if seg_kind == "audio":
                            samples, sr = self._load_reaction_audio_samples(Path(seg_val))
                            if samples is not None and len(samples) > 0 and sr > 0:
                                dur = len(samples) / float(sr)
                                self.status_changed.emit(tr("tts.status.playing_rec", "Відтворення запису..."))
                                self.speech_started.emit(seg_disp or Path(seg_val).stem, dur)
                                self._play_with_synced_obs(
                                    samples,
                                    int(sr),
                                    subtitle_text=seg_disp,
                                    duration=dur,
                                    monitor_only=monitor_only,
                                    send_primary=send_primary,
                                    vban_stream_override=vban_stream_override,
                                    extra_gain_pct=extra_gain_pct,
                                )
                                self.speech_finished.emit(seg_disp or Path(seg_val).stem)
                        elif seg_kind == "text" and seg_val.strip():
                            seg_text = seg_val.strip()
                            if bool(config.get("ai_spellcheck_enabled", False)) and not skip_spellcheck:
                                from core.ai_corrector import correct_text_with_ai

                                self.status_changed.emit(tr("tts.status.ai_check", "🪄 AI перевірка орфографії..."))
                                seg_text = correct_text_with_ai(seg_text)
                            first_min_len, rest_min_len = self._resolve_sentence_split_bounds(eff_eng_id, snapshot)
                            sub_chunks = (
                                split_into_sentences_punct(seg_text, min_len=rest_min_len, first_min_len=first_min_len)
                                if split_enabled
                                else [seg_text]
                            )
                            if eff_eng_id == "omnivoice" and bool(config.get("reaction_omnivoice_enabled", True)):
                                from core.omnivoice_tags import propagate_whisper_across_chunks

                                sub_chunks = propagate_whisper_across_chunks(sub_chunks)

                            def _play_rc_chunk(
                                sc_txt: str,
                                sc_samples: Any,
                                sc_sr: int,
                                sc_synth_ms: int,
                                _mon: bool = monitor_only,
                                _prim: bool = send_primary,
                                _vban: Optional[str] = vban_stream_override,
                                _gain: int = extra_gain_pct,
                            ) -> None:
                                duration = len(sc_samples) / float(sc_sr)
                                self.status_changed.emit(tr("tts.status.speaking_ms", "Озвучення ({ms} мс)...", ms=sc_synth_ms))
                                clean_sc = strip_plus_stress_marks(sc_txt)
                                self.speech_started.emit(clean_sc, duration)
                                self._play_with_synced_obs(
                                    sc_samples,
                                    sc_sr,
                                    subtitle_text=clean_sc,
                                    duration=duration,
                                    monitor_only=_mon,
                                    send_primary=_prim,
                                    vban_stream_override=_vban,
                                    extra_gain_pct=_gain,
                                )
                                self.speech_finished.emit(clean_sc)

                            if len(sub_chunks) > 1:
                                rc_pool = concurrent_futures.ThreadPoolExecutor(max_workers=1)
                                try:
                                    def _run_rc_synth(
                                        c_txt: str,
                                        e_arg: Any,
                                        v_arg: Any,
                                        snap_arg: Any,
                                    ) -> Any:
                                        from core.win_api import set_current_thread_low_priority

                                        set_current_thread_low_priority(True)
                                        try:
                                            t_s = time.perf_counter()
                                            res_samples, res_sr, _ = (
                                                self._synthesize_with_fallback(c_txt, e_arg, v_arg, snapshot=snap_arg)
                                                if snap_arg is not None
                                                else self._synthesize_with_fallback(c_txt, e_arg, v_arg)
                                            )
                                            return res_samples, res_sr, int((time.perf_counter() - t_s) * 1000)
                                        finally:
                                            set_current_thread_low_priority(False)

                                    def _submit_rc_chunk(
                                        c_txt: str,
                                        _pool=rc_pool,
                                        _snap=snapshot,
                                        _eff_eng=eff_eng_id,
                                        _eff_v=eff_voice_ovr,
                                        _eng_ovr=eng_ovr,
                                        _v_ovr=voice_ovr,
                                    ):
                                        if _snap is not None:
                                            return _pool.submit(_run_rc_synth, c_txt, _eff_eng, _eff_v, _snap)
                                        return _pool.submit(_run_rc_synth, c_txt, _eng_ovr, _v_ovr, None)

                                    rc_future = _submit_rc_chunk(sub_chunks[0])
                                    for sc_idx, sc in enumerate(sub_chunks):
                                        if self._cancel_batch or not self._running:
                                            break
                                        samples, sr, synth_ms = rc_future.result()
                                        if self._cancel_batch or not self._running:
                                            break
                                        if sc_idx + 1 < len(sub_chunks):
                                            rc_future = _submit_rc_chunk(sub_chunks[sc_idx + 1])
                                        if samples is not None and len(samples) > 0:
                                            _play_rc_chunk(sc, samples, sr, synth_ms)
                                finally:
                                    rc_pool.shutdown(wait=self._running and not self._cancel_batch, cancel_futures=True)
                            else:
                                for sc in sub_chunks:
                                    if self._cancel_batch or not self._running:
                                        break
                                    t0 = time.perf_counter()
                                    samples, sr, _ = (
                                        self._synthesize_with_fallback(sc, eff_eng_id, eff_voice_ovr, snapshot=snapshot)
                                        if snapshot is not None
                                        else self._synthesize_with_fallback(sc, eng_ovr, voice_ovr)
                                    )
                                    synth_ms = int((time.perf_counter() - t0) * 1000)
                                    if self._cancel_batch or not self._running:
                                        break
                                    if samples is not None and len(samples) > 0:
                                        _play_rc_chunk(sc, samples, sr, synth_ms)
                    if not self._cancel_batch:
                        self.status_changed.emit(tr("ui_113", "Система готова"))
                    continue

                if bool(config.get("ai_spellcheck_enabled", False)) and not skip_spellcheck:
                    from core.ai_corrector import correct_text_with_ai

                    self.status_changed.emit(tr("tts.status.ai_check", "🪄 AI перевірка орфографії..."))
                    raw_text = text
                    text = correct_text_with_ai(text)
                    self._last_corrected_pair = (raw_text, text)

                resume_audio = snapshot.get("resume_audio") if (is_selection_reader and isinstance(snapshot, dict)) else None
                resume_chunks = snapshot.get("resume_chunks") if (is_selection_reader and isinstance(snapshot, dict)) else None
                if is_selection_reader and resume_audio is not None:
                    rem_samples, rem_sr = resume_audio
                    pending_chunks = list(resume_chunks) if isinstance(resume_chunks, list) else []
                    chunks = pending_chunks
                    if rem_samples is not None and len(rem_samples) > 0 and rem_sr > 0:
                        if self._cancel_batch or not self._running:
                            if self._pause_selection_requested:
                                self._pause_selection_requested = False
                                _enqueue_resume(resume_audio, pending_chunks)
                            continue
                        rem_dur = len(rem_samples) / float(rem_sr)
                        self.status_changed.emit(tr("tts.status.speaking_ms", "Озвучення ({ms} мс)...", ms=0))
                        play_t0 = time.monotonic()
                        self._play_with_synced_obs(
                            rem_samples,
                            int(rem_sr),
                            subtitle_text="",
                            duration=rem_dur,
                            monitor_only=monitor_only,
                            send_primary=send_primary,
                            vban_stream_override=vban_stream_override,
                            extra_gain_pct=extra_gain_pct,
                        )
                        if self._pause_selection_requested:
                            elapsed = max(0.0, time.monotonic() - play_t0)
                            offset = int(max(0.0, elapsed - 0.15) * rem_sr)
                            tail = (
                                (rem_samples[offset:], rem_sr)
                                if offset < len(rem_samples) - int(0.15 * rem_sr)
                                else None
                            )
                            self._pause_selection_requested = False
                            _enqueue_resume(tail, pending_chunks)
                            continue
                        if self._cancel_batch or not self._running:
                            continue
                    if not pending_chunks:
                        if not self._cancel_batch and self._queue.empty():
                            self.status_changed.emit(tr("ui_113", "Система готова"))
                        continue

                if is_selection_reader and isinstance(resume_chunks, list):
                    chunks = list(resume_chunks)
                else:
                    if eff_eng_id == "omnivoice" and bool(config.get("reaction_omnivoice_enabled", True)) and active_rc_specs:
                        text = expand_omnivoice_tags(text, specs=active_rc_specs, ui_lang=ui_lang_cur)
                    first_min_len, rest_min_len = self._resolve_sentence_split_bounds(eff_eng_id, snapshot)
                    chunks = (
                        split_into_sentences_punct(text, min_len=rest_min_len, first_min_len=first_min_len)
                        if split_enabled
                        else [text]
                    )
                    if eff_eng_id == "omnivoice" and bool(config.get("reaction_omnivoice_enabled", True)):
                        from core.omnivoice_tags import propagate_whisper_across_chunks

                        chunks = propagate_whisper_across_chunks(chunks)
                prefer_buffered_for_pause = is_selection_reader and bool(
                    config.get("selection_reader_pause_on_own_speech", True)
                )
                if self._cancel_batch or not self._running:
                    if is_selection_reader and self._pause_selection_requested:
                        self._pause_selection_requested = False
                        _enqueue_resume(None, chunks)
                    continue
                if len(chunks) > 1:
                    prefetch_pool = concurrent_futures.ThreadPoolExecutor(max_workers=1)
                    try:
                        phrase_emitted = False
                        start_idx = 0
                        next_future = None

                        def _run_prefetched_synth(
                            c_txt: str,
                            e_arg: Any,
                            v_arg: Any,
                            snap_arg: Any,
                        ) -> Any:
                            from core.win_api import set_current_thread_low_priority

                            set_current_thread_low_priority(True)
                            try:
                                t_s = time.perf_counter()
                                res_samples, res_sr, _ = (
                                    self._synthesize_with_fallback(c_txt, e_arg, v_arg, snapshot=snap_arg)
                                    if snap_arg is not None
                                    else self._synthesize_with_fallback(c_txt, e_arg, v_arg)
                                )
                                return res_samples, res_sr, int((time.perf_counter() - t_s) * 1000)
                            finally:
                                set_current_thread_low_priority(False)

                        def _submit_chunk(
                            c_txt: str,
                            _pool=prefetch_pool,
                            _snap=snapshot,
                            _eff_eng=eff_eng_id,
                            _eff_v=eff_voice_ovr,
                            _eng_ovr=eng_ovr,
                            _v_ovr=voice_ovr,
                        ):
                            if _snap is not None:
                                return _pool.submit(_run_prefetched_synth, c_txt, _eff_eng, _eff_v, _snap)
                            return _pool.submit(_run_prefetched_synth, c_txt, _eng_ovr, _v_ovr, None)

                        first_stream_plan = (
                            None
                            if prefer_buffered_for_pause
                            else (
                                self._resolve_qwen3_stream_plan(chunks[0], eff_eng_id, eff_voice_ovr, snapshot=snapshot)
                                if snapshot is not None
                                else self._resolve_qwen3_stream_plan(chunks[0], eng_ovr, voice_ovr)
                            )
                        )
                        if first_stream_plan is not None:
                            _second_chunk = chunks[1]

                            def _start_chunk1_prefetch(_c1: str = _second_chunk) -> None:
                                nonlocal next_future
                                if next_future is None and not self._cancel_batch and self._running:
                                    next_future = _submit_chunk(_c1)

                            streamed_first = self._speak_qwen3_streaming_chunk(
                                chunks[0],
                                text,
                                plan=first_stream_plan,
                                emit_phrase_spoken=mirror_twitch,
                                monitor_only=monitor_only,
                                send_primary=send_primary,
                                vban_stream_override=vban_stream_override,
                                extra_gain_pct=extra_gain_pct,
                                broadcast_obs=broadcast_obs,
                                on_ready_for_next=_start_chunk1_prefetch,
                            )
                            if streamed_first:
                                phrase_emitted = True
                                start_idx = 1
                                if next_future is None and not self._cancel_batch and self._running:
                                    next_future = _submit_chunk(chunks[1])

                        if start_idx == 0:
                            next_future = _submit_chunk(chunks[0])

                        for idx in range(start_idx, len(chunks)):
                            current_chunk_idx = idx
                            if self._cancel_batch or not self._running:
                                if is_selection_reader and self._pause_selection_requested:
                                    self._pause_selection_requested = False
                                    _enqueue_resume(None, chunks[idx:])
                                break
                            if not next_future.done():
                                cur_eng = str(eff_eng_id or config.get("active_engine", "") or "").strip()
                                cur_title = str(ENGINE_SPECS.get(cur_eng, {}).get("title") or cur_eng or "TTS")
                                self.status_changed.emit(tr("tts.status.synth", "Синтез ({title})...", title=cur_title))
                            samples, sr, synth_ms = next_future.result()
                            if self._cancel_batch or not self._running:
                                if is_selection_reader and self._pause_selection_requested:
                                    self._pause_selection_requested = False
                                    _enqueue_resume(None, chunks[idx:])
                                break
                            if idx + 1 < len(chunks) and not (is_selection_reader and self._pause_selection_requested):
                                next_future = _submit_chunk(chunks[idx + 1])
                            if samples is not None and len(samples) > 0:
                                duration = len(samples) / float(sr)
                                self.status_changed.emit(tr("tts.status.speaking_ms", "Озвучення ({ms} мс)...", ms=synth_ms))
                                if not phrase_emitted:
                                    phrase_emitted = True
                                    if mirror_twitch:
                                        self.phrase_spoken.emit(strip_plus_stress_marks(text))
                                clean_chunk = strip_plus_stress_marks(chunks[idx])
                                self.speech_started.emit(clean_chunk, duration)
                                play_t0 = time.monotonic()
                                self._play_with_synced_obs(
                                    samples,
                                    sr,
                                    subtitle_text=clean_chunk if broadcast_obs else "",
                                    duration=duration,
                                    monitor_only=monitor_only,
                                    send_primary=send_primary,
                                    vban_stream_override=vban_stream_override,
                                    extra_gain_pct=extra_gain_pct,
                                )
                                if is_selection_reader and self._pause_selection_requested:
                                    elapsed = max(0.0, time.monotonic() - play_t0)
                                    offset = int(max(0.0, elapsed - 0.15) * sr)
                                    tail = (
                                        (samples[offset:], sr)
                                        if offset < len(samples) - int(0.15 * sr)
                                        else None
                                    )
                                    self._pause_selection_requested = False
                                    _enqueue_resume(tail, chunks[idx + 1 :])
                                    break
                                self.speech_finished.emit(clean_chunk)
                                if not self._cancel_batch:
                                    self.status_changed.emit(tr("tts.status.done_ms", "Готово ({ms} мс)", ms=synth_ms))
                            else:
                                raise RuntimeError(tr("tts.err.empty_audio", "TTS-модель не повернула звук для цього тексту."))
                        if not self._cancel_batch and self._queue.empty():
                            self.status_changed.emit(tr("ui_113", "Система готова"))
                    finally:
                        prefetch_pool.shutdown(wait=self._running and not self._cancel_batch, cancel_futures=True)
                else:
                    for idx, chunk in enumerate(chunks):
                        current_chunk_idx = idx
                        if self._cancel_batch or not self._running:
                            if is_selection_reader and self._pause_selection_requested:
                                self._pause_selection_requested = False
                                _enqueue_resume(None, chunks[idx:])
                            break
                        stream_plan = (
                            None
                            if prefer_buffered_for_pause
                            else (
                                self._resolve_qwen3_stream_plan(chunk, eff_eng_id, eff_voice_ovr, snapshot=snapshot)
                                if snapshot is not None
                                else self._resolve_qwen3_stream_plan(chunk, eng_ovr, voice_ovr)
                            )
                        )
                        if stream_plan is not None:
                            if self._speak_qwen3_streaming_chunk(
                                chunk,
                                text,
                                plan=stream_plan,
                                emit_phrase_spoken=mirror_twitch,
                                monitor_only=monitor_only,
                                send_primary=send_primary,
                                vban_stream_override=vban_stream_override,
                                extra_gain_pct=extra_gain_pct,
                                broadcast_obs=broadcast_obs,
                            ):
                                if not self._cancel_batch and self._queue.empty():
                                    self.status_changed.emit(tr("ui_113", "Система готова"))
                                continue
                            if self._cancel_batch or not self._running:
                                if is_selection_reader and self._pause_selection_requested:
                                    self._pause_selection_requested = False
                                    _enqueue_resume(None, chunks[idx:])
                                break

                        t0 = time.perf_counter()
                        samples, sr, _ = (
                            self._synthesize_with_fallback(chunk, eff_eng_id, eff_voice_ovr, snapshot=snapshot)
                            if snapshot is not None
                            else self._synthesize_with_fallback(chunk, eng_ovr, voice_ovr)
                        )
                        synth_ms = int((time.perf_counter() - t0) * 1000)

                        if self._cancel_batch or not self._running:
                            if is_selection_reader and self._pause_selection_requested:
                                self._pause_selection_requested = False
                                _enqueue_resume(None, chunks[idx:])
                            break
                        if samples is not None and len(samples) > 0:
                            duration = len(samples) / float(sr)
                            self.status_changed.emit(tr("tts.status.speaking_ms", "Озвучення ({ms} мс)...", ms=synth_ms))
                            if mirror_twitch:
                                self.phrase_spoken.emit(strip_plus_stress_marks(text))
                            clean_chunk = strip_plus_stress_marks(chunk)
                            self.speech_started.emit(clean_chunk, duration)
                            play_t0 = time.monotonic()
                            self._play_with_synced_obs(
                                samples,
                                sr,
                                subtitle_text=clean_chunk if broadcast_obs else "",
                                duration=duration,
                                monitor_only=monitor_only,
                                send_primary=send_primary,
                                vban_stream_override=vban_stream_override,
                                extra_gain_pct=extra_gain_pct,
                            )
                            if is_selection_reader and self._pause_selection_requested:
                                elapsed = max(0.0, time.monotonic() - play_t0)
                                offset = int(max(0.0, elapsed - 0.15) * sr)
                                tail = (
                                    (samples[offset:], sr)
                                    if offset < len(samples) - int(0.15 * sr)
                                    else None
                                )
                                self._pause_selection_requested = False
                                _enqueue_resume(tail, chunks[idx + 1 :])
                                break
                            self.speech_finished.emit(clean_chunk)
                            if not self._cancel_batch:
                                self.status_changed.emit(tr("tts.status.done_ms", "Готово ({ms} мс)", ms=synth_ms))
                        else:
                            raise RuntimeError(tr("tts.err.empty_audio", "TTS-модель не повернула звук для цього тексту."))
                    if not self._cancel_batch and self._queue.empty():
                        self.status_changed.emit(tr("ui_113", "Система готова"))
            except Exception as exc:
                from core.llama_tts import Qwen3SynthesisCancelledError
                from core.omnivoice_tts import OmniVoiceSynthesisCancelledError
                from core.telegram_silero import SynthesisCancelledError

                if self._cancel_batch or isinstance(exc, (SynthesisCancelledError, Qwen3SynthesisCancelledError, OmniVoiceSynthesisCancelledError)):
                    if is_selection_reader and self._pause_selection_requested:
                        self._pause_selection_requested = False
                        _enqueue_resume(None, chunks[current_chunk_idx:])
                        continue
                    # `stop_current()` already reports the stop. A new request
                    # may have arrived while the canceled engine was unwinding;
                    # don't let this stale status overwrite its queued status.
                    if self._queue.empty():
                        self.status_changed.emit(tr("tts.status.stopped", "Зупинено"))
                    continue
                raw_err = format_exception_message(exc)
                translated_err = translate_error_message(raw_err) or raw_err
                print(f"\n[TTSManager] Помилка синтезу: {raw_err}", file=sys.stderr)
                if translated_err != raw_err:
                    print(f"[TTSManager] Переклад ({get_ui_language()}): {translated_err}", file=sys.stderr)
                import traceback

                traceback.print_exc(file=sys.stderr)
                sys.stderr.flush()
                if self._current_is_viewer_chat:
                    self.status_changed.emit(f"⚠️ {translated_err[:55]}")
                else:
                    self.status_changed.emit(tr("tts.status.synth_error", "Помилка синтезу"))
                    self.error_occurred.emit(translated_err)
            finally:
                self._is_synthesizing = False
                self._current_is_viewer_chat = False
                self._current_is_selection_reader = False
                self._pause_selection_requested = False
                self._current_chat_user = ""
                self._current_chat_msg_id = ""
                self._queue.task_done()



    def begin_install_status_cache(self) -> None:
        """Тимчасово кешує `is_engine_installed` у межах одного проходу побудови UI."""
        with self._install_status_batch_lock:
            self._install_status_batch_depth += 1
            if self._install_status_batch_cache is None:
                self._install_status_batch_cache = {}

    def end_install_status_cache(self) -> None:
        """Завершує та очищає пакетний кеш `is_engine_installed`."""
        with self._install_status_batch_lock:
            if self._install_status_batch_depth > 0:
                self._install_status_batch_depth -= 1
            if self._install_status_batch_depth == 0:
                self._install_status_batch_cache = None

    def is_engine_installed(self, engine_id: str) -> bool:
        """Перевіряє, чи встановлений локальний движок для поточної обраної мови."""
        cur_lang = self._current_lang() if engine_id == "qwen3_tts" else ""
        cache_key = (engine_id, cur_lang)
        with self._install_status_batch_lock:
            cache = self._install_status_batch_cache
            if cache is not None and cache_key in cache:
                return cache[cache_key]
        eng = self._engines.get(engine_id)
        res = eng.is_installed() if eng is not None else False
        with self._install_status_batch_lock:
            cache = self._install_status_batch_cache
            if cache is not None:
                cache[cache_key] = bool(res)
        return res

    def unload_idle_engines(self, max_idle_sec: Optional[float] = None) -> int:
        """Вивантажує неактивні in-process моделі, які більше не вибрані в конфігу та простоюють."""
        threshold = float(self.INPROCESS_IDLE_UNLOAD_SEC if max_idle_sec is None else max_idle_sec)
        if threshold <= 0:
            return 0
        keep_ids = {
            str(config.get("active_engine", "") or "").strip(),
            str(config.get("fallback_engine", "") or "").strip(),
        }
        if bool(config.get("twitch_read_viewers", False)):
            keep_ids.add(str(config.get("twitch_chat_tts_engine", "") or "").strip())
        if self._is_selection_reader_warmup_active():
            keep_ids.add(str(config.get("selection_reader_tts_engine", "") or "").strip())
        unloaded = 0
        remote = getattr(self, "_remote_loaded_engines", None)
        worker = getattr(self, "_local_worker", None)
        for eid in ("piper", "silero", "holos", "teratts"):
            if eid in keep_ids:
                continue
            eng = self._engines.get(eid)
            if eng is None:
                continue
            is_rem_loaded = bool(remote is not None and eid in remote)
            if (is_rem_loaded or eng.is_loaded()) and eng.idle_seconds() >= threshold:
                if is_rem_loaded and worker is not None:
                    worker.unload(eid)
                    if remote is not None:
                        remote.discard(eid)
                if eng.is_loaded():
                    eng.unload()
                else:
                    eng._last_used_monotonic = 0.0
                unloaded += 1
        if unloaded and worker is not None and worker.is_running() and not remote:
            worker.shutdown()
        return unloaded

    def _synthesize_dispatch(
        self,
        engine_id: str,
        voice_id: str,
        text: str,
        speed: float,
        item_override: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        self.unload_idle_engines()
        if engine_id in ("piper", "silero", "holos", "teratts") and engine_id in self._engines:
            method = getattr(self, f"_synth_{engine_id}", None)
            if method is not None and getattr(type(self), f"_synth_{engine_id}", None) is not getattr(TTSEngineManager, f"_synth_{engine_id}", None):
                return method(voice_id, text, speed)
            if self._should_use_local_worker(engine_id):
                worker = getattr(self, "_local_worker", None)
                if worker is not None:
                    try:
                        pcm, sr = worker.synthesize(
                            engine_id,
                            voice_id,
                            text,
                            speed,
                            app_language=self._current_lang(),
                        )
                        remote = getattr(self, "_remote_loaded_engines", None)
                        if remote is not None:
                            remote.add(engine_id)
                        self._engines[engine_id].touch_used()
                        return pcm, sr
                    except LocalWorkerCrashError as w_exc:
                        print(f"[TTSManager] Локальний воркер {engine_id} перезапускається / fallback in-process: {w_exc}", flush=True)
                        remote = getattr(self, "_remote_loaded_engines", None)
                        if remote is not None:
                            remote.discard(engine_id)
            # Delegate to adapter (keeping direct _synth_* patches compatible)
            return getattr(self, f"_synth_{engine_id}")(voice_id, text, speed)
        eng = self._engines.get(engine_id)
        if eng is not None:
            return eng.synthesize(text, voice_id, speed)
        if engine_id.startswith("online:"):
            if item_override is not None:
                return self._synth_online_item(engine_id, voice_id, text, speed, item_override=item_override)
            return self._synth_online_item(engine_id, voice_id, text, speed)
        raise RuntimeError(tr("tts.err.select_active_voice", "Оберіть активний голос у розділі «Голос та Озвучка»."))

    def _synth_piper(self, voice_id: str, text: str, speed: float) -> Tuple[np.ndarray, int]:
        return self._engines["piper"].synthesize(text, voice_id, speed)

    def _synth_silero(self, voice_id: str, text: str, speed: float) -> Tuple[np.ndarray, int]:
        return self._engines["silero"].synthesize(text, voice_id, speed)

    @staticmethod
    def _find_uk_stress_trie_path() -> Optional[Path]:
        return HolosEngine.find_uk_stress_trie_path()

    @staticmethod
    def _build_fast_uk_stress():
        return HolosEngine.build_fast_uk_stress()

    def _start_holos_stanza_async(self) -> None:
        self._engines["holos"].start_stanza_async()  # type: ignore[attr-defined]

    @staticmethod
    def _apply_holos_stress_preserving_manual(text: str, stress_fn: Callable[[str], str]) -> str:
        return HolosEngine.apply_holos_stress_preserving_manual(text, stress_fn)

    def _synth_holos(self, voice_id: str, text: str, speed: float) -> Tuple[np.ndarray, int]:
        return self._engines["holos"].synthesize(text, voice_id, speed)

    def _import_ruaccent_fast(self):
        return TeraTTSEngine.import_ruaccent_fast()

    @staticmethod
    def _make_sqlite_kv_dict(db_path: str, overlay: Optional[Dict[str, str]] = None):
        return TeraTTSEngine.make_sqlite_kv_dict(db_path, overlay)

    @staticmethod
    def _build_sqlite_kv(db_path: Path, pairs_iter) -> None:
        TeraTTSEngine.build_sqlite_kv(db_path, pairs_iter)

    def _ensure_teratts_sqlite_caches(self, local_dir: Path) -> Tuple[Path, Path]:
        return self._engines["teratts"].ensure_sqlite_caches(local_dir)  # type: ignore[attr-defined]

    def _load_teratts_fast(self, local_dir: Path) -> Tuple[Any, Any]:
        return self._engines["teratts"].load_fast(local_dir)  # type: ignore[attr-defined]

    def _synth_teratts(self, voice_id: str, text: str, speed: float) -> Tuple[np.ndarray, int]:
        return self._engines["teratts"].synthesize(text, voice_id, speed)


tts_manager = TTSEngineManager()
