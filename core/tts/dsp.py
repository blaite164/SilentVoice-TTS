"""core/tts/dsp.py — Профілі та аудіофільтри DSP для SilentVoice TTS."""

from __future__ import annotations

import base64
from collections import deque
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


DEFAULT_DSP_SETTINGS: Dict[str, Any] = {
    "volume": 100,
    "enabled": False,
    "speed_enabled": False,
    "speed_rate": 1.00,
    "pitch_enabled": False,
    "pitch_steps": 0.0,
    "denoise_enabled": False,
    "denoise_prop": 0.30,
    "deess_enabled": False,
    "deess_db": -6.0,
    "gate_enabled": False,
    "gate_db": -45.0,
}


CUSTOM_EDGE_UK_DSP: Dict[str, Any] = {
    "volume": 180,
    "enabled": True,
    "speed_enabled": True,
    "speed_rate": 1.07,
    "pitch_enabled": True,
    "pitch_steps": 0.9,
    "denoise_enabled": True,
    "denoise_prop": 0.50,
    "deess_enabled": True,
    "deess_db": -8.0,
    "gate_enabled": True,
    "gate_db": -45.0,
}


_SILERO_NOISY_RU_VOICES = frozenset({
    "silero_ru_kseniya",
    "silero_ru_aidar",
    "silero_ru_baya",
})

_SILERO_NOISE_GATE_VOICES = _SILERO_NOISY_RU_VOICES | frozenset({
    "silero_ua_lada",
})


def _make_gate_default_dsp() -> Dict[str, Any]:
    defaults = dict(DEFAULT_DSP_SETTINGS)
    defaults["enabled"] = True
    defaults["gate_enabled"] = True
    defaults["gate_db"] = -45.0
    return defaults


def is_default_noise_gate_voice(engine_id: str, voice_id: str = "") -> bool:
    """Повертає True для голосів, де нойз-гейт потрібен за замовчуванням (усі Piper; Silero крім чистих RU/UK)."""
    eid = str(engine_id or "").strip()
    vid = str(voice_id or "").strip()
    if eid == "piper":
        return True
    if eid == "silero":
        if vid in _SILERO_NOISE_GATE_VOICES:
            return True
        return bool(vid) and not vid.startswith(("silero_ru_", "silero_ua_", "silero_uk_"))
    return False


is_silero_noisy_ru_voice = is_default_noise_gate_voice


def ensure_forced_noise_gate_dsp(
    dsp: Optional[Dict[str, Any]],
    engine_id: str,
    voice_id: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Примусово увімкнутий нойз-гейт для режимів без власної панелі DSP (читання виділеного тексту,
    OCR, чат Twitch тощо) на голосах із фоновим шумом — без впливу на вкладку налаштувань DSP.
    """
    if not is_default_noise_gate_voice(engine_id, voice_id):
        return dsp
    out = dict(dsp) if isinstance(dsp, dict) else _make_gate_default_dsp()
    out["enabled"] = True
    out["gate_enabled"] = True
    if "gate_db" not in out:
        out["gate_db"] = -45.0
    return out


def _resolve_dsp_key_and_defaults(engine_id: str, voice_id: str = "") -> Tuple[str, Dict[str, Any]]:
    """Визначає ключ збереження DSP та дефолтний пресет (для Chirp, шумних Silero, усіх Piper та кастомного Edge-голосу)."""
    v_str = str(voice_id or "").strip()
    if v_str.endswith("::custom"):
        defaults = dict(CUSTOM_EDGE_UK_DSP)
        return f"{engine_id}::voice::{v_str}", defaults
    if "chirp" in v_str.lower():
        return f"{engine_id}::chirp", _make_gate_default_dsp()
    if engine_id == "piper":
        return engine_id, _make_gate_default_dsp()
    if engine_id == "silero" and v_str in _SILERO_NOISY_RU_VOICES:
        return f"{engine_id}::ru_noisy", _make_gate_default_dsp()
    if engine_id == "silero" and v_str == "silero_ua_lada":
        return f"{engine_id}::ua_lada", _make_gate_default_dsp()
    if engine_id == "silero" and v_str and not v_str.startswith(("silero_ru_", "silero_ua_", "silero_uk_")):
        return f"{engine_id}::other_langs", _make_gate_default_dsp()
    return engine_id, dict(DEFAULT_DSP_SETTINGS)


def get_engine_dsp_settings(engine_id: str, voice_id: str = "") -> Dict[str, Any]:
    """Повертає словник налаштувань DSP для вказаного TTS-движка (та/або конкретного голосу)."""
    key, merged = _resolve_dsp_key_and_defaults(engine_id, voice_id)
    if not engine_id:
        return merged
    all_dsp = (tm_ns() or sys.modules[__name__]).config.get("engine_dsp_settings", {})
    if isinstance(all_dsp, dict) and isinstance(all_dsp.get(key), dict):
        merged.update(all_dsp[key])
    return merged


def save_engine_dsp_settings(
    engine_id: str,
    settings: Dict[str, Any],
    voice_id: str = "",
    *,
    deferred: bool = False,
) -> None:
    """Зберігає словник налаштувань DSP для вказаного TTS-движка (та/або конкретного голосу)."""
    if not engine_id:
        return
    cfg = (tm_ns() or sys.modules[__name__]).config
    key, merged = _resolve_dsp_key_and_defaults(engine_id, voice_id)
    all_dsp = dict(cfg.get("engine_dsp_settings", {}) or {})
    if isinstance(all_dsp.get(key), dict):
        merged.update(all_dsp[key])
    merged.update(settings)
    all_dsp[key] = merged
    if deferred:
        cfg.set("engine_dsp_settings", all_dsp, auto_save=False)
        cfg.schedule_save(0.22)
    else:
        cfg.set("engine_dsp_settings", all_dsp)


def _fx_highpass(x: np.ndarray, sr: int, cutoff: float = 80.0, order: int = 2) -> np.ndarray:
    """Зрізає низькочастотний гул нижче 80 Гц."""
    if len(x) < 32:
        return x
    nyquist = sr / 2.0
    if cutoff <= 0 or cutoff >= nyquist:
        return x
    ord_i = max(1, int(order))
    if "scipy.signal" in sys.modules:
        try:
            from scipy.signal import butter, sosfiltfilt

            sos = butter(ord_i, cutoff, btype="highpass", fs=sr, output="sos")
            return sosfiltfilt(sos, x).astype(np.float32)
        except Exception:
            pass
    try:
        n = len(x)
        spec = np.fft.rfft(x.astype(np.float32))
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
        ratio = np.divide(float(cutoff), np.maximum(freqs, 1e-6))
        mag = np.where(freqs > 0.0, 1.0 / (1.0 + np.power(ratio, 2 * ord_i)), 0.0)
        return np.fft.irfft(spec * mag, n=n).astype(np.float32)
    except Exception:
        return x


def _fx_deesser(
    x: np.ndarray,
    sr: int,
    low: float = 5000.0,
    high: float = 8000.0,
    threshold_db: float = -25.0,
    reduction_db: float = -6.0,
) -> np.ndarray:
    """Пом'якшує різкі шиплячі та свистячі звуки («с», «ш», «щ», «ц»)."""
    if len(x) < 32 or reduction_db >= 0.0:
        return x
    nyquist = sr / 2.0
    if low >= nyquist:
        return x
    high_clamped = min(high, nyquist - 100.0)
    if high_clamped <= low:
        return x
    try:
        from scipy.ndimage import uniform_filter1d
        from scipy.signal import butter, sosfiltfilt
        sos = butter(4, [low, high_clamped], btype="bandpass", fs=sr, output="sos")
        band = sosfiltfilt(sos, x)
        rest = x - band
        env = np.abs(band)
        thresh = 10.0 ** (threshold_db / 20.0)
        reduction = 10.0 ** (reduction_db / 20.0)
        gain = np.where(env > thresh, reduction, 1.0)
        smooth_win = max(3, int(sr * 0.005))
        gain = uniform_filter1d(gain.astype(np.float32), size=smooth_win, mode="nearest")
        return (rest + band * gain).astype(np.float32)
    except Exception:
        return x


def _fx_denoise(x: np.ndarray, sr: int, prop_decrease: float = 0.3) -> np.ndarray:
    """Стаціонарне шумозаглушення для усунення металевого призвуку та фонового шипіння."""
    if len(x) < 64 or prop_decrease <= 0.01:
        return x
    try:
        import noisereduce as nr
        return nr.reduce_noise(
            y=x, sr=sr, prop_decrease=float(min(1.0, max(0.0, prop_decrease))), stationary=True
        ).astype(np.float32)
    except Exception:
        return x


def _fx_noise_gate(
    x: np.ndarray,
    sr: int,
    threshold_db: float = -45.0,
    attack_ms: float = 2.0,
    hold_ms: float = 25.0,
    release_ms: float = 60.0,
    floor_db: float = -80.0,
) -> np.ndarray:
    """Студійний нойз-гейт на чистому NumPy (без холодного імпорту SciPy): прибирає фоновий шум у паузах."""
    if len(x) == 0:
        return x

    thresh_lin = float(10.0 ** (threshold_db / 20.0))
    floor_lin = float(10.0 ** (floor_db / 20.0))
    win_len = max(1, int(sr * 0.004))

    env_hl = win_len // 2
    env_hr = win_len - 1 - env_hl
    sq_pad = np.pad((x * x).astype(np.float64), (env_hl + 1, env_hr), mode="constant")
    cs_sq = np.cumsum(sq_pad)
    env = np.sqrt(np.maximum(0.0, (cs_sq[win_len:] - cs_sq[:-win_len]) / float(win_len)) + 1e-12).astype(np.float32)

    attack_coef = float(np.exp(-1.0 / (max(1e-4, attack_ms * 0.001) * sr)))
    release_coef = float(np.exp(-1.0 / (max(1e-4, release_ms * 0.001) * sr)))
    hold_samples = max(0, int(hold_ms * 0.001 * sr))

    open_raw = env >= thresh_lin
    if hold_samples > 0:
        w = hold_samples + 1
        hl = (w // 2) - ((w - 1) // 2)
        hr = w - 1 - hl
        op_pad = np.pad(open_raw.astype(np.int32), (hl + 1, hr), mode="constant")
        cs_op = np.cumsum(op_pad)
        is_open = (cs_op[w:] - cs_op[:-w]) > 0
    else:
        is_open = open_raw

    n = len(env)
    changes = np.flatnonzero(is_open[1:] != is_open[:-1]) + 1
    starts = np.concatenate(([0], changes))
    ends = np.concatenate((changes, [n]))

    gains = np.empty(n, dtype=np.float32)
    g_prev = floor_lin
    for s, e in zip(starts, ends):
        length = int(e - s)
        if is_open[s]:
            target, coef = 1.0, attack_coef
        else:
            target, coef = floor_lin, release_coef
        exps = np.power(coef, np.arange(1, length + 1, dtype=np.float64))
        seg = target + (g_prev - target) * exps
        gains[s:e] = seg.astype(np.float32)
        g_prev = float(seg[-1])
    return (x * gains).astype(np.float32)


def _time_stretch_ola(x: np.ndarray, sr: int, stretch_rate: float) -> np.ndarray:
    """Змінює темп мовлення (stretch_rate > 1 — швидше, < 1 — повільніше) без зміни висоти голосу (OLA)."""
    if abs(stretch_rate - 1.0) < 0.01 or len(x) < 512:
        return x
    win_size = max(256, int(sr * 0.025))
    if win_size % 2 != 0:
        win_size += 1
    hop_out = win_size // 2
    hop_in = max(1, int(round(hop_out * stretch_rate)))
    window = np.hanning(win_size).astype(np.float32)

    num_frames = max(1, (len(x) - win_size) // hop_in + 1)
    out_len = (num_frames - 1) * hop_out + win_size
    out = np.zeros(out_len, dtype=np.float32)
    norm = np.zeros(out_len, dtype=np.float32)

    for i in range(num_frames):
        in_start = i * hop_in
        out_start = i * hop_out
        frame = x[in_start : in_start + win_size]
        if len(frame) < win_size:
            frame = np.pad(frame, (0, win_size - len(frame)))
        out[out_start : out_start + win_size] += frame * window
        norm[out_start : out_start + win_size] += window ** 2

    mask = norm > 1e-6
    out[mask] /= norm[mask]
    return out


def _fx_speed_and_pitch_array(
    x: np.ndarray, sr: int, speed_rate: float = 1.0, pitch_steps: float = 0.0
) -> np.ndarray:
    """Одночасна зміна швидкості мовлення та тону (висоти) голосу у півтонах через ffmpeg atempo (з OLA fallback)."""
    has_speed = abs(speed_rate - 1.0) > 0.01
    has_pitch = abs(pitch_steps) > 0.05
    if not has_speed and not has_pitch or len(x) < 64:
        return x

    pitch_ratio = float(2.0 ** (pitch_steps / 12.0)) if has_pitch else 1.0
    atempo_rate = float(speed_rate) / pitch_ratio

    ffmpeg_exe = (tm_ns()._find_ffmpeg_exe() if tm_ns() is not None else __import__('core.tts.specs', fromlist=['_find_ffmpeg_exe'])._find_ffmpeg_exe())
    if ffmpeg_exe:
        try:
            filters: List[str] = []
            if has_pitch:
                filters.append(f"asetrate={sr * pitch_ratio:.2f}")
                filters.append(f"aresample={sr}")
            r = atempo_rate
            if abs(r - 1.0) > 1e-4:
                while r > 2.0:
                    filters.append("atempo=2.0")
                    r /= 2.0
                while r < 0.5:
                    filters.append("atempo=0.5")
                    r /= 0.5
                filters.append(f"atempo={r:.6f}")

            if filters:
                buf_in = io.BytesIO()
                sf.write(buf_in, x.astype(np.float32), int(sr), format="WAV", subtype="FLOAT")
                cmd = [
                    ffmpeg_exe, "-y", "-loglevel", "error",
                    "-f", "wav", "-i", "pipe:0",
                    "-filter:a", ",".join(filters),
                    "-f", "wav", "-acodec", "pcm_f32le", "pipe:1",
                ]
                extra_kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
                res = subprocess.run(
                    cmd,
                    input=buf_in.getvalue(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=30,
                    **extra_kwargs,
                )
                if res.returncode == 0 and res.stdout:
                    out_data, _out_sr = sf.read(io.BytesIO(res.stdout), dtype="float32")
                    if out_data.ndim > 1:
                        out_data = np.mean(out_data, axis=1).astype(np.float32)
                    return out_data.astype(np.float32)
        except Exception:
            pass

    # Fallback якщо ffmpeg недоступний
    stretched = _time_stretch_ola(x, sr, atempo_rate)
    if has_pitch and len(stretched) > 16:
        new_len = max(1, int(round(len(stretched) / pitch_ratio)))
        old_idx = np.linspace(0.0, 1.0, num=len(stretched), dtype=np.float32)
        new_idx = np.linspace(0.0, 1.0, num=new_len, dtype=np.float32)
        stretched = np.interp(new_idx, old_idx, stretched).astype(np.float32)
    return stretched


def _apply_volume_and_limiter(samples: np.ndarray, volume_scale: float) -> np.ndarray:
    """Застосовує підсилення та soft-knee лімітер для уникнення кліпінгу (як у AI-проєкті)."""
    if abs(volume_scale - 1.0) < 1e-4:
        return samples
    if volume_scale <= 0.0:
        return np.zeros_like(samples)

    scaled = samples * float(volume_scale)
    max_peak = float(np.max(np.abs(scaled))) if scaled.size > 0 else 0.0
    if max_peak > 0.80:
        threshold = 0.80
        mask = np.abs(scaled) > threshold
        if np.any(mask):
            excess = np.abs(scaled[mask]) - threshold
            compressed = threshold + 0.19 * np.tanh(excess / 0.30)
            scaled[mask] = np.sign(scaled[mask]) * compressed

    return np.clip(scaled, -1.0, 1.0)


def apply_engine_dsp(
    samples: np.ndarray,
    sr: int,
    engine_id: str,
    voice_id: str = "",
    dsp_override: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, int]:
    """Застосовує індивідуальний ланцюжок покращення звуку (DSP) та гучність для вказаного TTS-движка."""
    if samples is None or len(samples) == 0:
        return samples, sr
    dsp = dict(dsp_override) if isinstance(dsp_override, dict) else (tm_ns() or sys.modules[__name__]).get_engine_dsp_settings(engine_id, voice_id)
    vol_scale = max(0.0, min(2.0, float(dsp.get("volume", 100)) / 100.0))

    x = np.asarray(samples, dtype=np.float32)

    any_fx = (
        bool(dsp.get("denoise_enabled", False))
        or bool(dsp.get("deess_enabled", False))
        or bool(dsp.get("speed_enabled", False))
        or bool(dsp.get("pitch_enabled", False))
        or bool(dsp.get("gate_enabled", False))
    )
    if any_fx:
        if x.ndim > 1:
            x = np.mean(x, axis=1).astype(np.float32)
        if bool(dsp.get("denoise_enabled", False)):
            prop = float(dsp.get("denoise_prop", 0.30))
            x = _fx_denoise(x, sr, prop_decrease=prop)

        x = _fx_highpass(x, sr, cutoff=80.0, order=2)

        if bool(dsp.get("deess_enabled", False)):
            reduc_db = float(dsp.get("deess_db", -6.0))
            x = _fx_deesser(x, sr, reduction_db=reduc_db)

        speed_rate = float(dsp.get("speed_rate", 1.0)) if bool(dsp.get("speed_enabled", False)) else 1.0
        pitch_steps = float(dsp.get("pitch_steps", 0.0)) if bool(dsp.get("pitch_enabled", False)) else 0.0
        if abs(speed_rate - 1.0) > 0.01 or abs(pitch_steps) > 0.05:
            x = _fx_speed_and_pitch_array(x, sr, speed_rate=speed_rate, pitch_steps=pitch_steps)

        if bool(dsp.get("gate_enabled", False)):
            gate_db = float(dsp.get("gate_db", -45.0))
            x = _fx_noise_gate(x, sr, threshold_db=gate_db)

    x = _apply_volume_and_limiter(x, vol_scale)
    return np.clip(x, -1.0, 1.0).astype(np.float32), sr
