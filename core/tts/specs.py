"""core/tts/specs.py — Опис рушіїв, онлайн-провайдерів, квот, семплів та форматування помилок."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import concurrent.futures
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
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import types
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from core.lazy_import import lazy_module

np = lazy_module("numpy")
requests = lazy_module("requests")
sf = lazy_module("soundfile")

from core.config import BASE_DIR, BUNDLE_DIR, DATA_DIR, ENGINES_DIR, SAMPLES_DIR, TTS_CACHE_DIR, config
from core.i18n import get_ui_language, tr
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
    format_stress_marks,
    normalize_tts_text,
    strip_plus_stress_marks,
)
from core.tts._compat import tm_ns


FFMPEG_ENGINE_ID = "__ffmpeg__"


FFMPEG_DIR = ENGINES_DIR / "ffmpeg"


FFMPEG_EXE = FFMPEG_DIR / "ffmpeg.exe"


FFMPEG_DOWNLOAD_URLS = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
)


def _find_ffmpeg_exe() -> Optional[str]:
    for local_cand in ((tm_ns() or sys.modules[__name__]).FFMPEG_EXE, (tm_ns() or sys.modules[__name__]).BASE_DIR / "ffmpeg.exe", BUNDLE_DIR / "ffmpeg.exe"):
        if local_cand.exists():
            return str(local_cand)
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for cand in (r"C:\ffmpeg\ffmpeg.exe", r"C:\ffmpeg\bin\ffmpeg.exe"):
        if Path(cand).exists():
            return cand
    try:
        imageio_ffmpeg = importlib.import_module("imageio_ffmpeg")
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def is_ffmpeg_installed() -> bool:
    """Повертає True, якщо у програмі або системі доступний ffmpeg."""
    return (tm_ns() or sys.modules[__name__])._find_ffmpeg_exe() is not None


ENGINE_SPECS: Dict[str, Dict[str, Any]] = {
    "piper": {
        "id": "piper",
        "title": "Piper TTS",
        "size_label": "~125 МБ",
        "voices": [
            # Українська (uk)
            {"id": "piper_ua_tetiana", "name": "Tetiana (High)", "gender": "female", "lang": "uk", "onnx": "uk_UA-tetiana-high.onnx", "speaker": None},
            {"id": "piper_ua_lada", "name": "Lada (Medium)", "gender": "female", "lang": "uk", "onnx": "uk_UA-ukrainian_tts-medium.onnx", "speaker": 0},
            {"id": "piper_ua_mykyta", "name": "Mykyta (Medium)", "gender": "male", "lang": "uk", "onnx": "uk_UA-ukrainian_tts-medium.onnx", "speaker": 1},
            {"id": "piper_ua_tetiana_m", "name": "Tetiana (Medium)", "gender": "female", "lang": "uk", "onnx": "uk_UA-ukrainian_tts-medium.onnx", "speaker": 2},
            # English (en)
            {"id": "piper_en_amy", "name": "Amy (Medium)", "gender": "female", "lang": "en", "onnx": "en_US-amy-medium.onnx", "speaker": None},
            {"id": "piper_en_ryan", "name": "Ryan (Medium)", "gender": "male", "lang": "en", "onnx": "en_US-ryan-medium.onnx", "speaker": None},
            # Polski (pl)
            {"id": "piper_pl_gosia", "name": "Gosia (Medium)", "gender": "female", "lang": "pl", "onnx": "pl_PL-gosia-medium.onnx", "speaker": None},
            {"id": "piper_pl_darkman", "name": "Darkman (Medium)", "gender": "male", "lang": "pl", "onnx": "pl_PL-darkman-medium.onnx", "speaker": None},
            # Deutsch (de)
            {"id": "piper_de_eva", "name": "Eva (Low)", "gender": "female", "lang": "de", "onnx": "de_DE-eva_k-x_low.onnx", "speaker": None},
            {"id": "piper_de_thorsten", "name": "Thorsten (Medium)", "gender": "male", "lang": "de", "onnx": "de_DE-thorsten-medium.onnx", "speaker": None},
            # Français (fr)
            {"id": "piper_fr_siwis", "name": "Siwis (Medium)", "gender": "female", "lang": "fr", "onnx": "fr_FR-siwis-medium.onnx", "speaker": None},
            {"id": "piper_fr_upmc", "name": "Pierre (Medium)", "gender": "male", "lang": "fr", "onnx": "fr_FR-upmc-medium.onnx", "speaker": 1},
            # Español (es)
            {"id": "piper_es_sharvard_f", "name": "Sharvard (Medium)", "gender": "female", "lang": "es", "onnx": "es_ES-sharvard-medium.onnx", "speaker": 1},
            {"id": "piper_es_davefx", "name": "Davefx (Medium)", "gender": "male", "lang": "es", "onnx": "es_ES-davefx-medium.onnx", "speaker": None},
            # Русский (ru)
            {"id": "piper_ru_irina", "name": "Irina (Medium)", "gender": "female", "lang": "ru", "onnx": "ru_RU-irina-medium.onnx", "speaker": None},
            {"id": "piper_ru_dmitri", "name": "Dmitri (Medium)", "gender": "male", "lang": "ru", "onnx": "ru_RU-dmitri-medium.onnx", "speaker": None},
        ],
        "files": [
            # uk
            ("uk_UA-tetiana-high.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/uk/uk_UA/tetiana/high/uk_UA-tetiana-high.onnx", "uk"),
            ("uk_UA-tetiana-high.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/uk/uk_UA/tetiana/high/uk_UA-tetiana-high.onnx.json", "uk"),
            ("uk_UA-ukrainian_tts-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium.onnx", "uk"),
            ("uk_UA-ukrainian_tts-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium.onnx.json", "uk"),
            # en
            ("en_US-amy-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/en_US-amy-medium.onnx", "en"),
            ("en_US-amy-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/en_US-amy-medium.onnx.json", "en"),
            ("en_US-ryan-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/medium/en_US-ryan-medium.onnx", "en"),
            ("en_US-ryan-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/medium/en_US-ryan-medium.onnx.json", "en"),
            # pl
            ("pl_PL-gosia-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/pl/pl_PL/gosia/medium/pl_PL-gosia-medium.onnx", "pl"),
            ("pl_PL-gosia-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/pl/pl_PL/gosia/medium/pl_PL-gosia-medium.onnx.json", "pl"),
            ("pl_PL-darkman-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/pl/pl_PL/darkman/medium/pl_PL-darkman-medium.onnx", "pl"),
            ("pl_PL-darkman-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/pl/pl_PL/darkman/medium/pl_PL-darkman-medium.onnx.json", "pl"),
            # de
            ("de_DE-eva_k-x_low.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/de/de_DE/eva_k/x_low/de_DE-eva_k-x_low.onnx", "de"),
            ("de_DE-eva_k-x_low.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/de/de_DE/eva_k/x_low/de_DE-eva_k-x_low.onnx.json", "de"),
            ("de_DE-thorsten-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx", "de"),
            ("de_DE-thorsten-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx.json", "de"),
            # fr
            ("fr_FR-siwis-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx", "fr"),
            ("fr_FR-siwis-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json", "fr"),
            ("fr_FR-upmc-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/upmc/medium/fr_FR-upmc-medium.onnx", "fr"),
            ("fr_FR-upmc-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/upmc/medium/fr_FR-upmc-medium.onnx.json", "fr"),
            # es
            ("es_ES-sharvard-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx", "es"),
            ("es_ES-sharvard-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx.json", "es"),
            ("es_ES-davefx-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/davefx/medium/es_ES-davefx-medium.onnx", "es"),
            ("es_ES-davefx-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/davefx/medium/es_ES-davefx-medium.onnx.json", "es"),
            # ru
            ("ru_RU-irina-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx", "ru"),
            ("ru_RU-irina-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx.json", "ru"),
            ("ru_RU-dmitri-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx", "ru"),
            ("ru_RU-dmitri-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx.json", "ru"),
        ],
    },
    "silero": {
        "id": "silero",
        "title": "Silero TTS v5",
        "size_label": "~140 МБ",
        "voices": [
            # Українська (uk)
            {"id": "silero_ua_tetiana", "name": "Tetiana (v5)", "gender": "female", "lang": "uk", "model": "v5_cis_ext.pt", "speaker": "ukr_tetiana"},
            {"id": "silero_ua_kateryna", "name": "Kateryna (v5)", "gender": "female", "lang": "uk", "model": "v5_cis_ext.pt", "speaker": "ukr_kateryna"},
            {"id": "silero_ua_lada", "name": "Lada (v5)", "gender": "female", "lang": "uk", "model": "v5_cis_ext.pt", "speaker": "ukr_lada"},
            {"id": "silero_ua_mykyta", "name": "Mykyta (v5)", "gender": "male", "lang": "uk", "model": "v5_cis_ext.pt", "speaker": "ukr_mykyta"},
            {"id": "silero_ua_oleksa", "name": "Oleksa (v5)", "gender": "male", "lang": "uk", "model": "v5_cis_ext.pt", "speaker": "ukr_oleksa"},
            # English (en)
            {"id": "silero_en_0", "name": "Clara (v3)", "gender": "female", "lang": "en", "model": "v3_en.pt", "speaker": "en_0"},
            {"id": "silero_en_1", "name": "Roger (v3)", "gender": "male", "lang": "en", "model": "v3_en.pt", "speaker": "en_1"},
            {"id": "silero_en_2", "name": "Oliver (v3)", "gender": "male", "lang": "en", "model": "v3_en.pt", "speaker": "en_2"},
            # Deutsch (de)
            {"id": "silero_de_eva", "name": "Eva (v3)", "gender": "female", "lang": "de", "model": "v3_de.pt", "speaker": "eva_k"},
            {"id": "silero_de_bernd", "name": "Bernd (v3)", "gender": "male", "lang": "de", "model": "v3_de.pt", "speaker": "bernd_ungerer"},
            # Français (fr)
            {"id": "silero_fr_gilles", "name": "Gilles (v3)", "gender": "male", "lang": "fr", "model": "v3_fr.pt", "speaker": "fr_0"},
            # Español (es)
            {"id": "silero_es_tux", "name": "Carlos (v3)", "gender": "male", "lang": "es", "model": "v3_es.pt", "speaker": "es_0"},
            # Русский (ru)
            {"id": "silero_ru_xenia", "name": "Xenia (v5.6)", "gender": "female", "lang": "ru", "model": "v5_6_ru.pt", "speaker": "xenia"},
            {"id": "silero_ru_kseniya", "name": "Kseniya (v5.6)", "gender": "female", "lang": "ru", "model": "v5_6_ru.pt", "speaker": "kseniya"},
            {"id": "silero_ru_baya", "name": "Baya (v5.6)", "gender": "female", "lang": "ru", "model": "v5_6_ru.pt", "speaker": "baya"},
            {"id": "silero_ru_aidar", "name": "Aidar (v5.6)", "gender": "male", "lang": "ru", "model": "v5_6_ru.pt", "speaker": "aidar"},
            {"id": "silero_ru_eugene", "name": "Eugene (v5.6)", "gender": "male", "lang": "ru", "model": "v5_6_ru.pt", "speaker": "eugene"},
        ],
        "files": [
            ("v5_cis_ext.pt", "https://models.silero.ai/models/tts/ru/v5_cis_ext.pt", "uk"),
            ("v3_en.pt", "https://models.silero.ai/models/tts/en/v3_en.pt", "en"),
            ("v3_de.pt", "https://models.silero.ai/models/tts/de/v3_de.pt", "de"),
            ("v3_fr.pt", "https://models.silero.ai/models/tts/fr/v3_fr.pt", "fr"),
            ("v3_es.pt", "https://models.silero.ai/models/tts/es/v3_es.pt", "es"),
            ("v5_6_ru.pt", "https://models.silero.ai/models/tts/ru/v5_6_ru.pt", "ru"),
        ],
    },
    "holos": {
        "id": "holos",
        "title": "HolosTTS (StyleTTS2)",
        "size_label": "~540 МБ",
        "voices": [
            {"id": "holos_ua_haska", "name": "Haska Shyyan", "gender": "female", "lang": "uk", "speaker": "Гаська Шиян"},
            {"id": "holos_ua_spk0", "name": "Speaker 0", "gender": "male", "lang": "uk", "speaker": "Speaker_0"},
            {"id": "holos_ua_spk1", "name": "Speaker 1", "gender": "male", "lang": "uk", "speaker": "Speaker_1"},
            {"id": "holos_ua_spk3", "name": "Speaker 3", "gender": "female", "lang": "uk", "speaker": "Speaker_3"},
            {"id": "holos_ua_spk11", "name": "Speaker 11", "gender": "male", "lang": "uk", "speaker": "Speaker_11"},
            {"id": "holos_ua_spk12", "name": "Speaker 12", "gender": "female", "lang": "uk", "speaker": "Speaker_12"},
            {"id": "holos_ua_spk16", "name": "Speaker 16", "gender": "male", "lang": "uk", "speaker": "Speaker_16"},
            {"id": "holos_ua_spk17", "name": "Speaker 17", "gender": "female", "lang": "uk", "speaker": "Speaker_17"},
            {"id": "holos_ua_spk18", "name": "Speaker 18", "gender": "male", "lang": "uk", "speaker": "Speaker_18"},
            {"id": "holos_ua_spk21", "name": "Speaker 21", "gender": "male", "lang": "uk", "speaker": "Speaker_21"},
            {"id": "holos_ua_spk24", "name": "Speaker 24", "gender": "male", "lang": "uk", "speaker": "Speaker_24"},
            {"id": "holos_ua_spk26", "name": "Speaker 26", "gender": "female", "lang": "uk", "speaker": "Speaker_26"},
            {"id": "holos_ua_spk29", "name": "Speaker 29", "gender": "male", "lang": "uk", "speaker": "Speaker_29"},
            {"id": "holos_ua_spk30", "name": "Speaker 30", "gender": "female", "lang": "uk", "speaker": "Speaker_30"},
            {"id": "holos_ua_spk34", "name": "Speaker 34", "gender": "male", "lang": "uk", "speaker": "Speaker_34"},
            {"id": "holos_ua_spk35", "name": "Speaker 35", "gender": "male", "lang": "uk", "speaker": "Speaker_35"},
            {"id": "holos_ua_spk36", "name": "Speaker 36", "gender": "male", "lang": "uk", "speaker": "Speaker_36"},
            {"id": "holos_ua_spk37", "name": "Speaker 37", "gender": "female", "lang": "uk", "speaker": "Speaker_37"},
            {"id": "holos_ua_spk42", "name": "Speaker 42", "gender": "male", "lang": "uk", "speaker": "Speaker_42"},
            {"id": "holos_ua_spk43", "name": "Speaker 43", "gender": "female", "lang": "uk", "speaker": "Speaker_43"},
            {"id": "holos_ua_spk53", "name": "Speaker 53", "gender": "male", "lang": "uk", "speaker": "Speaker_53"},
            {"id": "holos_ua_spk56", "name": "Speaker 56", "gender": "male", "lang": "uk", "speaker": "Speaker_56"},
            {"id": "holos_ua_spk59", "name": "Speaker 59", "gender": "female", "lang": "uk", "speaker": "Speaker_59"},
            {"id": "holos_ua_spk67", "name": "Speaker 67", "gender": "female", "lang": "uk", "speaker": "Speaker_67"},
            {"id": "holos_ua_spk69", "name": "Speaker 69", "gender": "male", "lang": "uk", "speaker": "Speaker_69"},
            {"id": "holos_ua_spk78", "name": "Speaker 78", "gender": "female", "lang": "uk", "speaker": "Speaker_78"},
            {"id": "holos_ua_spk84", "name": "Speaker 84", "gender": "male", "lang": "uk", "speaker": "Speaker_84"},
        ],
        "files": [
            ("onnx/encoder.onnx", "https://huggingface.co/patriotyk/HolosTTS/resolve/main/onnx/encoder.onnx", "uk"),
            ("onnx/prosody.onnx", "https://huggingface.co/patriotyk/HolosTTS/resolve/main/onnx/prosody.onnx", "uk"),
            ("onnx/decoder.onnx", "https://huggingface.co/patriotyk/HolosTTS/resolve/main/onnx/decoder.onnx", "uk"),
            ("onnx/holos_onnx.json", "https://huggingface.co/patriotyk/HolosTTS/resolve/main/onnx/holos_onnx.json", "uk"),
            ("onnx/voices.npz", "https://huggingface.co/patriotyk/HolosTTS/resolve/main/onnx/voices.npz", "uk"),
        ],
    },
    "teratts": {
        "id": "teratts",
        "title": "TeraTTS (VITS)",
        "size_label": "~950 МБ",
        "voices": [
            {"id": "teratts_ru_natasha", "name": "Natasha (VITS)", "gender": "female", "lang": "ru", "repo": "TeraTTS/natasha-g2p-vits"},
        ],
        "hf_repo": "TeraTTS/natasha-g2p-vits",
    },
    "kokoro_82m": {
        "id": "kokoro_82m",
        "title": "Kokoro-82M",
        "size_label": "~340 МБ",
        "voices": [
            {"id": "kokoro_af_heart", "name": "Heart (US)", "gender": "female", "lang": "en", "speaker": "af_heart"},
            {"id": "kokoro_af_bella", "name": "Bella (US)", "gender": "female", "lang": "en", "speaker": "af_bella"},
            {"id": "kokoro_af_sarah", "name": "Sarah (US)", "gender": "female", "lang": "en", "speaker": "af_sarah"},
            {"id": "kokoro_af_nova", "name": "Nova (US)", "gender": "female", "lang": "en", "speaker": "af_nova"},
            {"id": "kokoro_af_sky", "name": "Sky (US)", "gender": "female", "lang": "en", "speaker": "af_sky"},
            {"id": "kokoro_af_jessica", "name": "Jessica (US)", "gender": "female", "lang": "en", "speaker": "af_jessica"},
            {"id": "kokoro_af_nicole", "name": "Nicole (US)", "gender": "female", "lang": "en", "speaker": "af_nicole"},
            {"id": "kokoro_af_aoede", "name": "Aoede (US)", "gender": "female", "lang": "en", "speaker": "af_aoede"},
            {"id": "kokoro_am_michael", "name": "Michael (US)", "gender": "male", "lang": "en", "speaker": "am_michael"},
            {"id": "kokoro_am_adam", "name": "Adam (US)", "gender": "male", "lang": "en", "speaker": "am_adam"},
            {"id": "kokoro_am_fenrir", "name": "Fenrir (US)", "gender": "male", "lang": "en", "speaker": "am_fenrir"},
            {"id": "kokoro_am_liam", "name": "Liam (US)", "gender": "male", "lang": "en", "speaker": "am_liam"},
            {"id": "kokoro_bf_emma", "name": "Emma (UK)", "gender": "female", "lang": "en", "speaker": "bf_emma"},
            {"id": "kokoro_bf_isabella", "name": "Isabella (UK)", "gender": "female", "lang": "en", "speaker": "bf_isabella"},
            {"id": "kokoro_bm_george", "name": "George (UK)", "gender": "male", "lang": "en", "speaker": "bm_george"},
            {"id": "kokoro_bm_lewis", "name": "Lewis (UK)", "gender": "male", "lang": "en", "speaker": "bm_lewis"},
        ],
    },
    "soprano_1_1": {
        "id": "soprano_1_1",
        "title": "Soprano-1.1-80M",
        "size_label": "~140 МБ",
        "voices": [
            {"id": "soprano_en_default", "name": "Soprano (EN, 32kHz)", "gender": "female", "lang": "en"},
        ],
    },
    "omnivoice": {
        "id": "omnivoice",
        "title": "OmniVoice",
        "size_label": "~1.2 ГБ",
        "voices": [
            {"id": "omnivoice_uk", "name": "OmniVoice (UK)", "gender": None, "lang": "uk"},
            {"id": "omnivoice_en", "name": "OmniVoice (EN)", "gender": None, "lang": "en"},
            {"id": "omnivoice_ru", "name": "OmniVoice (RU)", "gender": None, "lang": "ru"},
            {"id": "omnivoice_pl", "name": "OmniVoice (PL)", "gender": None, "lang": "pl"},
            {"id": "omnivoice_de", "name": "OmniVoice (DE)", "gender": None, "lang": "de"},
            {"id": "omnivoice_fr", "name": "OmniVoice (FR)", "gender": None, "lang": "fr"},
            {"id": "omnivoice_es", "name": "OmniVoice (ES)", "gender": None, "lang": "es"},
        ],
    },
    "zonos3_mini": {
        "id": "zonos3_mini",
        "title": "ZONOS3-Mini",
        "size_label": "~1.9 ГБ",
        "voices": [
            # English built-in voices
            {"id": "zonos3_en_savannah", "name": "Savannah (US)", "gender": "female", "lang": "en", "speaker": "Savannah_en-American_F_1"},
            {"id": "zonos3_en_imogen", "name": "Imogen (UK)", "gender": "female", "lang": "en", "speaker": "Imogen_en-British_F_1"},
            {"id": "zonos3_en_sakura", "name": "Sakura (Anime)", "gender": "female", "lang": "en", "speaker": "Sakura_en-anime_F_1"},
            {"id": "zonos3_en_willow", "name": "Willow (Soft)", "gender": "female", "lang": "en", "speaker": "Willow_en-asrm_F_1"},
            {"id": "zonos3_en_morgana", "name": "Morgana", "gender": "female", "lang": "en", "speaker": "Morgana_en-witch_F_1"},
            {"id": "zonos3_en_wyatt", "name": "Wyatt (US)", "gender": "male", "lang": "en", "speaker": "Wyatt_en-American_M_1"},
            {"id": "zonos3_en_rupert", "name": "Rupert (UK)", "gender": "male", "lang": "en", "speaker": "Rupert_en-British_M_1"},
            {"id": "zonos3_en_cillian", "name": "Cillian (Irish)", "gender": "male", "lang": "en", "speaker": "Cillian_en-Irish_M_1"},
            {"id": "zonos3_en_jett", "name": "Jett (Energetic)", "gender": "male", "lang": "en", "speaker": "Jett_en-energetic_M_1"},
            {"id": "zonos3_en_thaddeus", "name": "Thaddeus (Announcer)", "gender": "male", "lang": "en", "speaker": "Thaddeus_en-announcervoice_M_1"},
            # German / French / Spanish built-in voices
            {"id": "zonos3_de_liesel", "name": "Liesel (DE)", "gender": "female", "lang": "de", "speaker": "Liesel_de_F_1"},
            {"id": "zonos3_de_wolfgang", "name": "Wolfgang (DE)", "gender": "male", "lang": "de", "speaker": "Wolfgang_de_M_1"},
            {"id": "zonos3_fr_gaspard", "name": "Gaspard (FR)", "gender": "male", "lang": "fr", "speaker": "Gaspard_fr_M_1"},
            {"id": "zonos3_es_ximena", "name": "Ximena (ES)", "gender": "female", "lang": "es", "speaker": "Ximena_es_F_1"},
            {"id": "zonos3_es_rodrigo", "name": "Rodrigo (ES)", "gender": "male", "lang": "es", "speaker": "Rodrigo_es_M_1"},
            # Ukrainian / Russian / Polish (built-in or cloned via ref audio)
            {"id": "zonos3_uk_default", "name": "ZONOS3 (UK / Clone)", "gender": None, "lang": "uk", "speaker": "Savannah_en-American_F_1"},
            {"id": "zonos3_ru_default", "name": "ZONOS3 (RU / Clone)", "gender": None, "lang": "ru", "speaker": "Savannah_en-American_F_1"},
            {"id": "zonos3_pl_default", "name": "ZONOS3 (PL / Clone)", "gender": None, "lang": "pl", "speaker": "Savannah_en-American_F_1"},
        ],
    },
    "qwen3_tts": {
        "id": "qwen3_tts",
        "title": "Qwen3-TTS 1.7B",
        "size_label": "~2.1 ГБ",
        "voices": [
            {"id": "qwen3_en", "name": "Qwen3-TTS (EN / Clone)", "gender": "female", "lang": "en"},
            {"id": "qwen3_ru", "name": "Qwen3-TTS (RU / Clone)", "gender": "female", "lang": "ru"},
            {"id": "qwen3_de", "name": "Qwen3-TTS (DE / Clone)", "gender": "female", "lang": "de"},
            {"id": "qwen3_fr", "name": "Qwen3-TTS (FR / Clone)", "gender": "female", "lang": "fr"},
            {"id": "qwen3_es", "name": "Qwen3-TTS (ES / Clone)", "gender": "female", "lang": "es"},
        ],
    },
}


ONLINE_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "edge": {
        "provider": "edge",
        "title": "Microsoft Edge-TTS",
        "subtitle": "Безкоштовно",
        "voices": [
            # uk
            {"id": "uk-UA-PolinaNeural", "name": "Polina (Neural)", "gender": "female", "lang": "uk"},
            {"id": "uk-UA-PolinaNeural::custom", "name": "Polina DSP Custom (Neural)", "gender": "female", "lang": "uk"},
            {"id": "uk-UA-OstapNeural", "name": "Ostap (Neural)", "gender": "male", "lang": "uk"},
            # en
            {"id": "en-US-AriaNeural", "name": "Aria (Neural)", "gender": "female", "lang": "en"},
            {"id": "en-US-GuyNeural", "name": "Guy (Neural)", "gender": "male", "lang": "en"},
            {"id": "en-US-JennyNeural", "name": "Jenny (Neural)", "gender": "female", "lang": "en"},
            # pl
            {"id": "pl-PL-ZofiaNeural", "name": "Zofia (Neural)", "gender": "female", "lang": "pl"},
            {"id": "pl-PL-MarekNeural", "name": "Marek (Neural)", "gender": "male", "lang": "pl"},
            # de
            {"id": "de-DE-KatjaNeural", "name": "Katja (Neural)", "gender": "female", "lang": "de"},
            {"id": "de-DE-ConradNeural", "name": "Conrad (Neural)", "gender": "male", "lang": "de"},
            # fr
            {"id": "fr-FR-DeniseNeural", "name": "Denise (Neural)", "gender": "female", "lang": "fr"},
            {"id": "fr-FR-HenriNeural", "name": "Henri (Neural)", "gender": "male", "lang": "fr"},
            # es
            {"id": "es-ES-ElviraNeural", "name": "Elvira (Neural)", "gender": "female", "lang": "es"},
            {"id": "es-ES-AlvaroNeural", "name": "Alvaro (Neural)", "gender": "male", "lang": "es"},
            # ru
            {"id": "ru-RU-SvetlanaNeural", "name": "Svetlana (Neural)", "gender": "female", "lang": "ru"},
            {"id": "ru-RU-DariyaNeural", "name": "Dariya (Neural)", "gender": "female", "lang": "ru"},
            {"id": "ru-RU-DmitryNeural", "name": "Dmitry (Neural)", "gender": "male", "lang": "ru"},
        ],
    },
    "google": {
        "provider": "google",
        "title": "Google Cloud TTS API",
        "subtitle": "WaveNet / Neural2",
        "voices": [
            {"id": "uk-UA-Wavenet-A", "name": "Wavenet-A", "gender": "female", "lang": "uk"},
            {"id": "uk-UA-Standard-A", "name": "Standard-A", "gender": "female", "lang": "uk"},
            {"id": "en-US-Wavenet-F", "name": "Wavenet-F", "gender": "female", "lang": "en"},
            {"id": "en-US-Wavenet-D", "name": "Wavenet-D", "gender": "male", "lang": "en"},
            {"id": "pl-PL-Wavenet-A", "name": "Wavenet-A", "gender": "female", "lang": "pl"},
            {"id": "pl-PL-Wavenet-B", "name": "Wavenet-B", "gender": "male", "lang": "pl"},
            {"id": "de-DE-Wavenet-F", "name": "Wavenet-F", "gender": "female", "lang": "de"},
            {"id": "de-DE-Wavenet-B", "name": "Wavenet-B", "gender": "male", "lang": "de"},
            {"id": "fr-FR-Wavenet-A", "name": "Wavenet-A", "gender": "female", "lang": "fr"},
            {"id": "fr-FR-Wavenet-B", "name": "Wavenet-B", "gender": "male", "lang": "fr"},
            {"id": "es-ES-Wavenet-C", "name": "Wavenet-C", "gender": "female", "lang": "es"},
            {"id": "es-ES-Wavenet-B", "name": "Wavenet-B", "gender": "male", "lang": "es"},
            {"id": "ru-RU-Wavenet-A", "name": "Wavenet-A", "gender": "female", "lang": "ru"},
            {"id": "ru-RU-Wavenet-B", "name": "Wavenet-B", "gender": "male", "lang": "ru"},
        ],
    },
    "elevenlabs": {
        "provider": "elevenlabs",
        "title": "ElevenLabs API",
        "subtitle": "Multilingual v2",
        "voices": [
            {"id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel", "gender": "female", "lang": "multi"},
            {"id": "EXAVITQu4vr4xnSDxMaL", "name": "Bella", "gender": "female", "lang": "multi"},
            {"id": "XB0fDUnXU5powFXDhCwa", "name": "Charlotte", "gender": "female", "lang": "multi"},
            {"id": "pNInz6obpgDQGcFmaJgB", "name": "Adam", "gender": "male", "lang": "multi"},
            {"id": "ErXwobaYiN019PkySvjV", "name": "Antoni", "gender": "male", "lang": "multi"},
        ],
    },
    "openai": {
        "provider": "openai",
        "title": "OpenAI TTS API",
        "subtitle": "TTS-1",
        "voices": [
            {"id": "nova", "name": "Nova", "gender": "female", "lang": "multi"},
            {"id": "shimmer", "name": "Shimmer", "gender": "female", "lang": "multi"},
            {"id": "coral", "name": "Coral", "gender": "female", "lang": "multi"},
            {"id": "alloy", "name": "Alloy", "gender": "male", "lang": "multi"},
            {"id": "onyx", "name": "Onyx", "gender": "male", "lang": "multi"},
        ],
    },
    "fish_audio": {
        "provider": "fish_audio",
        "title": "Fish Audio API",
        "subtitle": "Speech S1 (Multilingual)",
        "voices": [
            # en (male)
            {"id": "692a2e659a8748558a1abc97ec051e0e", "name": "Liam (US)", "gender": "male", "lang": "en"},
            {"id": "1d52151a55eb4878a997bd06e816b5f6", "name": "Alex", "gender": "male", "lang": "en"},
            {"id": "55046bd7267d4a618380d1e8f93a056a", "name": "Stickzy", "gender": "male", "lang": "en"},
            {"id": "edb4d200ed2f4eb8b9b58dd042e21c6a", "name": "Mark", "gender": "male", "lang": "en"},
            {"id": "e4aa0fe9d1cb45979a68118907cd50e8", "name": "Manusia TA", "gender": "male", "lang": "en"},
            {"id": "d11a1e6f1c964622969a80fdd79ad970", "name": "Boyaa", "gender": "male", "lang": "en"},
            {"id": "36e41cbeda5e4cffaa963e46bf4590a1", "name": "Nathan", "gender": "male", "lang": "en"},
            {"id": "ea47f73b0b9c458cb121997ac6e3f619", "name": "Finance", "gender": "male", "lang": "en"},
            {"id": "5e0c5ae003b54858a8be12ad0251b5f7", "name": "Roman (Natural)", "gender": "male", "lang": "en"},
            {"id": "f75417620375404791a0777fcd6f4fe5", "name": "Nice Guy", "gender": "male", "lang": "en"},
            # en (female)
            {"id": "933563129e564b19a115bedd57b7406a", "name": "Sarah", "gender": "female", "lang": "en"},
            {"id": "6dc11f3f67a543f6ad4537a4a347e224", "name": "Mita Miside", "gender": "female", "lang": "en"},
            {"id": "f80f728df4c243bca79cd8dd0b57cac4", "name": "Natasha (Valley)", "gender": "female", "lang": "en"},
            {"id": "091cad5003ed4e90826a92e1fadde278", "name": "Gigi", "gender": "female", "lang": "en"},
            {"id": "bfd21400b3e941148dfab11f42187575", "name": "Elena (Soft)", "gender": "female", "lang": "en"},
            {"id": "5b9100a83ff2419c909f6fe3fb5fb72c", "name": "Claire (Nature)", "gender": "female", "lang": "en"},
            {"id": "21d8216af9ad4a9a96149845ecd89850", "name": "Lavanna", "gender": "female", "lang": "en"},
            {"id": "52efcbe2d1b04cb49b028aa2cec8aa15", "name": "Seren", "gender": "female", "lang": "en"},
            {"id": "821e7fa63a2c402ebf8203d680965831", "name": "Arabella", "gender": "female", "lang": "en"},
            {"id": "fb43143e46f44cc6ad7d06230215bab6", "name": "Megan Skiendel", "gender": "female", "lang": "en"},
            # de (female)
            {"id": "194b99d7c27e462ea40694cddf1f7c96", "name": "Emilia (German)", "gender": "female", "lang": "de"},
            {"id": "9e0946d5d6c549a4a4cbcbba574f7345", "name": "Bavaria", "gender": "female", "lang": "de"},
            {"id": "04427518d0a043ae825b5185515882b5", "name": "Tea", "gender": "female", "lang": "de"},
            {"id": "88b185f908c04ebea8b6ff642c8fea82", "name": "Natasha (Deutsch)", "gender": "female", "lang": "de"},
            {"id": "93fb4d86af5b4f7a87a9ba4e432564b9", "name": "Alman Story", "gender": "female", "lang": "de"},
            {"id": "1545daee9ccf46b69fa8e44c310c11ca", "name": "Hanna", "gender": "female", "lang": "de"},
            {"id": "35f04b4d1cdc4bf0af46ee5275b0a17c", "name": "Klara", "gender": "female", "lang": "de"},
            {"id": "d625795cf9054f83ab4153116ebbd560", "name": "Freundliche Junge Stimme", "gender": "female", "lang": "de"},
            {"id": "da014d3151a844159b020cdd23acb8e3", "name": "Marlene", "gender": "female", "lang": "de"},
            {"id": "b5b77e8422b948efbf13be1e567a406c", "name": "Amelie", "gender": "female", "lang": "de"},
            # de (male)
            {"id": "0cc2f849342040f3af347051d7ec20a8", "name": "Tom Kaulitz", "gender": "male", "lang": "de"},
            {"id": "49720e063a3047029c5fdfcff9aef723", "name": "BenGen", "gender": "male", "lang": "de"},
            {"id": "c1e7cc926aa5469aa966c353094d4b0b", "name": "Lukas", "gender": "male", "lang": "de"},
            {"id": "7b7c88bf825a4ab3bca27d55c26ddf16", "name": "Leon", "gender": "male", "lang": "de"},
            {"id": "e6d8526bef274289ac974e2f215e7860", "name": "Alex", "gender": "male", "lang": "de"},
            {"id": "7ef3eae2ff754f398e90dbcafdb7c5c8", "name": "Schales", "gender": "male", "lang": "de"},
            {"id": "182f859e35c644158c5764c06d53f1e4", "name": "Tobias", "gender": "male", "lang": "de"},
            {"id": "1ca9bead09f0437594bcfb2c3ca54f31", "name": "Jonas", "gender": "male", "lang": "de"},
            {"id": "fa2298a07c6c40dfa31c51ce72a61141", "name": "Roney", "gender": "male", "lang": "de"},
            {"id": "4e77c3cd24b644438c9f808d669ffdb8", "name": "Junger Experte", "gender": "male", "lang": "de"},
            # es (male)
            {"id": "95f7b8fe6a264953bad59931c6f8c571", "name": "Lee Know", "gender": "male", "lang": "es"},
            {"id": "4682ff4c3f664d8ba8f75103c690fc29", "name": "Bangchan", "gender": "male", "lang": "es"},
            {"id": "f4210324af9d4a28a9cfe15f74a9cd84", "name": "Narración Terror", "gender": "male", "lang": "es"},
            {"id": "b4b9921b320549d484ac1d67523a4bd0", "name": "Seungmin", "gender": "male", "lang": "es"},
            {"id": "075f4afe629b49ecabed6debd3be1190", "name": "Denji (Latino)", "gender": "male", "lang": "es"},
            {"id": "8bdac23fb39f4dc6ad44ba9206dcac93", "name": "Sasuke", "gender": "male", "lang": "es"},
            {"id": "e1bd1a1272bb4b4cb65acf19875825f2", "name": "Deku (Latino)", "gender": "male", "lang": "es"},
            {"id": "42b0c16b1e8e4489850e714278cf391d", "name": "Sonic", "gender": "male", "lang": "es"},
            {"id": "4baaa0cb25de4fe2b5ad3c3a1d43f842", "name": "Saul Ruiz Studio", "gender": "male", "lang": "es"},
            {"id": "1bd666ea8ada44c789e0fec21cf78f33", "name": "Pablo", "gender": "male", "lang": "es"},
            # es (female)
            {"id": "35929683c49c4ec0bf779dc07d22620b", "name": "Chica", "gender": "female", "lang": "es"},
            {"id": "bfed5c0810a347dbb62e8ccce7f59c48", "name": "Voz Femenina Español", "gender": "female", "lang": "es"},
            {"id": "5e816f5a0658460b960881a24733c418", "name": "Mujer", "gender": "female", "lang": "es"},
            {"id": "54d465f22bfa4d53be0581317b550a38", "name": "Fluttershy", "gender": "female", "lang": "es"},
            {"id": "8ab964fc63cd49a498f862333cb5b18f", "name": "Mauro", "gender": "female", "lang": "es"},
            {"id": "56ff4449f7f6438c917a6b47542e8aaf", "name": "Sakura Haruno", "gender": "female", "lang": "es"},
            {"id": "513e5fc83b424eac998e38bb25ee39d7", "name": "Mambo", "gender": "female", "lang": "es"},
            {"id": "27130c48b24a45fcaad2be6d8982c9ea", "name": "Shinobu", "gender": "female", "lang": "es"},
            {"id": "3f065d660212478a9c697fa965b4d098", "name": "Carmen", "gender": "female", "lang": "es"},
            {"id": "1a04ca70dd504f63bdf314066bab8ffb", "name": "Alba", "gender": "female", "lang": "es"},
            # fr (male)
            {"id": "f69bca092b674168a8d02d61ca20943c", "name": "Lucas", "gender": "male", "lang": "fr"},
            {"id": "b0cfbb23c7734c799788786846e130f9", "name": "Arthur", "gender": "male", "lang": "fr"},
            {"id": "9de2386821234365afe250a45f0eba4e", "name": "Félix", "gender": "male", "lang": "fr"},
            {"id": "d99596e8405d4651bcd3ebe45df58f97", "name": "Yuta", "gender": "male", "lang": "fr"},
            {"id": "afa1b435063949b6999b90e3e8e19223", "name": "Tristan BRECH", "gender": "male", "lang": "fr"},
            {"id": "7d21200ab87544b88fe5eb3e3f14ac89", "name": "Théo", "gender": "male", "lang": "fr"},
            {"id": "05fa4757257b43eba6e32dbd28811216", "name": "Rideux", "gender": "male", "lang": "fr"},
            {"id": "110537d2c9df432d867d931db7c17715", "name": "Nathan (FR)", "gender": "male", "lang": "fr"},
            {"id": "6124ec634a50496bbdf0822189fdd1e4", "name": "Narrateur Dynamique", "gender": "male", "lang": "fr"},
            {"id": "c70b8fa0f17448edb92d90fe270605a2", "name": "Astuces", "gender": "male", "lang": "fr"},
            # fr (female)
            {"id": "d52e258386bd44f7ac3d80267388dc9f", "name": "Emilie", "gender": "female", "lang": "fr"},
            {"id": "c0d848dd2f1b461eab6f2f857a5913a4", "name": "Commentatrice Sportive", "gender": "female", "lang": "fr"},
            {"id": "5bef896cc8c6417aae2244bd8ac9bb36", "name": "Gwendoria", "gender": "female", "lang": "fr"},
            {"id": "bdfbdcb27253419ba7e0746af7a154f8", "name": "Clémence", "gender": "female", "lang": "fr"},
            {"id": "10a3a20742114a4ea6dd441e7591850f", "name": "Manon", "gender": "female", "lang": "fr"},
            {"id": "d70152e86d894abdbe476f6aa732986e", "name": "Léa", "gender": "female", "lang": "fr"},
            {"id": "a7a679bc8eb04e09abc7dc8ad3158eb3", "name": "Elise", "gender": "female", "lang": "fr"},
            {"id": "3b8f4121a0d04a85bd3627ed73864f1a", "name": "Camille", "gender": "female", "lang": "fr"},
            {"id": "76f59e72d4cd43968ce8bd1eb3d5bc80", "name": "Voix Sfoke", "gender": "female", "lang": "fr"},
            {"id": "ea02d70e9cd44549a34a5ae8e67cc854", "name": "Kanao Tsuyuri", "gender": "female", "lang": "fr"},
            # pl (female)
            {"id": "ebd78f5f61154a2b9586d78e1ce03650", "name": "Zuzanna", "gender": "female", "lang": "pl"},
            {"id": "b5e296c3d9bd4e3d80c2e1f80b6467dc", "name": "Beata", "gender": "female", "lang": "pl"},
            {"id": "33a289e68cbb47be95f0f8311c5fc5b5", "name": "Zofia", "gender": "female", "lang": "pl"},
            {"id": "f543185996c34ac1ac30b56eaee35c48", "name": "Nieuczka", "gender": "female", "lang": "pl"},
            {"id": "4c19421b5100464e8daed1bf634308a3", "name": "Kasia", "gender": "female", "lang": "pl"},
            {"id": "090e14c3fbbc43cd8624555e96b3f3c5", "name": "Oliwia", "gender": "female", "lang": "pl"},
            {"id": "db5f7cfa49b84dc89ec93d616e495f2f", "name": "Jujinha", "gender": "female", "lang": "pl"},
            {"id": "d5bbe8b766984a2b816721c49a7f8d91", "name": "C.Bloom", "gender": "female", "lang": "pl"},
            {"id": "52a85e5ad035482a907967e820bfd6dd", "name": "Żywy Polski Głos", "gender": "female", "lang": "pl"},
            # pl (male)
            {"id": "8075530f39304733bf7ef4aa3a343ca0", "name": "Marek", "gender": "male", "lang": "pl"},
            {"id": "de953b8550924896b07c0ab0ab528917", "name": "Kacper", "gender": "male", "lang": "pl"},
            {"id": "b5390149ec0e4841820a2fff208d9473", "name": "Paweł", "gender": "male", "lang": "pl"},
            {"id": "2993fb1f32c449669166c344a2436d62", "name": "Piotr", "gender": "male", "lang": "pl"},
            # ru (female)
            {"id": "09f3f59b50254dc29f419fde998fd474", "name": "Энергичная Девушка", "gender": "female", "lang": "ru"},
            {"id": "41d6b093e3014fb097a0b3eb1749247c", "name": "Мон", "gender": "female", "lang": "ru"},
            {"id": "13e36c53729d475dae8c6d34967f2889", "name": "Резе", "gender": "female", "lang": "ru"},
            {"id": "6dc11f3f67a543f6ad4537a4a347e224", "name": "Mita Miside", "gender": "female", "lang": "ru"},
            {"id": "bf75c2e80b0e441485eeec20330a75fa", "name": "Полина", "gender": "female", "lang": "ru"},
            {"id": "911cdc7841634850ba72d88f5ed8c576", "name": "Кира", "gender": "female", "lang": "ru"},
            {"id": "df3144db39a34a02bdeeb2d3ad172211", "name": "Миюки", "gender": "female", "lang": "ru"},
            {"id": "d567e990d9ad433892ed15ecfd70ce54", "name": "Молодой Женский Голос", "gender": "female", "lang": "ru"},
            {"id": "ddfdad4986214b7aa31ca7e0b5a26e75", "name": "Мелодичный Рассказчик", "gender": "female", "lang": "ru"},
            {"id": "33e0db2bc2c443cd8cd7998926aa70b0", "name": "Пылкая Рассказчица", "gender": "female", "lang": "ru"},
            # ru (male)
            {"id": "b871e425b6c0442baa5cf73f6c336bbe", "name": "Артём", "gender": "male", "lang": "ru"},
            {"id": "de9a2c99fcee4dfbbaec90327eab36d8", "name": "Егор", "gender": "male", "lang": "ru"},
            {"id": "3e18ecf10d624b01a936dcc3308e8dfa", "name": "Алексей", "gender": "male", "lang": "ru"},
            {"id": "7312c38557eb4fb384e3874e8e9cea67", "name": "Профессиональный", "gender": "male", "lang": "ru"},
            {"id": "ad345871bcbd4ab0af5f3af9940287d2", "name": "Игровой Рассказчик", "gender": "male", "lang": "ru"},
            {"id": "24393c0dd8f94caf96dd557cb5bbbfdb", "name": "Мужской голос", "gender": "male", "lang": "ru"},
            {"id": "57331b3f67b145969fee73f506c5d3b7", "name": "JDH", "gender": "male", "lang": "ru"},
            {"id": "4a4b7545f049422a8f4259870bce7fa1", "name": "Молодой Ютубер", "gender": "male", "lang": "ru"},
            {"id": "f77d4e5eaf074f1d9b0601178d8263a8", "name": "JudeLow", "gender": "male", "lang": "ru"},
            {"id": "0bf3e8c5de5546c68805c1de51ebe6f1", "name": "Light Yagami", "gender": "male", "lang": "ru"},
        ],
    },
    "gemini_tts": {
        "provider": "gemini_tts",
        "title": "Gemini TTS",
        "subtitle": "Gemini Flash TTS",
        "voices": [
            {"id": "Kore", "name": "Kore (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Aoede", "name": "Aoede (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Zephyr", "name": "Zephyr (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Leda", "name": "Leda (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Erinome", "name": "Erinome (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Callirrhoe", "name": "Callirrhoe (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Autonoe", "name": "Autonoe (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Despina", "name": "Despina (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Laomedeia", "name": "Laomedeia (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Pulcherrima", "name": "Pulcherrima (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Sulafat", "name": "Sulafat (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Vindemiatrix", "name": "Vindemiatrix (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Achernar", "name": "Achernar (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Gacrux", "name": "Gacrux (Gemini)", "gender": "female", "lang": "multi"},
            {"id": "Puck", "name": "Puck (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Charon", "name": "Charon (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Fenrir", "name": "Fenrir (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Orus", "name": "Orus (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Achird", "name": "Achird (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Algenib", "name": "Algenib (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Algieba", "name": "Algieba (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Alnilam", "name": "Alnilam (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Enceladus", "name": "Enceladus (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Iapetus", "name": "Iapetus (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Rasalgethi", "name": "Rasalgethi (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Sadachbia", "name": "Sadachbia (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Sadaltager", "name": "Sadaltager (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Schedar", "name": "Schedar (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Umbriel", "name": "Umbriel (Gemini)", "gender": "male", "lang": "multi"},
            {"id": "Zubenelgenubi", "name": "Zubenelgenubi (Gemini)", "gender": "male", "lang": "multi"},
        ],
    },
    "silero_bot": {
        "provider": "silero_bot",
        "title": "Silero Bot (Telegram)",
        "subtitle": "@silero_voice_bot",
        "voices": [
            {"id": "__bot_current__", "name": "Поточний голос бота (/speaker)", "gender": None, "lang": "multi"},
        ],
    },
    "azure": {
        "provider": "azure",
        "title": "Microsoft Azure TTS API",
        "subtitle": "SSML Styles & Roles",
        "voices": [
            {"id": "en-US-JennyNeural", "name": "Jenny (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["assistant", "chat", "customerservice", "newscast", "angry", "cheerful", "sad", "excited", "friendly", "terrified", "shouting", "unfriendly", "whispering", "hopeful"], "roles": []},
            {"id": "en-US-AriaNeural", "name": "Aria (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["chat", "customerservice", "narration-professional", "newscast-casual", "newscast-formal", "cheerful", "empathetic", "angry", "sad", "excited", "friendly", "terrified", "shouting", "unfriendly", "whispering", "hopeful"], "roles": []},
            {"id": "en-US-GuyNeural", "name": "Guy (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["newscast", "angry", "cheerful", "sad", "excited", "friendly", "terrified", "shouting", "unfriendly", "whispering", "hopeful"], "roles": []},
            {"id": "en-US-DavisNeural", "name": "Davis (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["chat", "angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-JaneNeural", "name": "Jane (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-JasonNeural", "name": "Jason (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-SaraNeural", "name": "Sara (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-TonyNeural", "name": "Tony (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-NancyNeural", "name": "Nancy (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["angry", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"], "roles": []},
            {"id": "en-US-AvaNeural", "name": "Ava (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["angry", "fearful", "sad"], "roles": []},
            {"id": "en-US-AndrewMultilingualNeural", "name": "Andrew Multilingual (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["empathetic", "relieved"], "roles": []},
            {"id": "en-US-DavisMultilingualNeural", "name": "Davis Multilingual (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["empathetic", "funny", "relieved"], "roles": []},
            {"id": "en-US-DerekMultilingualNeural", "name": "Derek Multilingual (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["empathetic", "excited", "relieved", "shy"], "roles": []},
            {"id": "en-US-NancyMultilingualNeural", "name": "Nancy Multilingual (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["excited", "friendly", "funny", "relieved", "shy"], "roles": []},
            {"id": "en-US-PhoebeMultilingualNeural", "name": "Phoebe Multilingual (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["empathetic", "sad", "serious"], "roles": []},
            {"id": "en-US-SerenaMultilingualNeural", "name": "Serena Multilingual (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["empathetic", "excited", "friendly", "shy", "serious", "relieved", "sad"], "roles": []},
            {"id": "en-US-KaiNeural", "name": "Kai (en-US) ✨", "gender": "male", "lang": "en", "lang_code": "en-US", "styles": ["conversation"], "roles": []},
            {"id": "en-US-LunaNeural", "name": "Luna (en-US) ✨", "gender": "female", "lang": "en", "lang_code": "en-US", "styles": ["conversation"], "roles": []},
            {"id": "en-GB-SoniaNeural", "name": "Sonia (en-GB) ✨", "gender": "female", "lang": "en", "lang_code": "en-GB", "styles": ["cheerful", "sad"], "roles": []},
            {"id": "en-GB-RyanNeural", "name": "Ryan (en-GB) ✨", "gender": "male", "lang": "en", "lang_code": "en-GB", "styles": ["cheerful", "chat", "whispering", "sad"], "roles": []},
            {"id": "en-IN-NeerjaNeural", "name": "Neerja (en-IN) ✨", "gender": "female", "lang": "en", "lang_code": "en-IN", "styles": ["newscast", "cheerful", "empathetic"], "roles": []},
            {"id": "de-DE-ConradNeural", "name": "Conrad (de-DE) ✨", "gender": "male", "lang": "de", "lang_code": "de-DE", "styles": ["cheerful", "sad"], "roles": []},
            {"id": "es-MX-JorgeNeural", "name": "Jorge (es-MX) ✨", "gender": "male", "lang": "es", "lang_code": "es-MX", "styles": ["cheerful", "chat", "whispering", "sad", "excited"], "roles": []},
            {"id": "es-MX-DaliaNeural", "name": "Dalia (es-MX) ✨", "gender": "female", "lang": "es", "lang_code": "es-MX", "styles": ["cheerful", "sad", "whispering"], "roles": []},
            {"id": "es-ES-AlvaroNeural", "name": "Álvaro (es-ES) ✨", "gender": "male", "lang": "es", "lang_code": "es-ES", "styles": ["cheerful", "sad"], "roles": []},
            {"id": "fr-FR-DeniseNeural", "name": "Denise (fr-FR) ✨", "gender": "female", "lang": "fr", "lang_code": "fr-FR", "styles": ["cheerful", "sad", "whispering", "excited"], "roles": []},
            {"id": "fr-FR-HenriNeural", "name": "Henri (fr-FR) ✨", "gender": "male", "lang": "fr", "lang_code": "fr-FR", "styles": ["cheerful", "sad", "whispering", "excited"], "roles": []},
            {"id": "it-IT-IsabellaNeural", "name": "Isabella (it-IT) ✨", "gender": "female", "lang": "it", "lang_code": "it-IT", "styles": ["cheerful", "chat", "whispering", "sad", "excited"], "roles": []},
            {"id": "it-IT-DiegoNeural", "name": "Diego (it-IT) ✨", "gender": "male", "lang": "it", "lang_code": "it-IT", "styles": ["cheerful", "sad", "excited"], "roles": []},
            {"id": "pt-PT-RaquelNeural", "name": "Raquel (pt-PT) ✨", "gender": "female", "lang": "pt", "lang_code": "pt-PT", "styles": ["sad", "whispering"], "roles": []},
            {"id": "pt-BR-FranciscaNeural", "name": "Francisca (pt-BR) ✨", "gender": "female", "lang": "pt", "lang_code": "pt-BR", "styles": ["calm"], "roles": []},
            {"id": "ja-JP-NanamiNeural", "name": "七海 (ja-JP) ✨", "gender": "female", "lang": "ja", "lang_code": "ja-JP", "styles": ["chat", "customerservice", "cheerful"], "roles": []},
            {"id": "ko-KR-InJoonNeural", "name": "인준 (ko-KR) ✨", "gender": "male", "lang": "ko", "lang_code": "ko-KR", "styles": ["sad"], "roles": []},
            {"id": "hi-IN-SwaraNeural", "name": "स्वरा (hi-IN) ✨", "gender": "female", "lang": "hi", "lang_code": "hi-IN", "styles": ["newscast", "cheerful", "empathetic"], "roles": []},
            {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓 (zh-CN) ✨", "gender": "female", "lang": "zh", "lang_code": "zh-CN", "styles": ["assistant", "chat", "customerservice", "newscast", "affectionate", "angry", "calm", "cheerful", "disgruntled", "fearful", "gentle", "lyrical", "sad", "serious", "poetry-reading", "friendly", "chat-casual", "whispering", "sorry", "excited"], "roles": []},
            {"id": "zh-CN-YunxiNeural", "name": "云希 (zh-CN) ✨", "gender": "male", "lang": "zh", "lang_code": "zh-CN", "styles": ["narration-relaxed", "embarrassed", "fearful", "cheerful", "disgruntled", "serious", "angry", "sad", "depressed", "chat", "assistant", "newscast"], "roles": ["Narrator", "YoungAdultMale", "Boy"]},
            {"id": "zh-CN-XiaomoNeural", "name": "晓墨 (zh-CN) ✨", "gender": "female", "lang": "zh", "lang_code": "zh-CN", "styles": ["embarrassed", "calm", "fearful", "cheerful", "disgruntled", "serious", "angry", "sad", "depressed", "affectionate", "gentle", "envious"], "roles": ["YoungAdultFemale", "YoungAdultMale", "OlderAdultFemale", "OlderAdultMale", "SeniorFemale", "SeniorMale", "Girl", "Boy"]},
            {"id": "zh-CN-YunyeNeural", "name": "云野 (zh-CN) ✨", "gender": "male", "lang": "zh", "lang_code": "zh-CN", "styles": ["embarrassed", "calm", "fearful", "cheerful", "disgruntled", "serious", "angry", "sad"], "roles": ["YoungAdultFemale", "YoungAdultMale", "OlderAdultFemale", "OlderAdultMale", "SeniorFemale", "SeniorMale", "Girl", "Boy"]},
            {"id": "zh-CN-YunzeNeural", "name": "云泽 (zh-CN) ✨", "gender": "male", "lang": "zh", "lang_code": "zh-CN", "styles": ["calm", "fearful", "cheerful", "disgruntled", "serious", "angry", "sad", "depressed", "documentary-narration"], "roles": ["OlderAdultMale", "SeniorMale"]},
        ],
    },
    "deepgram": {
        "provider": "deepgram",
        "title": "Deepgram Aura-2 TTS API",
        "subtitle": "Aura-2 (Low Latency)",
        "voices": [
            # en
            {"id": "aura-2-thalia-en", "name": "Thalia (en-US, Aura-2)", "gender": "female", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-andromeda-en", "name": "Andromeda (en-US, Aura-2)", "gender": "female", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-helena-en", "name": "Helena (en-US, Aura-2)", "gender": "female", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-aurora-en", "name": "Aurora (en-US, Aura-2)", "gender": "female", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-apollo-en", "name": "Apollo (en-US, Aura-2)", "gender": "male", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-orion-en", "name": "Orion (en-US, Aura-2)", "gender": "male", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-arcas-en", "name": "Arcas (en-US, Aura-2)", "gender": "male", "lang": "en", "lang_code": "en-US"},
            {"id": "aura-2-aries-en", "name": "Aries (en-US, Aura-2)", "gender": "male", "lang": "en", "lang_code": "en-US"},
            # de
            {"id": "aura-2-aurelia-de", "name": "Aurelia (de-DE, Aura-2)", "gender": "female", "lang": "de", "lang_code": "de-DE"},
            {"id": "aura-2-viktoria-de", "name": "Viktoria (de-DE, Aura-2)", "gender": "female", "lang": "de", "lang_code": "de-DE"},
            {"id": "aura-2-julius-de", "name": "Julius (de-DE, Aura-2)", "gender": "male", "lang": "de", "lang_code": "de-DE"},
            {"id": "aura-2-fabian-de", "name": "Fabian (de-DE, Aura-2)", "gender": "male", "lang": "de", "lang_code": "de-DE"},
            # es
            {"id": "aura-2-celeste-es", "name": "Celeste (es-ES, Aura-2)", "gender": "female", "lang": "es", "lang_code": "es-ES"},
            {"id": "aura-2-estrella-es", "name": "Estrella (es-MX, Aura-2)", "gender": "female", "lang": "es", "lang_code": "es-MX"},
            {"id": "aura-2-alvaro-es", "name": "Alvaro (es-ES, Aura-2)", "gender": "male", "lang": "es", "lang_code": "es-ES"},
            {"id": "aura-2-nestor-es", "name": "Nestor (es-ES, Aura-2)", "gender": "male", "lang": "es", "lang_code": "es-ES"},
            # fr
            {"id": "aura-2-agathe-fr", "name": "Agathe (fr-FR, Aura-2)", "gender": "female", "lang": "fr", "lang_code": "fr-FR"},
            {"id": "aura-2-hector-fr", "name": "Hector (fr-FR, Aura-2)", "gender": "male", "lang": "fr", "lang_code": "fr-FR"},
            # it
            {"id": "aura-2-melia-it", "name": "Melia (it-IT, Aura-2)", "gender": "female", "lang": "it", "lang_code": "it-IT"},
            {"id": "aura-2-livia-it", "name": "Livia (it-IT, Aura-2)", "gender": "female", "lang": "it", "lang_code": "it-IT"},
            {"id": "aura-2-dionisio-it", "name": "Dionisio (it-IT, Aura-2)", "gender": "male", "lang": "it", "lang_code": "it-IT"},
            # nl
            {"id": "aura-2-beatrix-nl", "name": "Beatrix (nl-NL, Aura-2)", "gender": "female", "lang": "nl", "lang_code": "nl-NL"},
            {"id": "aura-2-rhea-nl", "name": "Rhea (nl-NL, Aura-2)", "gender": "female", "lang": "nl", "lang_code": "nl-NL"},
            {"id": "aura-2-cornelius-nl", "name": "Cornelius (nl-NL, Aura-2)", "gender": "male", "lang": "nl", "lang_code": "nl-NL"},
            # ja
            {"id": "aura-2-uzume-ja", "name": "Uzume (ja-JP, Aura-2)", "gender": "female", "lang": "ja", "lang_code": "ja-JP"},
            {"id": "aura-2-ama-ja", "name": "Ama (ja-JP, Aura-2)", "gender": "female", "lang": "ja", "lang_code": "ja-JP"},
            {"id": "aura-2-fujin-ja", "name": "Fujin (ja-JP, Aura-2)", "gender": "male", "lang": "ja", "lang_code": "ja-JP"},
        ],
    },
    "local_tts_api": {
        "provider": "local_tts_api",
        "title": "Локальний TTS-сервер (OpenAI API)",
        "subtitle": "Kokoro-FastAPI / OpenedAI / AllTalk",
        "default_base_url": "http://127.0.0.1:8880/v1",
        "default_model": "kokoro",
        "voices": [
            {"id": "af_heart", "name": "af_heart (Kokoro)", "gender": "female", "lang": "multi"},
            {"id": "alloy", "name": "alloy (OpenAI-compat)", "gender": None, "lang": "multi"},
            {"id": "nova", "name": "nova (OpenAI-compat)", "gender": "female", "lang": "multi"},
            {"id": "onyx", "name": "onyx (OpenAI-compat)", "gender": "male", "lang": "multi"},
        ],
    },
}


# Мови Azure Neural Speech, які офіційно підтримують емоційні стилі (<mstts:express-as style="...">) та/або ролі.
# Українська (uk), російська (ru, у класичних голосах) та польська (pl) вбудованих стилів не мають.
AZURE_STYLED_LANGS: Tuple[str, ...] = ("en", "de", "es", "fr", "it", "pt", "ja", "ko", "hi", "zh")

AZURE_REGIONS: Tuple[str, ...] = (
    "eastus",
    "eastus2",
    "westus",
    "westus2",
    "westus3",
    "centralus",
    "westeurope",
    "northeurope",
    "francecentral",
    "germanywestcentral",
    "uksouth",
    "swedencentral",
    "switzerlandnorth",
    "polandcentral",
    "canadacentral",
    "brazilsouth",
    "eastasia",
    "southeastasia",
    "japaneast",
    "japanwest",
    "koreacentral",
    "australiaeast",
    "centralindia",
)


def is_azure_supported_for_lang(lang_code: str) -> bool:
    """Повертає True лише для мов, у яких Azure TTS підтримує додаткові стилі озвучення."""
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    return short in AZURE_STYLED_LANGS


# Мови Deepgram Aura-2 TTS (офіційний список підтримуваних мов Aura-2).
DEEPGRAM_SUPPORTED_LANGS: Tuple[str, ...] = ("en", "es", "de", "fr", "it", "nl", "ja")


def is_deepgram_supported_for_lang(lang_code: str) -> bool:
    """Повертає True лише для мов, які підтримує Deepgram Aura-2 TTS."""
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    return short in DEEPGRAM_SUPPORTED_LANGS


# Популярні готові профілі для простого підключення локальних OpenAI-сумісних TTS-серверів.
LOCAL_TTS_API_PRESETS: Tuple[Dict[str, str], ...] = (
    {
        "id": "kokoro_fastapi",
        "title": "Kokoro-FastAPI (порт 8880)",
        "base_url": "http://127.0.0.1:8880/v1",
        "model": "kokoro",
    },
    {
        "id": "openedai_speech",
        "title": "OpenedAI Speech (порт 8000)",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "tts-1",
    },
    {
        "id": "alltalk",
        "title": "AllTalk TTS (порт 7851)",
        "base_url": "http://127.0.0.1:7851/v1",
        "model": "tts-1",
    },
)

ONLINE_SAMPLES_SUBDIR = "online"

FISH_AUDIO_SUPPORTED_LANGS: Tuple[str, ...] = (
    "en",
    "de",
    "es",
    "fr",
    "pl",
    "ru",
    "ja",
    "zh",
    "ko",
    "pt",
    "ar",
    "it",
    "tr",
    "vi",
    "nl",
)


def is_fish_audio_supported_for_lang(lang_code: str) -> bool:
    """Повертає True лише для мов, які підтримує Fish Audio у нашому каталозі (без української)."""
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    if short == "ua":
        short = "uk"
    return short in FISH_AUDIO_SUPPORTED_LANGS


def is_online_provider_supported_for_lang(provider: str, lang_code: str) -> bool:
    """Централізовано визначає, чи доступний онлайн-провайдер для обраної мови озвучення."""
    prov = str(provider or "").strip().lower()
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    if short == "ua":
        short = "uk"

    if prov == "silero_bot":
        return short == "ru"
    if prov == "azure":
        return is_azure_supported_for_lang(short)
    if prov == "deepgram":
        return is_deepgram_supported_for_lang(short)
    if prov == "fish_audio":
        return is_fish_audio_supported_for_lang(short)
    if prov in ("edge", "google", "elevenlabs", "openai", "gemini_tts", "local_tts_api"):
        return True
    return False


def get_supported_online_providers_for_lang(lang_code: str, include_local_server: bool = False) -> List[str]:
    """Повертає впорядкований список онлайн-провайдерів, доступних для обраної мови."""
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    if short == "ua":
        short = "uk"
    if short == "ru":
        order = [
            "edge",
            "fish_audio",
            "silero_bot",
            "google",
            "gemini_tts",
            "elevenlabs",
            "openai",
            "azure",
            "deepgram",
        ]
    else:
        order = [
            "edge",
            "fish_audio",
            "deepgram",
            "google",
            "azure",
            "gemini_tts",
            "elevenlabs",
            "openai",
        ]
    if include_local_server:
        order.append("local_tts_api")
    return [
        p
        for p in order
        if p in ONLINE_PROVIDERS and is_online_provider_supported_for_lang(p, short)
    ]


FISH_AUDIO_API_MODELS = ["s2.1-pro-free", "drama-3", "s2.1-pro", "s2-pro", "s1"]


GOOGLE_USAGE_FILE = DATA_DIR / "google_tts_usage.json"


_google_usage_lock = threading.Lock()


GOOGLE_FREE_SAFE_LIMITS: Dict[str, int] = {
    "Standard": 3_950_000,    # 4M - 50k запас
    "WaveNet": 3_950_000,     # 4M - 50k запас
    "Neural2": 950_000,       # 1M - 50k запас
    "Polyglot": 950_000,      # 1M - 50k запас
    "Chirp 3: HD": 950_000,   # 1M - 50k запас
    "Studio": 950_000,        # 1M - 50k запас
}


def classify_google_voice_model(voice_id: str) -> Tuple[str, bool]:
    """Повертає (сімейство_моделі, чи_має_безкоштовний_ліміт)."""
    low = str(voice_id or "").lower()
    if "chirp3-hd" in low:
        return "Chirp 3: HD", True
    if "wavenet" in low:
        return "WaveNet", True
    if "standard" in low:
        return "Standard", True
    if "neural2" in low:
        return "Neural2", True
    if "polyglot" in low:
        return "Polyglot", True
    if "studio" in low:
        return "Studio", True
    if "chirp-hd" in low or "-chirp-" in low:
        return "Chirp HD", False
    if "journey" in low:
        return "Journey", False
    if "news" in low:
        return "News", False
    if "casual" in low:
        return "Casual", False
    return "Other", False


def _current_google_month_key() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m")


def load_google_month_usage_map() -> Dict[str, int]:
    """Повертає статистику використаних символів Google Cloud за поточний місяць (скидається 1-го числа)."""
    month_key = _current_google_month_key()
    with _google_usage_lock:
        if not GOOGLE_USAGE_FILE.exists():
            return {}
        try:
            data = json.loads(GOOGLE_USAGE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get(month_key), dict):
                return {str(k): int(v) for k, v in data[month_key].items()}
        except Exception:
            pass
    return {}


def check_google_quota(family: str, incoming_chars: int) -> Tuple[bool, int, int]:
    """Перевіряє, чи не перевищено безпечний безкоштовний місячний ліміт для сімейства Google Cloud TTS."""
    limit = int(GOOGLE_FREE_SAFE_LIMITS.get(family, 0))
    if limit <= 0:
        return False, 0, 0
    used = int(load_google_month_usage_map().get(family, 0))
    if used + max(0, int(incoming_chars)) > limit:
        return False, used, limit
    return True, used, limit


def record_google_usage(family: str, char_count: int) -> None:
    """Записує витрачені символи Google Cloud TTS за поточний місяць у google_tts_usage.json."""
    if char_count <= 0:
        return
    month_key = _current_google_month_key()
    with _google_usage_lock:
        data: Dict[str, Any] = {}
        if GOOGLE_USAGE_FILE.exists():
            try:
                loaded = json.loads(GOOGLE_USAGE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        month_map = data.setdefault(month_key, {})
        if not isinstance(month_map, dict):
            month_map = {}
            data[month_key] = month_map
        month_map[family] = int(month_map.get(family, 0)) + int(char_count)
        try:
            GOOGLE_USAGE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def translate_error_message(raw_error: str, target_lang: Optional[str] = None) -> str:
    """
    Перекладає текст технічної помилки на обрану мову інтерфейсу:
    1) Google Translate (gtx)
    2) Резерв: MyMemory API (якщо Google дав 429/блокування)
    3) Локальний офлайн-словник для uk/ru на випадок відсутності інтернету
    """
    text = str(raw_error).strip()
    if not text:
        return ""

    lang = (target_lang or str(get_ui_language() or "uk")).strip().lower() or "uk"
    tl = "uk" if lang in ("uk", "ua") else lang

    if text.startswith("<urlopen error ") and text.endswith(">"):
        text = text[len("<urlopen error ") : -1].strip()

    # Якщо текст уже містить кирилицю і ми перекладаємо на uk/ru без латиниці — не чіпаємо
    if tl in ("uk", "ru") and not re.search(r"[A-Za-z]{4,}", text):
        return text
    # Якщо мова інтерфейсу англійська і в тексті немає кирилиці — він уже англійською
    if tl == "en" and not re.search(r"[А-Яа-яІіЇїЄєҐґ]", text):
        return text

    proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
    headers = {"User-Agent": "Mozilla/5.0"}

    # 1. Google Translate (gtx)
    try:
        resp = (tm_ns() or sys.modules[__name__]).requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": tl, "dt": "t", "q": text},
            headers=headers,
            proxies=proxies,
            timeout=3.5,
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                translated_parts = [seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
                translated = "".join(translated_parts).strip()
                if translated:
                    return translated
    except Exception:
        pass

    # 2. Резерв: MyMemory (працює навіть коли Google дає 429)
    try:
        resp = (tm_ns() or sys.modules[__name__]).requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": text[:450], "langpair": f"en|{tl}"},
            headers=headers,
            proxies=proxies,
            timeout=4.0,
        )
        if resp.status_code == 200:
            tr = str((resp.json().get("responseData") or {}).get("translatedText") or "").strip()
            if tr and tr.lower() != text.lower():
                return tr
    except Exception:
        pass

    # 3. Локальний офлайн-переклад найчастіших помилок
    offline_maps: Dict[str, Dict[str, str]] = {
        "uk": {
            "timed out": "Час очікування з'єднання вичерпано (сервер не відповідає або заблокований)",
            "connection refused": "У з'єднанні відмовлено сервером",
            "forcibly closed": "Віддалений сервер примусово розірвав з'єднання",
            "connectionreseterror": "З'єднання було скинуто сервером",
            "getaddrinfo failed": "Не вдалося знайти адресу сервера (перевірте інтернет або увімкніть SOCKS5)",
            "ssl": "Помилка захищеного з'єднання SSL",
            "winerror 1314": "Недостатньо прав Windows (запустіть програму від імені Адміністратора)",
            "no space left on device": "Недостатньо вільного місця на диску",
            "out of memory": "Недостатньо оперативної пам'яті (OOM)",
            "401": "Помилка авторизації (перевірте API ключ)",
            "403": "Доступ заборонено сервером (403 — можливо, потрібне проксі/SOCKS5)",
            "404": "Ресурс або модель не знайдено на сервері (404)",
            "429": "Перевищено ліміт запитів або балансу API (429)",
            "socks": "Помилка підключення через SOCKS5-проксі",
        },
        "en": {
            "timed out": "Connection timed out (server did not respond or is blocked)",
            "connection refused": "Connection refused by server",
            "forcibly closed": "Remote server forcibly closed the connection",
            "connectionreseterror": "Connection was reset by server",
            "getaddrinfo failed": "Could not resolve server address (check internet or enable SOCKS5)",
            "ssl": "SSL secure connection error",
            "winerror 1314": "Insufficient Windows permissions (run as Administrator)",
            "no space left on device": "Not enough free disk space",
            "out of memory": "Out of RAM (OOM)",
            "401": "Authorization failed (check API key)",
            "403": "Access forbidden by server (403 — proxy/SOCKS5 may be needed)",
            "404": "Resource or model not found on server (404)",
            "429": "API rate limit or quota exceeded (429)",
            "socks": "SOCKS5 proxy connection error",
        },
        "ru": {
            "timed out": "Время ожидания соединения истекло (сервер не отвечает или заблокирован)",
            "connection refused": "В соединении отказано сервером",
            "forcibly closed": "Удалённый сервер принудительно разорвал соединение",
            "connectionreseterror": "Соединение было сброшено сервером",
            "getaddrinfo failed": "Не удалось найти адрес сервера (проверьте интернет или включите SOCKS5)",
            "ssl": "Ошибка защищённого соединения SSL",
            "winerror 1314": "Недостаточно прав Windows (запустите программу от имени Администратора)",
            "no space left on device": "Недостаточно свободного места на диске",
            "out of memory": "Недостаточно оперативной памяти (OOM)",
            "401": "Ошибка авторизации (проверьте API ключ)",
            "403": "Доступ запрещён сервером (403 — возможно, нужен прокси/SOCKS5)",
            "404": "Ресурс или модель не найдены на сервере (404)",
            "429": "Превышен лимит запросов или баланса API (429)",
            "socks": "Ошибка подключения через SOCKS5-прокси",
        },
        "pl": {
            "timed out": "Upłynął limit czasu połączenia (serwer nie odpowiada lub jest zablokowany)",
            "connection refused": "Połączenie odrzucone przez serwer",
            "forcibly closed": "Zdalny serwer wymusił zamknięcie połączenia",
            "connectionreseterror": "Połączenie zostało zresetowane przez serwer",
            "getaddrinfo failed": "Nie udało się znaleźć adresu serwera (sprawdź internet lub włącz SOCKS5)",
            "ssl": "Błąd bezpiecznego połączenia SSL",
            "winerror 1314": "Brak uprawnień Windows (uruchom program jako Administrator)",
            "no space left on device": "Brak wolnego miejsca na dysku",
            "out of memory": "Brak pamięci RAM (OOM)",
            "401": "Błąd autoryzacji (sprawdź klucz API)",
            "403": "Dostęp zabroniony przez serwer (403 — może być wymagane proxy/SOCKS5)",
            "404": "Nie znaleziono zasobu lub modelu na serwerze (404)",
            "429": "Przekroczono limit zapytań lub środków API (429)",
            "socks": "Błąd połączenia przez proxy SOCKS5",
        },
        "de": {
            "timed out": "Zeitüberschreitung der Verbindung (Server antwortet nicht oder ist blockiert)",
            "connection refused": "Verbindung vom Server abgelehnt",
            "forcibly closed": "Verbindung wurde vom Remoteserver zwangsweise getrennt",
            "connectionreseterror": "Verbindung wurde vom Server zurückgesetzt",
            "getaddrinfo failed": "Serveradresse konnte nicht aufgelöst werden (Internet prüfen oder SOCKS5 aktivieren)",
            "ssl": "Fehler bei sicherer SSL-Verbindung",
            "winerror 1314": "Unzureichende Windows-Rechte (Programm als Administrator ausführen)",
            "no space left on device": "Nicht genügend freier Speicherplatz auf dem Datenträger",
            "out of memory": "Nicht genügend Arbeitsspeicher (OOM)",
            "401": "Autorisierungsfehler (API-Schlüssel prüfen)",
            "403": "Zugriff vom Server verweigert (403 — ggf. Proxy/SOCKS5 erforderlich)",
            "404": "Ressource oder Modell auf dem Server nicht gefunden (404)",
            "429": "API-Anfragelimit oder Guthaben überschritten (429)",
            "socks": "SOCKS5-Proxy-Verbindungsfehler",
        },
        "fr": {
            "timed out": "Délai de connexion dépassé (le serveur ne répond pas ou est bloqué)",
            "connection refused": "Connexion refusée par le serveur",
            "forcibly closed": "Le serveur distant a fermé la connexion de force",
            "connectionreseterror": "La connexion a été réinitialisée par le serveur",
            "getaddrinfo failed": "Impossible de résoudre l'adresse du serveur (vérifiez Internet ou activez SOCKS5)",
            "ssl": "Erreur de connexion sécurisée SSL",
            "winerror 1314": "Droits Windows insuffisants (exécutez l'application en tant qu'Administrateur)",
            "no space left on device": "Espace disque insuffisant",
            "out of memory": "Mémoire RAM insuffisante (OOM)",
            "401": "Échec d'autorisation (vérifiez la clé API)",
            "403": "Accès refusé par le serveur (403 — un proxy/SOCKS5 peut être nécessaire)",
            "404": "Ressource ou modèle introuvable sur le serveur (404)",
            "429": "Limite de requêtes ou crédit API dépassé (429)",
            "socks": "Erreur de connexion au proxy SOCKS5",
        },
        "es": {
            "timed out": "Tiempo de espera de conexión agotado (el servidor no responde o está bloqueado)",
            "connection refused": "Conexión rechazada por el servidor",
            "forcibly closed": "El servidor remoto cerró la conexión forzosamente",
            "connectionreseterror": "La conexión fue restablecida por el servidor",
            "getaddrinfo failed": "No se pudo resolver la dirección del servidor (revisa internet o activa SOCKS5)",
            "ssl": "Error de conexión segura SSL",
            "winerror 1314": "Permisos de Windows insuficientes (ejecuta el programa como Administrador)",
            "no space left on device": "No hay suficiente espacio libre en el disco",
            "out of memory": "Sin memoria RAM suficiente (OOM)",
            "401": "Error de autorización (revisa la clave API)",
            "403": "Acceso denegado por el servidor (403 — puede requerir proxy/SOCKS5)",
            "404": "Recurso o modelo no encontrado en el servidor (404)",
            "429": "Límite de solicitudes o saldo API superado (429)",
            "socks": "Error de conexión del proxy SOCKS5",
        },
    }
    omap = offline_maps.get(tl)
    if omap:
        low = text.lower()
        for k, v in omap.items():
            if k in low:
                return f"{v} ({text})"

    return text


def format_exception_message(exc: BaseException, context: str = "") -> str:
    """
    Гарантовано формує непорожнє повідомлення про помилку з винятку:
    якщо str(exc) порожній (як буває у ValueError(), AssertionError(), тощо),
    витягує причину з __cause__/__context__, args, repr(exc) та позицію у traceback.
    """
    seen: set = set()
    cur: Optional[BaseException] = exc
    msg = ""
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cand = str(cur).strip()
        if cand:
            msg = cand
            break
        if getattr(cur, "args", None):
            non_empty_args = [str(a).strip() for a in cur.args if str(a).strip()]
            if non_empty_args:
                msg = "; ".join(non_empty_args)
                break
        cur = cur.__cause__ or cur.__context__

    if not msg:
        exc_name = type(exc).__name__
        loc = ""
        tb = exc.__traceback__
        if tb is not None:
            frames = traceback.extract_tb(tb)
            if frames:
                last = frames[-1]
                fname = Path(last.filename).name if last.filename else "<module>"
                loc = f" ({fname}:{last.lineno} in {last.name})"
        msg = f"{exc_name} (empty error message){loc}"

    if context and context.strip() and context.strip() not in msg:
        return f"{context.strip()}: {msg}"
    return msg


def compute_speech_char_delays(
    text: str,
    samples: np.ndarray,
    sr: int,
    start_offset_ms: float = 85.0,
) -> List[int]:
    """
    Обчислює точні таймінги (у мс від початку відтворення) для кожного символу
    на основі реальної енергії голосу в аудіомасиві, щоб друкарська машинка
    йшла в унісон із мовленням (чекала на тишу, гальмувала на паузах і закінчувала з останнім словом).
    """
    n_chars = len(text)
    if n_chars == 0 or samples is None or len(samples) == 0 or sr <= 0:
        return []

    mono = np.asarray(samples, dtype=np.float32)
    if mono.ndim > 1:
        mono = np.mean(mono, axis=1, dtype=np.float32)

    total_ms = (len(mono) / float(sr)) * 1000.0
    win_size = max(1, min(len(mono), int(sr * 0.025)))
    n_frames = max(1, len(mono) // win_size)
    trimmed = np.abs(mono[: n_frames * win_size]).reshape(n_frames, win_size)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))

    peak = float(np.max(rms)) if len(rms) > 0 else 0.0
    base_offset_ms = max(0.0, float(start_offset_ms))

    if peak < 1e-5:
        step = total_ms / max(1, n_chars)
        return [int(base_offset_ms + i * step) for i in range(n_chars)]

    thresh = peak * 0.08
    active_idx = np.where(rms >= thresh)[0]
    if len(active_idx) > 0:
        first_f = int(active_idx[0])
        last_f = int(active_idx[-1]) + 1
    else:
        first_f, last_f = 0, n_frames

    active_rms = rms[first_f:last_f]
    if len(active_rms) == 0:
        active_rms = rms
        first_f = 0

    mean_act = float(np.mean(active_rms))
    weights_audio = np.maximum(active_rms, mean_act * 0.08)
    cdf_audio = np.cumsum(weights_audio)
    cdf_audio = np.insert(cdf_audio, 0, 0.0)
    cdf_audio /= cdf_audio[-1]

    act_start_ms = (first_f * win_size / float(sr)) * 1000.0 + base_offset_ms
    act_end_ms = (last_f * win_size / float(sr)) * 1000.0 + base_offset_ms
    act_span_ms = max(120.0, act_end_ms - act_start_ms)

    char_w = []
    for ch in text:
        if ch.isspace():
            char_w.append(0.45)
        elif ch in ",;:—–-":
            char_w.append(2.2)
        elif ch in ".!?…":
            char_w.append(3.0)
        else:
            char_w.append(1.0)
    cdf_text = np.cumsum(char_w) / float(sum(char_w))

    frame_times = np.linspace(act_start_ms, act_start_ms + act_span_ms, len(cdf_audio))
    delays = np.interp(cdf_text, cdf_audio, frame_times)
    return [int(round(d)) for d in delays]


def is_network_or_download_error(err_text: str) -> bool:
    """Перевіряє, чи пов'язана помилка із завантаженням, інтернетом або блокуванням сервера провайдером."""
    low = str(err_text).lower()
    keywords = (
        "timed out",
        "timeout",
        "час очікування",
        "з'єднання",
        "connection",
        "connecttimeout",
        "readtimeout",
        "urlerror",
        "urlopen",
        "getaddrinfo",
        "name or service not known",
        "nameresolutionerror",
        "max retries exceeded",
        "встановлення",
        "завантаження",
        "download",
        "network",
        "інтернет",
        "proxy",
        "проксі",
        "403",
        "404",
        "502",
        "503",
        "504",
        "silero.ai",
        "huggingface.co",
        "github.com",
    )
    return any(k in low for k in keywords)


def is_online_tts_error(err_text: str) -> bool:
    """Перевіряє, чи виникла помилка під час онлайн-синтезу голосу (а не завантаження файлів моделей)."""
    low = str(err_text or "").lower()
    if not low:
        return False
    install_or_download_markers = (
        "не встановлен",
        "not installed",
        "nicht installiert",
        "no está instalad",
        "n'est pas install",
        "nie jest zainstalow",
        "встановлення",
        "завантаження",
        "download",
        "pip ",
        "huggingface.co",
        "silero.ai",
        "github.com/ggml",
    )
    if any(m in low for m in install_or_download_markers):
        return False
    online_tts_markers = (
        "edge-tts",
        "edge_tts",
        "speech.platform.bing.com",
        "rany2/edge-tts",
        "close code 1006",
        "код закриття 1006",
        "turn.start",
        "before sending any audio",
        "перед надсиланням аудіо",
        "no audio was received",
        "elevenlabs",
        "openai tts",
        "google cloud tts",
        "fish audio",
        "gemini tts",
        "azure tts",
        "deepgram",
        "local tts api",
        "silero_voice_bot",
        "silero bot",
    )
    return any(m in low for m in online_tts_markers)


_SAMPLE_FEMALE_DIR_NAMES = {"female", "females", "жіночі", "жіночий", "женские", "женский"}


_SAMPLE_MALE_DIR_NAMES = {"male", "males", "чоловічі", "чоловічий", "мужские", "мужской"}


_SAMPLE_FEMALE_TOKEN_RE = re.compile(
    r"(?:^|[\s_\-\(\)\[\]])(?:ж|жін\w*|жен\w*|female|fem|woman|girl|f)(?=$|[\s_\-\(\)\[\]])",
    re.IGNORECASE,
)


_SAMPLE_MALE_TOKEN_RE = re.compile(
    r"(?:^|[\s_\-\(\)\[\]])(?:ч|чол\w*|муж\w*|м|male|man|boy|m)(?=$|[\s_\-\(\)\[\]])",
    re.IGNORECASE,
)


def _infer_sample_gender(wav_path: Path, raw_stem: str) -> str:
    """Визначає стать диктора з підпапки або маркера в назві файлу (напр. `Ім'я Ж`, `Ім'я Ч`)."""
    for parent in wav_path.parents:
        low_p = parent.name.strip().lower()
        if low_p in _SAMPLE_FEMALE_DIR_NAMES:
            return "female"
        if low_p in _SAMPLE_MALE_DIR_NAMES:
            return "male"
        if low_p in ("samples", "omnivoice", "qwen3_tts", "zonos3_mini"):
            break
    for text_cand in (wav_path.stem, raw_stem):
        if _SAMPLE_FEMALE_TOKEN_RE.search(text_cand):
            return "female"
        if _SAMPLE_MALE_TOKEN_RE.search(text_cand):
            return "male"
    return ""


def _normalize_sample_lang(lang: Optional[str]) -> str:
    code = str(lang or (tm_ns() or sys.modules[__name__]).config.get("app_language", "uk") or "uk").strip().lower()
    if code == "ua":
        code = "uk"
    return code if code in ("uk", "en", "ru", "pl", "de", "fr", "es") else "uk"


CLONE_ENGINE_IDS = ("omnivoice", "qwen3_tts", "zonos3_mini")


SHARED_CLONE_SAMPLES_SUBDIR = "clone_voices"


def _sample_storage_key(engine_id: str) -> str:
    return SHARED_CLONE_SAMPLES_SUBDIR if engine_id in CLONE_ENGINE_IDS else engine_id


def _sample_scan_keys(engine_id: str) -> Tuple[str, ...]:
    if engine_id in CLONE_ENGINE_IDS:
        # Для ZONOS3-Mini папка data/samples/zonos3_mini/ зарезервована під власні голоси моделі,
        # щоб не змішувати їх зі спільним каталогом голосів для клонування (clone_voices).
        return (SHARED_CLONE_SAMPLES_SUBDIR, "qwen3_tts")
    return (engine_id,)


def _get_sample_roots() -> List[Path]:
    """Повертає впорядкований список тек зразків (користувацька тека + вбудовані у бандлі для frozen .exe)."""
    ns = tm_ns() or sys.modules[__name__]
    roots: List[Path] = []

    def _add(p: Optional[Path]) -> None:
        if p is not None and p not in roots:
            roots.append(p)

    _add(getattr(ns, "SAMPLES_DIR", SAMPLES_DIR))
    if getattr(sys, "frozen", False):
        _add(getattr(ns, "DATA_DIR", DATA_DIR) / "samples")
        _add(getattr(ns, "BUNDLE_DIR", BUNDLE_DIR) / "data" / "samples")
    _add(getattr(ns, "BASE_DIR", BASE_DIR) / "samples")
    return roots


def _get_writable_samples_dir() -> Path:
    """Повертає придатну для запису теку користувацьких зразків (%APPDATA% для .exe або data/samples)."""
    ns = tm_ns() or sys.modules[__name__]
    if getattr(sys, "frozen", False):
        return getattr(ns, "DATA_DIR", DATA_DIR) / "samples"
    return getattr(ns, "SAMPLES_DIR", SAMPLES_DIR)


def _is_path_under_dir(path_obj: Path, base_dir: Path) -> bool:
    try:
        return path_obj.is_relative_to(base_dir)
    except AttributeError:
        return str(path_obj).lower().startswith(str(base_dir).lower() + os.sep)


def register_custom_clone_sample(engine_id: str, src_path: str, lang: Optional[str] = None) -> str:
    """Реєструє вибраний користувачем файл голосу у спільній папці для всіх рушіїв клонування."""
    clean = str(src_path or "").strip()
    if not clean:
        return ""
    src_p = Path(clean)
    if not src_p.is_file():
        return ""
    try:
        src_resolved = src_p.resolve()
    except OSError:
        src_resolved = src_p

    storage_key = _sample_storage_key(engine_id)
    scan_keys = _sample_scan_keys(engine_id)
    custom_map = dict((tm_ns() or sys.modules[__name__]).config.get("custom_clone_samples", {}) or {})
    eng_entries = [
        dict(e) for e in (custom_map.get(storage_key) or [])
        if isinstance(e, dict) and str(e.get("path", "")).strip()
    ]

    in_engine_samples = any(
        _is_path_under_dir(src_resolved, (root / key).resolve())
        for root in _get_sample_roots()
        for key in scan_keys
    )

    # Якщо файл вже лежить у спільній папці data/samples/clone_voices/ (або спадковій папці рушія),
    # не копіюємо і не позначаємо його як зовнішній.
    if in_engine_samples:
        return str(src_resolved)

    target_lang = _normalize_sample_lang(lang)
    saved_path = str(src_resolved)
    try:
        dest_dir = _get_writable_samples_dir() / storage_key / target_lang
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src_p.name
        if dest.exists():
            src_size = src_p.stat().st_size
            if dest.stat().st_size == src_size:
                saved_path = str(dest.resolve())
            else:
                stem, suffix = src_p.stem, src_p.suffix
                idx = 2
                while dest.exists():
                    dest = dest_dir / f"{stem} ({idx}){suffix}"
                    idx += 1
                shutil.copy2(src_p, dest)
                saved_path = str(dest.resolve())
        else:
            shutil.copy2(src_p, dest)
            saved_path = str(dest.resolve())
    except Exception:
        saved_path = str(src_resolved)

    saved_norm = str(Path(saved_path).resolve()).lower()
    if not any(str(Path(str(e.get("path", ""))).resolve()).lower() == saved_norm for e in eng_entries if Path(str(e.get("path", ""))).exists()):
        eng_entries.append({"path": saved_path, "lang": target_lang})
        custom_map[storage_key] = eng_entries
        (tm_ns() or sys.modules[__name__]).config.set("custom_clone_samples", custom_map)
    return saved_path


def remove_custom_clone_sample(engine_id: str, sample_path: str) -> None:
    """Видаляє доданий користувачем зразок голосу зі списку (та його копію у data/samples/)."""
    clean = str(sample_path or "").strip()
    if not clean:
        return
    try:
        target_norm = str(Path(clean).resolve()).lower()
    except OSError:
        target_norm = clean.lower()

    scan_keys = _sample_scan_keys(engine_id)
    custom_map = dict((tm_ns() or sys.modules[__name__]).config.get("custom_clone_samples", {}) or {})
    for key in scan_keys:
        eng_entries = custom_map.get(key) or []
        if not eng_entries:
            continue
        kept = []
        for entry in eng_entries:
            if not isinstance(entry, dict):
                continue
            p_str = str(entry.get("path", "")).strip()
            if not p_str:
                continue
            try:
                p_norm = str(Path(p_str).resolve()).lower()
            except OSError:
                p_norm = p_str.lower()
            if p_norm != target_norm:
                kept.append(entry)
        custom_map[key] = kept
    (tm_ns() or sys.modules[__name__]).config.set("custom_clone_samples", custom_map)

    try:
        p_obj = Path(clean).resolve()
        writable_root = _get_writable_samples_dir()
        is_managed = any(
            _is_path_under_dir(p_obj, (writable_root / key).resolve())
            for key in scan_keys
        )
        if is_managed and p_obj.is_file():
            p_obj.unlink(missing_ok=True)
    except Exception:
        pass

    ref_engines = CLONE_ENGINE_IDS if engine_id in CLONE_ENGINE_IDS else (engine_id,)
    for ref_eng in ref_engines:
        ref_key = f"{ref_eng}_ref_path"
        cur_ref = str((tm_ns() or sys.modules[__name__]).config.get(ref_key, "") or "").strip()
        if cur_ref:
            try:
                cur_norm = str(Path(cur_ref).resolve()).lower()
            except OSError:
                cur_norm = cur_ref.lower()
            if cur_norm == target_norm:
                ns_cfg = (tm_ns() or sys.modules[__name__]).config
                if ref_eng == "omnivoice":
                    ns_cfg.update({
                        "omnivoice_ref_path": "",
                        "omnivoice_ref_text": "",
                        "omnivoice_ref_text_path": "",
                    })
                else:
                    ns_cfg.set(ref_key, "")


def get_samples_for_engine(
    engine_id: str,
    lang: Optional[str] = None,
    gender: Optional[str] = None,
    own_only: bool = False,
) -> List[Dict[str, str]]:
    """
    Повертає список доступних прикладів для конкретного локального движка,
    відфільтрований за обраною мовою (app_language) та статтю (voice_gender_filter).
    Шукає файли у:
    - data/samples/<engine_id>/*.{wav,ogg,flac,mp3}
    - data/samples/<engine_id>_*.{wav,ogg,flac,mp3}
    - samples/<engine_id>_*.{wav,ogg,flac,mp3}
    Якщо own_only=True — шукає лише власні голоси моделі (без clone_voices і користувацьких зразків).
    """
    use_clone_catalog = (engine_id in CLONE_ENGINE_IDS) and not own_only
    target_lang = str(lang if lang is not None else ((tm_ns() or sys.modules[__name__]).config.get("app_language", "uk") or "uk")).strip().lower()
    if target_lang == "ua":
        target_lang = "uk"
    gender_filter = str(
        gender if gender is not None else ((tm_ns() or sys.modules[__name__]).config.get("voice_gender_filter", "both") or "both")
    ).strip().lower()
    known_prefixes = {
        "ua": "uk",
        "uk": "uk",
        "ru": "ru",
        "en": "en",
        "pl": "pl",
        "de": "de",
        "fr": "fr",
        "es": "es",
    }

    voice_meta_map: Dict[str, Dict[str, Any]] = {}
    for v in ENGINE_SPECS.get(engine_id, {}).get("voices", []):
        vid = str(v.get("id", "")).strip()
        if not vid:
            continue
        v_stem = vid[len(engine_id) + 1 :] if vid.startswith(f"{engine_id}_") else vid
        voice_meta_map[v_stem.lower()] = v

    result: List[Dict[str, str]] = []
    seen_paths = set()
    seen_clone_keys = set()

    candidates: List[Tuple[Path, str]] = []
    exts = ("*.wav", "*.ogg", "*.flac", "*.mp3")
    scan_keys: Tuple[str, ...] = (engine_id,) if own_only else _sample_scan_keys(engine_id)
    sample_roots = _get_sample_roots()
    for key in scan_keys:
        for base_root in sample_roots:
            sub_dir = base_root / key
            if sub_dir.exists():
                # 1. Явні підпапки за мовами (наприклад: data/samples/clone_voices/uk/*.wav)
                for child_dir in sorted((p for p in sub_dir.iterdir() if p.is_dir()), key=lambda p: p.name.lower()):
                    dir_lang = known_prefixes.get(child_dir.name.strip().lower(), "")
                    for ext in exts:
                        for p in sorted(child_dir.rglob(ext)):
                            candidates.append((p, dir_lang))
                # 2. Файли безпосередньо в data/samples/<key>/
                for ext in exts:
                    for p in sorted(sub_dir.glob(ext)):
                        candidates.append((p, ""))
            if base_root.exists():
                for ext in exts:
                    for p in sorted(base_root.glob(f"{key}_{ext[1:]}")):
                        candidates.append((p, ""))

    custom_paths_norm = set()
    custom_map = (tm_ns() or sys.modules[__name__]).config.get("custom_clone_samples", {}) or {}
    if isinstance(custom_map, dict) and not own_only:
        custom_keys = (SHARED_CLONE_SAMPLES_SUBDIR, *CLONE_ENGINE_IDS) if engine_id in CLONE_ENGINE_IDS else scan_keys
        for key in custom_keys:
            for entry in (custom_map.get(key) or []):
                if not isinstance(entry, dict):
                    continue
                p_str = str(entry.get("path", "")).strip()
                if not p_str:
                    continue
                p_obj = Path(p_str)
                if p_obj.is_file():
                    try:
                        p_norm = str(p_obj.resolve()).lower()
                    except OSError:
                        p_norm = str(p_obj).lower()
                    custom_paths_norm.add(p_norm)
                    c_lang = known_prefixes.get(str(entry.get("lang", "")).strip().lower(), "")
                    candidates.append((p_obj, c_lang))

    for wav_path, folder_lang in candidates:
        norm = str(wav_path.resolve()).lower()
        if norm in seen_paths or not wav_path.exists():
            continue
        seen_paths.add(norm)
        raw_stem = wav_path.stem
        if raw_stem.lower().startswith(f"{engine_id}_"):
            raw_stem = raw_stem[len(engine_id) + 1 :]
        sample_lang = folder_lang
        if not sample_lang and "_" in raw_stem:
            prefix = raw_stem.split("_", 1)[0].lower()
            if prefix in known_prefixes:
                sample_lang = known_prefixes[prefix]
        if sample_lang and target_lang not in ("", "all", "multi") and sample_lang != target_lang:
            continue
        if use_clone_catalog:
            clone_dedup_key = (sample_lang, wav_path.name.lower(), norm in custom_paths_norm)
            if clone_dedup_key in seen_clone_keys:
                continue
            seen_clone_keys.add(clone_dedup_key)

        meta = voice_meta_map.get(raw_stem.lower(), {})
        v_gender = str(meta.get("gender") or "").strip().lower()
        if not v_gender:
            v_gender = _infer_sample_gender(wav_path, raw_stem)
        if gender_filter in ("female", "male") and v_gender in ("female", "male") and v_gender != gender_filter:
            continue

        display_name = str(meta.get("name") or "").strip()
        if not display_name:
            clean_stem = raw_stem
            if not folder_lang and "_" in raw_stem and raw_stem.split("_", 1)[0].lower() in known_prefixes:
                clean_stem = raw_stem.split("_", 1)[1]
            display_name = (clean_stem or raw_stem).replace("_", " ").strip().title() or wav_path.name
        result.append({
            "name": display_name,
            "file_name": wav_path.name,
            "path": str(wav_path),
            "gender": v_gender,
            "lang": sample_lang,
            "is_custom": "1" if norm in custom_paths_norm else "",
        })

    if use_clone_catalog:
        result.sort(
            key=lambda item: (
                0 if item.get("is_custom") == "1" else 1,
                0 if item.get("gender") == "female" else (1 if item.get("gender") == "male" else 2),
                str(item.get("name", "")).lower(),
            )
        )
    return result


CLONE_DEMO_SAMPLES_SUBDIR = "clone_demos"


def get_clone_demo_samples(
    engine_id: str,
    lang: Optional[str] = None,
    gender: Optional[str] = None,
) -> List[Dict[str, str]]:
    """
    Повертає список демонстраційних прикладів клонування для конкретного рушія
    з data/samples/clone_demos/<engine_id>/<lang>/*.{wav,ogg,flac,mp3}
    (а також безпосередньо з data/samples/clone_demos/<engine_id>/).
    """
    target_lang = str(lang if lang is not None else ((tm_ns() or sys.modules[__name__]).config.get("app_language", "uk") or "uk")).strip().lower()
    if target_lang == "ua":
        target_lang = "uk"
    gender_filter = str(
        gender if gender is not None else ((tm_ns() or sys.modules[__name__]).config.get("voice_gender_filter", "both") or "both")
    ).strip().lower()
    known_prefixes = {
        "ua": "uk",
        "uk": "uk",
        "ru": "ru",
        "en": "en",
        "pl": "pl",
        "de": "de",
        "fr": "fr",
        "es": "es",
    }

    exts = ("*.wav", "*.ogg", "*.flac", "*.mp3")
    candidates: List[Tuple[Path, str]] = []
    sample_roots = _get_sample_roots()
    for base_root in sample_roots:
        sub_dir = base_root / CLONE_DEMO_SAMPLES_SUBDIR / engine_id
        if not sub_dir.exists():
            continue
        for child_dir in sorted((p for p in sub_dir.iterdir() if p.is_dir()), key=lambda p: p.name.lower()):
            dir_lang = known_prefixes.get(child_dir.name.strip().lower(), "")
            for ext in exts:
                for p in sorted(child_dir.rglob(ext)):
                    candidates.append((p, dir_lang))
        for ext in exts:
            for p in sorted(sub_dir.glob(ext)):
                candidates.append((p, ""))

    # Build lookup map of reference clips in clone_voices/<lang>/<stem>.* for automatic pairing
    ref_lookup: Dict[Tuple[str, str], Path] = {}
    ref_lookup_any: Dict[str, Path] = {}
    for base_root in sample_roots:
        cv_dir = base_root / SHARED_CLONE_SAMPLES_SUBDIR
        if not cv_dir.exists():
            continue
        for child_dir in sorted((p for p in cv_dir.iterdir() if p.is_dir()), key=lambda p: p.name.lower()):
            rlang = known_prefixes.get(child_dir.name.strip().lower(), "")
            for ext in exts:
                for rp in sorted(child_dir.rglob(ext)):
                    key_stem = rp.stem.strip().lower()
                    if rlang:
                        ref_lookup.setdefault((rlang, key_stem), rp)
                    ref_lookup_any.setdefault(key_stem, rp)
        for ext in exts:
            for rp in sorted(cv_dir.glob(ext)):
                ref_lookup_any.setdefault(rp.stem.strip().lower(), rp)

    result: List[Dict[str, str]] = []
    seen_paths = set()
    for wav_path, folder_lang in candidates:
        # Skip explicit companion *_ref.* files (they are paired with the main result clip)
        if wav_path.stem.lower().endswith("_ref"):
            continue
        try:
            norm = str(wav_path.resolve()).lower()
        except OSError:
            norm = str(wav_path).lower()
        if norm in seen_paths or not wav_path.exists():
            continue
        seen_paths.add(norm)
        raw_stem = wav_path.stem
        if raw_stem.lower().startswith(f"{engine_id}_"):
            raw_stem = raw_stem[len(engine_id) + 1 :]
        sample_lang = folder_lang
        if not sample_lang and "_" in raw_stem:
            prefix = raw_stem.split("_", 1)[0].lower()
            if prefix in known_prefixes:
                sample_lang = known_prefixes[prefix]
        if sample_lang and target_lang not in ("", "all", "multi") and sample_lang != target_lang:
            continue

        v_gender = _infer_sample_gender(wav_path, raw_stem)
        if gender_filter in ("female", "male") and v_gender in ("female", "male") and v_gender != gender_filter:
            continue

        # Pair with companion <stem>_ref.* in the same folder first, then matching clone_voices/<lang>/<stem>.*
        ref_path_str = ""
        for ext in (".ogg", ".mp3", ".wav", ".flac"):
            local_ref = wav_path.with_name(f"{wav_path.stem}_ref{ext}")
            if local_ref.is_file():
                ref_path_str = str(local_ref)
                break
        if not ref_path_str:
            stem_key = wav_path.stem.strip().lower()
            matched_ref = ref_lookup.get((sample_lang, stem_key)) if sample_lang else None
            if matched_ref is None:
                matched_ref = ref_lookup_any.get(stem_key)
            if matched_ref is not None and matched_ref.is_file():
                ref_path_str = str(matched_ref)

        clean_stem = raw_stem
        if not folder_lang and "_" in raw_stem and raw_stem.split("_", 1)[0].lower() in known_prefixes:
            clean_stem = raw_stem.split("_", 1)[1]
        display_name = (clean_stem or raw_stem).replace("_", " ").strip().title() or wav_path.name
        result.append({
            "name": display_name,
            "file_name": wav_path.name,
            "path": str(wav_path),
            "ref_path": ref_path_str,
            "gender": v_gender,
            "lang": sample_lang,
            "is_custom": "",
        })

    result.sort(
        key=lambda item: (
            0 if item.get("gender") == "female" else (1 if item.get("gender") == "male" else 2),
            str(item.get("name", "")).lower(),
        )
    )
    return result


def get_online_samples_for_provider(
    provider: str,
    lang: Optional[str] = None,
    gender: Optional[str] = None,
) -> List[Dict[str, str]]:
    """
    Повертає список прикладів озвучення для онлайн-провайдера з
    ``data/samples/online/<provider>/<lang>/*.{wav,ogg,flac,mp3}``
    (та ``data/samples/online/<provider>/`` з префіксом мови у назві).
    """
    prov = str(provider or "").strip().lower()
    if not prov:
        return []
    target_lang = str(
        lang if lang is not None else ((tm_ns() or sys.modules[__name__]).config.get("app_language", "uk") or "uk")
    ).strip().lower()
    if target_lang == "ua":
        target_lang = "uk"
    gender_filter = str(
        gender if gender is not None else ((tm_ns() or sys.modules[__name__]).config.get("voice_gender_filter", "both") or "both")
    ).strip().lower()

    known_prefixes = {
        "ua": "uk",
        "uk": "uk",
        "ru": "ru",
        "en": "en",
        "pl": "pl",
        "de": "de",
        "fr": "fr",
        "es": "es",
    }

    voice_meta_map: Dict[str, Dict[str, Any]] = {}
    for v in ONLINE_PROVIDERS.get(prov, {}).get("voices", []):
        vid = str(v.get("id", "")).strip()
        if vid:
            voice_meta_map[vid.lower()] = v

    exts = ("*.wav", "*.ogg", "*.flac", "*.mp3")
    candidates: List[Tuple[Path, str]] = []
    for base_root in _get_sample_roots():
        sub_dir = base_root / ONLINE_SAMPLES_SUBDIR / prov
        if not sub_dir.exists():
            continue
        for child_dir in sorted((p for p in sub_dir.iterdir() if p.is_dir()), key=lambda p: p.name.lower()):
            dir_lang = known_prefixes.get(child_dir.name.strip().lower(), "")
            for ext in exts:
                for p in sorted(child_dir.rglob(ext)):
                    candidates.append((p, dir_lang))
        for ext in exts:
            for p in sorted(sub_dir.glob(ext)):
                candidates.append((p, ""))

    result: List[Dict[str, str]] = []
    seen_paths = set()
    for wav_path, folder_lang in candidates:
        try:
            norm = str(wav_path.resolve()).lower()
        except OSError:
            norm = str(wav_path).lower()
        if norm in seen_paths or not wav_path.exists():
            continue
        seen_paths.add(norm)

        raw_stem = wav_path.stem
        if raw_stem.lower().startswith(f"{prov}_"):
            raw_stem = raw_stem[len(prov) + 1 :]

        sample_lang = folder_lang
        clean_stem = raw_stem
        if "_" in raw_stem:
            prefix, rest = raw_stem.split("_", 1)
            mapped_prefix = known_prefixes.get(prefix.lower(), "")
            if mapped_prefix:
                if not sample_lang:
                    sample_lang = mapped_prefix
                    clean_stem = rest
                elif not folder_lang:
                    clean_stem = rest

        if sample_lang and target_lang not in ("", "all", "multi") and sample_lang != target_lang:
            continue

        meta = voice_meta_map.get(raw_stem.lower()) or voice_meta_map.get(clean_stem.lower()) or {}
        v_gender = str(meta.get("gender") or "").strip().lower()
        if not v_gender:
            v_gender = _infer_sample_gender(wav_path, raw_stem)
        if gender_filter in ("female", "male") and v_gender in ("female", "male") and v_gender != gender_filter:
            continue

        display_name = str(meta.get("name") or "").strip()
        if not display_name:
            base_label = clean_stem.replace("_", " ").strip() or wav_path.name
            stripped_label = re.sub(r"[\s_\-]+(?:F|M|Ж|М|Ч)$", "", base_label, flags=re.IGNORECASE).strip()
            if stripped_label:
                base_label = stripped_label
            display_name = base_label.title() if base_label.islower() else base_label

        result.append({
            "name": display_name,
            "file_name": wav_path.name,
            "path": str(wav_path),
            "gender": v_gender,
            "lang": sample_lang,
        })

    result.sort(
        key=lambda item: (
            0 if item.get("gender") == "female" else (1 if item.get("gender") == "male" else 2),
            str(item.get("name", "")).lower(),
        )
    )
    return result


def _has_whisper_marker(text: str) -> bool:
    low = str(text or "").lower()
    return "[whisper]" in low or "🤫" in low


def _is_inside_square_tag(text: str, pos: int) -> bool:
    """Повертає True, якщо індекс ``pos`` міститься всередині квадратних дужок ``[...]``."""
    last_open = text.rfind("[", 0, pos)
    if last_open == -1:
        return False
    last_close = text.rfind("]", 0, pos)
    return last_open > last_close


def _split_long_segment(segment: str, max_len: int) -> List[str]:
    """Розбиває занадто довгий фрагмент без крапок по крапці з комою, комі або пробілах."""
    rem = segment.strip()
    if max_len <= 0 or len(rem) <= max_len:
        return [rem] if rem else []

    out: List[str] = []
    min_cut = max(40, max_len // 3)
    while len(rem) > max_len:
        cut_at = -1
        for sep in ("; ", ": ", ", ", " — ", " - ", " "):
            search_end = max_len + (1 if sep == " " else len(sep))
            pos = rem.rfind(sep, min_cut, min(len(rem), search_end))
            while pos != -1 and _is_inside_square_tag(rem, pos):
                pos = rem.rfind(sep, min_cut, pos)
            if pos != -1:
                cut_at = pos if sep == " " else pos + len(sep.rstrip())
                break
        if cut_at <= 0:
            # Спробуємо пробіл одразу після max_len, щоб не різати слово
            nxt = rem.find(" ", max_len)
            while nxt != -1 and _is_inside_square_tag(rem, nxt):
                nxt = rem.find(" ", nxt + 1)
            if 0 < nxt <= max_len + 80:
                cut_at = nxt
            else:
                cut_at = max_len
                while cut_at > 1 and _is_inside_square_tag(rem, cut_at):
                    cut_at -= 1
        head = rem[:cut_at].strip()
        if head:
            out.append(head)
        rem = rem[cut_at:].strip()
    if rem:
        out.append(rem)
    return out


def split_into_sentences_punct(text: str, min_len: int = 25, max_len: int = 380) -> List[str]:
    """
    Розумно розбиває текст на речення за кінцевими знаками пунктуації (., !, ?),
    не розриваючи короткі фрази по комах, об'єднуючи занадто короткі (< min_len) речення,
    та безпечно ділить надто довгі фрагменти без крапок (> max_len) по паузах/пробілах.
    Якщо речення містить маркер шепоту (`[whisper]` / `🤫`), воно завжди відокремлюється від сусідніх.
    """
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return []
    raw = [p.strip() for p in re.split(r"(?<=[.!?])\s+", clean) if p and p.strip()]
    if not raw:
        raw = [clean]

    merged: List[str] = []
    buf = ""
    for s in raw:
        s_whisp = _has_whisper_marker(s)
        if s_whisp or _has_whisper_marker(buf):
            if buf:
                merged.append(buf)
                buf = ""
            if s_whisp:
                merged.append(s)
                continue
        buf = f"{buf} {s}" if buf else s
        if len(buf) >= min_len:
            merged.append(buf)
            buf = ""
    if buf:
        if merged and not _has_whisper_marker(merged[-1]) and not _has_whisper_marker(buf):
            merged[-1] += " " + buf
        else:
            merged.append(buf)

    if max_len <= 0:
        return merged
    final_chunks: List[str] = []
    for chunk in merged:
        if len(chunk) > max_len:
            final_chunks.extend(_split_long_segment(chunk, max_len))
        else:
            final_chunks.append(chunk)
    return final_chunks
