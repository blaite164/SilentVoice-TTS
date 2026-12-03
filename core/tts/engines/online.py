"""core/tts/engines/online.py — Міксин хмарних TTS-провайдерів та завантаження каталогів голосів."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import concurrent.futures
from datetime import datetime, timezone
import gc
import gzip
import hashlib
import hmac
import importlib
import io
import ipaddress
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
from xml.sax.saxutils import escape as _xml_escape
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import numpy as np
import requests
import soundfile as sf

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
from core.tts.dsp import _fx_speed_and_pitch_array
from core.tts.specs import (
    AZURE_REGIONS,
    DEEPGRAM_SUPPORTED_LANGS,
    FISH_AUDIO_API_MODELS,
    ONLINE_PROVIDERS,
    POLLY_REGIONS,
    POLLY_SUPPORTED_LANGS,
    check_google_quota,
    classify_google_voice_model,
    is_azure_supported_for_lang,
    is_deepgram_supported_for_lang,
    is_polly_supported_for_lang,
    record_google_usage,
)


def _is_loopback_url(url: str) -> bool:
    """Повертає True, якщо URL вказує на локальну машину (localhost / 127.0.0.1 / ::1)."""
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
        host = (parsed.hostname or "").strip().lower().strip("[]")
        if not host:
            return False
        if host == "localhost" or host.endswith(".localhost"):
            return True
        return ipaddress.ip_address(host).is_loopback
    except Exception:
        return False


def _normalize_local_tts_base_url(raw_url: str) -> Tuple[str, str]:
    """Нормалізує адресу локального OpenAI-сумісного TTS-сервера -> (api_base, speech_url)."""
    url = str(raw_url or "").strip()
    if not url:
        url = str(ONLINE_PROVIDERS["local_tts_api"].get("default_base_url", "http://127.0.0.1:8880/v1"))
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        url = f"http://{url}"
    url = url.rstrip("/")
    low = url.lower()
    if low.endswith("/audio/speech"):
        api_base = url[: -len("/audio/speech")].rstrip("/")
        return api_base, url
    parsed = urllib.parse.urlsplit(url)
    path = (parsed.path or "").rstrip("/")
    if not path:
        api_base = f"{url}/v1"
    else:
        api_base = url
    return api_base, f"{api_base}/audio/speech"


def _aws_sigv4_headers(
    method: str,
    host: str,
    canonical_uri: str,
    query_params: Optional[Dict[str, str]],
    body_bytes: bytes,
    access_key: str,
    secret_key: str,
    region: str,
    service: str = "polly",
    content_type: str = "",
    now_utc: Optional[datetime] = None,
) -> Tuple[Dict[str, str], str]:
    """Формує підписані заголовки AWS Signature Version 4 (без залежності від boto3) та канонічний query string."""
    dt = now_utc or datetime.now(timezone.utc)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    encoded_params = sorted(
        (
            urllib.parse.quote(str(k), safe="-_.~"),
            urllib.parse.quote(str(v), safe="-_.~"),
        )
        for k, v in (query_params or {}).items()
    )
    canonical_qs = "&".join(f"{k}={v}" for k, v in encoded_params)

    payload_hash = hashlib.sha256(body_bytes).hexdigest()
    hdrs_lower: Dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        hdrs_lower["content-type"] = content_type

    sorted_hdr_keys = sorted(hdrs_lower.keys())
    canonical_headers = "".join(f"{k}:{hdrs_lower[k].strip()}\n" for k in sorted_hdr_keys)
    signed_headers = ";".join(sorted_hdr_keys)

    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri or "/",
            canonical_qs,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _sign(key_bytes: bytes, msg: str) -> bytes:
        return hmac.new(key_bytes, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers: Dict[str, str] = {
        "Host": host,
        "X-Amz-Date": amz_date,
        "X-Amz-Content-Sha256": payload_hash,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers, canonical_qs


def _polly_short_lang(lang_code: str) -> str:
    norm = str(lang_code or "").strip().lower().replace("_", "-")
    short = norm.split("-", 1)[0] if "-" in norm else norm
    if short in ("cmn", "yue"):
        return "zh"
    if short == "arb":
        return "ar"
    if short == "no":
        return "nb"
    return short


def _guess_kokoro_gender(voice_id: str) -> Optional[str]:
    low = str(voice_id or "").strip().lower()
    if len(low) >= 3 and low[2] == "_" and low[0] in "abefhijpz":
        if low[1] == "f":
            return "female"
        if low[1] == "m":
            return "male"
    return None


class OnlineTTSEnginesMixin:
    def _synth_online_item(
        self,
        engine_id: str,
        voice_id: str,
        text: str,
        speed: float,
        item_override: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        tag = engine_id.split(":", 1)[1] if ":" in engine_id else "edge"
        if tag == "edge":
            return self._synth_edge_tts(format_stress_marks(text, "strip"), voice_id, speed)

        if isinstance(item_override, dict) and str(item_override.get("id", "")) == tag:
            item: Optional[Dict[str, Any]] = item_override
        else:
            online_items: List[Dict[str, Any]] = (tm_ns() or sys.modules[__name__]).config.get("online_items", [])
            item = next((x for x in online_items if str(x.get("id")) == tag), None)
        if not item:
            raise RuntimeError(tr("tts.err.online_removed", "Вибраний онлайн-сервіс було видалено зі списку."))

        provider = str(item.get("provider", "")).strip()
        api_key = str(item.get("api_key", "")).strip()

        if provider == "silero_bot":
            return self._synth_silero_bot(format_stress_marks(text, "plus"), voice_id, speed, item)

        clean_text = format_stress_marks(text, "strip")
        if provider == "edge":
            if not bool(item.get("installed", False)):
                raise RuntimeError(tr("tts.err.edge_not_installed_tab", "Бібліотека Edge-TTS ще не встановлена. Натисніть «Встановити» у вкладці «Онлайн-голоси»."))
            return self._synth_edge_tts(clean_text, voice_id, speed)
        if provider == "google":
            return self._synth_google_cloud(clean_text, voice_id, api_key, speed, item)
        if provider == "elevenlabs":
            return self._synth_elevenlabs(clean_text, voice_id, api_key, item)
        if provider == "openai":
            return self._synth_openai(clean_text, voice_id, api_key, speed, item)
        if provider == "fish_audio":
            return self._synth_fish_audio(clean_text, voice_id, api_key, speed, item)
        if provider == "gemini_tts":
            return self._synth_gemini_tts(clean_text, voice_id, api_key, item)
        if provider == "azure":
            return self._synth_azure(clean_text, voice_id, api_key, speed, item)
        if provider == "deepgram":
            return self._synth_deepgram(clean_text, voice_id, api_key, speed, item)
        if provider == "polly":
            return self._synth_polly(clean_text, voice_id, api_key, speed, item)
        if provider == "local_tts_api":
            return self._synth_local_tts_api(clean_text, voice_id, api_key, speed, item)
        raise RuntimeError(tr("tts.err.unknown_online_provider", "Невідомий онлайн-провайдер: {provider}", provider=provider))


    def _synth_silero_bot(
        self,
        text: str,
        voice_id: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        from core.telegram_silero import telegram_silero

        audio_bytes, _mime = telegram_silero.synthesize(
            text=text,
            voice_code=voice_id,
            timeout_sec=30.0,
        )
        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        if abs(speed - 1.0) > 0.02:
            data = _fx_speed_and_pitch_array(data, int(sr), speed_rate=speed)
        return data, int(sr)


    def _synth_edge_tts(self, text: str, voice_name: str, speed: float) -> Tuple[np.ndarray, int]:
        try:
            import edge_tts
        except ImportError:
            raise RuntimeError(tr("tts.err.edge_not_installed_near", "Бібліотека edge-tts не встановлена. Натисніть «Встановити» біля Microsoft Edge-TTS у вкладці «Онлайн-голоси»."))

        if not voice_name:
            voice_name = ONLINE_PROVIDERS["edge"]["voices"][0]["id"]
        voice_name = str(voice_name).split("::", 1)[0].strip()

        pct = int(round((speed - 1.0) * 100))
        rate_str = f"{pct:+d}%"

        async def _fetch() -> bytes:
            import aiohttp

            last_exc: Optional[BaseException] = None
            for attempt in range(2):
                buf = bytearray()
                connector, http_proxy = get_edge_tts_proxy_config()
                if attempt > 0 and connector is None and http_proxy is None:
                    connector = aiohttp.TCPConnector(family=socket.AF_INET, force_close=True)
                try:
                    comm = edge_tts.Communicate(
                        text,
                        voice_name,
                        rate=rate_str,
                        connector=connector,
                        proxy=http_proxy,
                    )
                    async for chunk in comm.stream():
                        if chunk["type"] == "audio":
                            buf.extend(chunk["data"])
                    return bytes(buf)
                except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                    last_exc = exc
                    if buf or attempt >= 1:
                        raise
                    await asyncio.sleep(0.3)
            if last_exc is not None:
                raise last_exc
            return b""

        loop = asyncio.new_event_loop()
        loop.set_exception_handler(
            lambda lp, ctx: None if isinstance(ctx.get("exception"), ConnectionResetError) else lp.default_exception_handler(ctx)
        )
        try:
            audio_bytes = loop.run_until_complete(_fetch())
        finally:
            loop.close()

        if not audio_bytes:
            raise RuntimeError(tr("tts.err.edge_empty", "Edge-TTS повернув порожню відповідь. Перевірте інтернет-з'єднання."))
        data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    def _synth_elevenlabs(self, text: str, voice_id: str, api_key: str, item: Optional[Dict[str, Any]] = None) -> Tuple[np.ndarray, int]:
        if not api_key:
            raise RuntimeError(tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="ElevenLabs API"))
        custom_vid = str((item or {}).get("reference_id", "")).strip()
        if custom_vid:
            voice_id = custom_vid
        if not voice_id:
            voice_id = ONLINE_PROVIDERS["elevenlabs"]["voices"][0]["id"]
        model_id = str((item or {}).get("model", "")).strip() or "eleven_flash_v2_5"
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {"xi-api-key": api_key, "Content-Type": "application/json"}
        payload = {
            "text": text,
            "model_id": model_id,
        }
        resp = self._http_session.post(url, headers=headers, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=20)
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="ElevenLabs API", code=resp.status_code, msg=resp.text[:140]))
        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    def _synth_openai(self, text: str, voice: str, api_key: str, speed: float, item: Optional[Dict[str, Any]] = None) -> Tuple[np.ndarray, int]:
        clean_key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not clean_key:
            raise RuntimeError(tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="OpenAI TTS API"))
        if not voice:
            voice = ONLINE_PROVIDERS["openai"]["voices"][0]["id"]
        model_id = str((item or {}).get("model", "")).strip() or "tts-1"
        url = "https://api.openai.com/v1/audio/speech"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {clean_key}",
        }
        payload = {
            "model": model_id,
            "input": text,
            "voice": voice,
            "speed": max(0.25, min(4.0, speed)),
            "response_format": "wav",
        }
        resp = self._http_session.post(url, headers=headers, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=20)
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="OpenAI TTS API", code=resp.status_code, msg=resp.text[:140]))
        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    def _synth_google_cloud(
        self,
        text: str,
        voice_name: str,
        api_key: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        if not api_key:
            raise RuntimeError(tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="Google Cloud TTS API"))
        if not voice_name:
            voice_name = ONLINE_PROVIDERS["google"]["voices"][0]["id"]

        family, _has_free = classify_google_voice_model(voice_name)
        paid_enabled = bool((item or {}).get("paid_enabled", False))
        if not paid_enabled:
            allowed, used, limit = check_google_quota(family, len(text))
            if not allowed:
                if limit <= 0:
                    raise RuntimeError(
                        tr(
                            "tts.err.google_paid_only",
                            "Модель {family} не входить до безкоштовного ліміту Google Cloud. Увімкніть «💳 Перейти на платно» у вкладці «Онлайн-голоси».",
                            family=family,
                        )
                    )
                raise RuntimeError(
                    tr(
                        "tts.err.google_quota_reached",
                        "Досягнуто безпечний безкоштовний ліміт Google Cloud для {family}: {used} / {limit} симв. за поточний місяць (запас 50 000 до ліміту Google). Ліміт автоматично скинеться 1-го числа, або увімкніть «💳 Перейти на платно».",
                        family=family,
                        used=f"{used:,}",
                        limit=f"{limit:,}",
                    )
                )

        parts = voice_name.split("-")
        lang_code = "-".join(parts[:2]) if len(parts) >= 2 else "uk-UA"
        url = "https://texttospeech.googleapis.com/v1/text:synthesize"
        payload: Dict[str, Any] = {
            "input": {"text": text},
            "voice": {"languageCode": lang_code, "name": voice_name},
            "audioConfig": {"audioEncoding": "LINEAR16", "speakingRate": round(speed, 2)},
        }
        resp = self._http_session.post(url, params={"key": api_key}, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=20)
        if resp.status_code == 400 and ("speaking" in resp.text.lower() or "rate" in resp.text.lower()):
            payload["audioConfig"] = {"audioEncoding": "LINEAR16"}
            resp = self._http_session.post(url, params={"key": api_key}, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=20)
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Google Cloud TTS", code=resp.status_code, msg=resp.text[:140]))

        record_google_usage(family, len(text))

        b64 = resp.json().get("audioContent", "")
        raw_bytes = base64.b64decode(b64)
        data, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    def _synth_fish_audio(
        self,
        text: str,
        voice_id: str,
        api_key: str,
        speed: float,
        item: Dict[str, Any],
    ) -> Tuple[np.ndarray, int]:
        clean_key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not clean_key:
            raise RuntimeError(tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="Fish Audio API"))

        ref_id = str(voice_id or "").strip()
        if not ref_id or ref_id == "default":
            ref_id = str(item.get("reference_id", "")).strip()

        model_ver = str(item.get("model", "s2.1-pro-free")).strip() or "s2.1-pro-free"
        url = "https://api.fish.audio/v1/tts"
        headers = {
            "Authorization": f"Bearer {clean_key}",
            "Content-Type": "application/json",
            "model": model_ver,
        }
        payload: Dict[str, Any] = {
            "text": text,
            "format": "wav",
            "prosody": {
                "speed": round(max(0.5, min(2.0, float(speed))), 2),
            },
        }
        if ref_id:
            payload["reference_id"] = ref_id

        resp = self._http_session.post(url, headers=headers, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=25)
        if resp.status_code != 200:
            err_detail = resp.text[:160]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict) and err_json.get("message"):
                    err_detail = str(err_json["message"])[:160]
            except Exception:
                pass
            if resp.status_code == 401:
                raise RuntimeError(
                    tr(
                        "tts.err.fish_401",
                        "Fish Audio API (401): Невірний або недійсний API-ключ (Invalid Token). Перевірте ключ у кабінеті fish.audio → API Keys та оновіть його у вкладці «Онлайн-голоси».",
                    )
                )
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Fish Audio API", code=resp.status_code, msg=err_detail))

        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    def _synth_gemini_tts(
        self,
        text: str,
        voice_name: str,
        api_key: str,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        clean_key = str(api_key or "").strip().strip("\"'")
        if not clean_key:
            raise RuntimeError(tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="Gemini TTS"))
        if not voice_name:
            voice_name = "Kore"
        avail = list((item or {}).get("available_models") or [])
        fallback_model = str(avail[0]).strip() if avail else "gemini-3.8-flash-lite-tts"
        model_id = str((item or {}).get("model", "")).strip() or fallback_model
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
        headers = {
            "x-goog-api-key": clean_key,
            "Content-Type": "application/json",
        }
        payload = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice_name,
                        }
                    }
                },
            },
        }
        resp = self._http_session.post(url, headers=headers, json=payload, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=25)
        if resp.status_code != 200:
            err_detail = resp.text[:180]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict) and isinstance(err_json.get("error"), dict):
                    err_detail = str(err_json["error"].get("message", err_detail))[:180]
            except Exception:
                pass
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Gemini TTS API", code=resp.status_code, msg=err_detail))

        r_json = resp.json()
        inline = None
        for cand in r_json.get("candidates", []) or []:
            parts = ((cand.get("content") or {}).get("parts") or [])
            for p in parts:
                if isinstance(p, dict) and isinstance(p.get("inlineData"), dict) and p["inlineData"].get("data"):
                    inline = p["inlineData"]
                    break
            if inline:
                break
        if not inline:
            raise RuntimeError(tr("tts.err.gemini_no_audio", "Gemini TTS повернув відповідь без аудіо."))

        raw_bytes = base64.b64decode(inline["data"])
        if raw_bytes[:4] == b"RIFF":
            data, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
            if data.ndim > 1:
                data = np.mean(data, axis=1).astype(np.float32)
            return data, int(sr)

        mime = str(inline.get("mimeType", ""))
        m_rate = re.search(r"rate=(\d+)", mime)
        sr = int(m_rate.group(1)) if m_rate else 24000
        pcm = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        return pcm, sr


    @staticmethod
    def _build_azure_ssml(
        text: str,
        voice_name: str,
        speed: float = 1.0,
        *,
        style: str = "",
        style_degree: float = 1.0,
        role: str = "",
        pitch_pct: int = 0,
    ) -> str:
        """Формує SSML-документ для Azure Cognitive Services TTS з підтримкою стилів, інтенсивності та ролей."""
        v_clean = str(voice_name or "en-US-JennyNeural").strip()
        parts = v_clean.split("-")
        locale = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else "en-US"
        esc_attr = lambda val: _xml_escape(str(val or ""), {'"': "&quot;"})

        style_val = str(style or "").strip()
        if style_val.lower() in ("", "normal", "default"):
            style_val = ""
        role_val = str(role or "").strip()
        if role_val.lower() in ("", "default"):
            role_val = ""

        try:
            deg_val = max(0.01, min(2.0, float(style_degree)))
        except (TypeError, ValueError):
            deg_val = 1.0
        try:
            pitch_val = max(-50, min(50, int(pitch_pct)))
        except (TypeError, ValueError):
            pitch_val = 0

        rate_pct = max(-50, min(100, int(round((float(speed) - 1.0) * 100))))
        use_express = bool(style_val or role_val)
        use_prosody = (rate_pct != 0) or (pitch_val != 0)

        safe_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text or ""))
        inner = _xml_escape(safe_text)
        if use_prosody:
            pros_attrs: List[str] = []
            if rate_pct != 0:
                pros_attrs.append(f'rate="{rate_pct:+d}%"')
            if pitch_val != 0:
                pros_attrs.append(f'pitch="{pitch_val:+d}%"')
            inner = f"<prosody {' '.join(pros_attrs)}>{inner}</prosody>"

        if use_express:
            exp_attrs: List[str] = []
            if style_val:
                exp_attrs.append(f'style="{esc_attr(style_val)}"')
                if abs(deg_val - 1.0) >= 0.01:
                    exp_attrs.append(f'styledegree="{deg_val:.2f}"')
            if role_val:
                exp_attrs.append(f'role="{esc_attr(role_val)}"')
            inner = f"<mstts:express-as {' '.join(exp_attrs)}>{inner}</mstts:express-as>"

        ns_mstts = ' xmlns:mstts="https://www.w3.org/2001/mstts"' if use_express else ""
        return (
            f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis"{ns_mstts} '
            f'xml:lang="{esc_attr(locale)}">'
            f'<voice name="{esc_attr(v_clean)}">{inner}</voice>'
            f"</speak>"
        )


    def _synth_azure(
        self,
        text: str,
        voice_name: str,
        api_key: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        clean_key = str(api_key or "").strip().strip("\"'")
        if not clean_key:
            raise RuntimeError(
                tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="Microsoft Azure TTS API")
            )
        if not voice_name:
            voice_name = ONLINE_PROVIDERS["azure"]["voices"][0]["id"]

        cfg_item = item or {}
        raw_region = str(cfg_item.get("region", "eastus") or "eastus").strip().lower()
        region = re.sub(r"[^a-z0-9-]", "", raw_region) or "eastus"

        try:
            style_deg = float(cfg_item.get("style_degree", 1.0) or 1.0)
        except (TypeError, ValueError):
            style_deg = 1.0
        try:
            pitch_val = int(cfg_item.get("pitch_pct", 0) or 0)
        except (TypeError, ValueError):
            pitch_val = 0

        ssml = self._build_azure_ssml(
            text=text,
            voice_name=voice_name,
            speed=speed,
            style=str(cfg_item.get("style", "") or ""),
            style_degree=style_deg,
            role=str(cfg_item.get("role", "") or ""),
            pitch_pct=pitch_val,
        )
        url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        headers = {
            "Ocp-Apim-Subscription-Key": clean_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
            "User-Agent": "SilentVoiceTTS",
        }
        resp = self._http_session.post(
            url,
            headers=headers,
            data=ssml.encode("utf-8"),
            proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(),
            timeout=25,
        )
        if resp.status_code != 200:
            raise RuntimeError(
                tr(
                    "tts.err.provider_api",
                    "{provider} помилка ({code}): {msg}",
                    provider="Azure TTS API",
                    code=resp.status_code,
                    msg=resp.text[:160],
                )
            )
        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    @staticmethod
    def fetch_azure_voices(api_key: str, region: str = "eastus") -> List[Dict[str, Any]]:
        """Завантажує список нейронних голосів Azure TTS та їхніх доступних стилів/ролей."""
        key = str(api_key or "").strip().strip("\"'")
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Azure TTS"))
        clean_region = re.sub(r"[^a-z0-9-]", "", str(region or "eastus").strip().lower()) or "eastus"
        url = f"https://{clean_region}.tts.speech.microsoft.com/cognitiveservices/voices/list"
        headers = {"Ocp-Apim-Subscription-Key": key}
        resp = (tm_ns() or sys.modules[__name__]).requests.get(
            url,
            headers=headers,
            proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(),
            timeout=20,
        )
        if resp.status_code != 200:
            raise RuntimeError(
                tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Azure TTS API", code=resp.status_code, msg=resp.text[:160])
            )
        raw = resp.json()
        if not isinstance(raw, list):
            return []

        voices: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for v in raw:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("ShortName", "")).strip()
            if not vid or vid in seen:
                continue
            loc = str(v.get("Locale", "")).strip()
            styles = [str(s).strip() for s in (v.get("StyleList") or []) if str(s).strip()]
            roles = [str(r).strip() for r in (v.get("RolePlayList") or []) if str(r).strip()]
            if not is_azure_supported_for_lang(loc) and not styles and not roles:
                continue
            seen.add(vid)
            short_lang = loc.split("-")[0].lower() if "-" in loc else loc.lower()
            g_raw = str(v.get("Gender", "")).strip().lower()
            gender: Optional[str] = "female" if g_raw == "female" else ("male" if g_raw == "male" else None)
            local_name = str(v.get("LocalName") or v.get("DisplayName") or vid).strip()
            badge = " ✨" if (styles or roles) else ""
            voices.append({
                "id": vid,
                "name": f"{local_name} ({loc}){badge}",
                "gender": gender,
                "lang": short_lang,
                "lang_code": loc,
                "styles": styles,
                "roles": roles,
            })

        voices.sort(
            key=lambda x: (
                0 if (x.get("styles") or x.get("roles")) else 1,
                str(x.get("lang", "")),
                str(x.get("name", "")),
            )
        )
        return voices


    def _synth_deepgram(
        self,
        text: str,
        voice_id: str,
        api_key: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        clean_key = re.sub(r"^(token|bearer)\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not clean_key:
            raise RuntimeError(
                tr("tts.err.enter_key_online", "Введіть API ключ у блоці {provider} (вкладка «Онлайн-голоси»).", provider="Deepgram Aura-2")
            )
        model_id = str(voice_id or "").strip() or ONLINE_PROVIDERS["deepgram"]["voices"][0]["id"]
        url = "https://api.deepgram.com/v1/speak"
        headers = {
            "Authorization": f"Token {clean_key}",
            "Content-Type": "application/json",
        }
        params = {
            "model": model_id,
            "encoding": "linear16",
            "container": "wav",
            "sample_rate": "24000",
        }
        resp = self._http_session.post(
            url,
            headers=headers,
            params=params,
            json={"text": text},
            proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(),
            timeout=25,
        )
        if resp.status_code != 200:
            err_detail = resp.text[:160]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict):
                    err_detail = str(err_json.get("err_msg") or err_json.get("message") or err_detail)[:160]
            except Exception:
                pass
            raise RuntimeError(
                tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Deepgram API", code=resp.status_code, msg=err_detail)
            )
        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        if abs(speed - 1.0) > 0.02:
            data = _fx_speed_and_pitch_array(data, int(sr), speed_rate=speed)
        return data, int(sr)


    @staticmethod
    def fetch_deepgram_voices(api_key: str) -> List[Dict[str, Any]]:
        """Перевіряє API-ключ Deepgram та завантажує доступні голоси Aura-2."""
        key = re.sub(r"^(token|bearer)\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Deepgram"))
        headers = {"Authorization": f"Token {key}"}
        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()

        # /v1/models публічний, тому спочатку перевіряємо валідність ключа на /v1/projects
        # (200 — повний доступ, 403 — валідний ключ із обмеженими правами на TTS; 401 — невірний ключ).
        check_resp = (tm_ns() or sys.modules[__name__]).requests.get(
            "https://api.deepgram.com/v1/projects",
            headers=headers,
            proxies=proxies,
            timeout=15,
        )
        if check_resp.status_code == 401:
            raise RuntimeError(
                tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Deepgram API", code=401, msg=check_resp.text[:160])
            )
        if check_resp.status_code not in (200, 403):
            raise RuntimeError(
                tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Deepgram API", code=check_resp.status_code, msg=check_resp.text[:160])
            )

        voices: List[Dict[str, Any]] = []
        seen: set[str] = set()
        try:
            m_resp = (tm_ns() or sys.modules[__name__]).requests.get(
                "https://api.deepgram.com/v1/models",
                headers=headers,
                proxies=proxies,
                timeout=15,
            )
            if m_resp.status_code == 200 and isinstance(m_resp.json(), dict):
                raw_tts = m_resp.json().get("tts") or []
                for m in raw_tts:
                    if not isinstance(m, dict):
                        continue
                    cid = str(m.get("canonical_name") or "").strip()
                    if not cid or cid in seen:
                        continue
                    arch = str(m.get("architecture") or "").strip().lower()
                    if not cid.startswith("aura-"):
                        continue
                    langs = [str(lc).strip() for lc in (m.get("languages") or []) if str(lc).strip()]
                    primary_lc = langs[0] if langs else ""
                    short_lang = primary_lc.split("-")[0].lower() if "-" in primary_lc else primary_lc.lower()
                    if not short_lang and "-" in cid:
                        short_lang = cid.rsplit("-", 1)[-1].lower()
                    if not is_deepgram_supported_for_lang(short_lang):
                        continue
                    seen.add(cid)
                    meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
                    tags = [str(t).lower() for t in (meta.get("tags") or [])]
                    gender: Optional[str] = None
                    if any(t in ("feminine", "female", "woman", "girl") for t in tags):
                        gender = "female"
                    elif any(t in ("masculine", "male", "man", "boy") for t in tags):
                        gender = "male"
                    raw_name = str(m.get("name") or cid).strip()
                    pretty_name = raw_name.title() if raw_name.islower() else raw_name
                    is_v2 = cid.startswith("aura-2-") or "aura-2" in arch
                    tier = "Aura-2" if is_v2 else "Aura"
                    lc_label = primary_lc or short_lang
                    voices.append({
                        "id": cid,
                        "name": f"{pretty_name} ({lc_label}, {tier})",
                        "gender": gender,
                        "lang": short_lang,
                        "lang_code": lc_label,
                        "_v2": 0 if is_v2 else 1,
                    })
        except Exception:
            pass

        if not voices:
            return [dict(v) for v in ONLINE_PROVIDERS["deepgram"]["voices"]]

        voices.sort(key=lambda x: (x.get("_v2", 1), str(x.get("lang", "")), str(x.get("name", ""))))
        for v in voices:
            v.pop("_v2", None)
        return voices


    def _synth_polly(
        self,
        text: str,
        voice_id: str,
        api_key: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        cfg_item = item or {}
        access_key = str(api_key or "").strip().strip("\"'")
        secret_key = str(cfg_item.get("secret_key", "") or "").strip().strip("\"'")
        if not access_key or not secret_key:
            raise RuntimeError(
                tr(
                    "polly.err.enter_keys",
                    "Введіть Access Key ID та Secret Access Key у блоці Amazon Polly (вкладка «Онлайн-голоси»).",
                )
            )
        raw_region = str(cfg_item.get("region", "us-east-1") or "us-east-1").strip().lower()
        region = re.sub(r"[^a-z0-9-]", "", raw_region) or "us-east-1"
        vid = str(voice_id or "").strip() or "Joanna"

        pref_engine = str(cfg_item.get("polly_engine", "auto") or "auto").strip().lower()
        voice_engines: List[str] = []
        for pool in (cfg_item.get("custom_voices") or [], ONLINE_PROVIDERS["polly"]["voices"]):
            for v in pool:
                if isinstance(v, dict) and str(v.get("id", "")) == vid:
                    voice_engines = [str(e).lower() for e in (v.get("engines") or []) if str(e).strip()]
                    break
            if voice_engines:
                break

        if pref_engine and pref_engine != "auto":
            engine = pref_engine
        else:
            engine = "standard"
            for candidate in ("neural", "generative", "long-form", "standard"):
                if candidate in voice_engines:
                    engine = candidate
                    break
            else:
                if not voice_engines:
                    engine = "neural"

        host = f"polly.{region}.amazonaws.com"
        uri = "/v1/speech"
        url = f"https://{host}{uri}"
        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()

        def _post_polly(eng_name: str) -> requests.Response:
            payload: Dict[str, Any] = {
                "Text": text,
                "TextType": "text",
                "VoiceId": vid,
                "OutputFormat": "ogg_vorbis",
                "Engine": eng_name,
            }
            body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers, _ = _aws_sigv4_headers(
                method="POST",
                host=host,
                canonical_uri=uri,
                query_params=None,
                body_bytes=body_bytes,
                access_key=access_key,
                secret_key=secret_key,
                region=region,
                service="polly",
                content_type="application/json",
            )
            return self._http_session.post(url, headers=headers, data=body_bytes, proxies=proxies, timeout=25)

        resp = _post_polly(engine)
        if resp.status_code == 400 and engine != "standard":
            low_body = (resp.text or "").lower()
            if "engine" in low_body or "not support" in low_body or "invalid" in low_body:
                resp = _post_polly("standard")

        if resp.status_code != 200:
            self._raise_polly_http_error(resp)

        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        if abs(speed - 1.0) > 0.02:
            data = _fx_speed_and_pitch_array(data, int(sr), speed_rate=speed)
        return data, int(sr)


    @staticmethod
    def _raise_polly_http_error(resp: Any) -> None:
        err_detail = str(getattr(resp, "text", "") or "")
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                err_detail = str(err_json.get("message") or err_json.get("Message") or err_detail)
        except Exception:
            pass
        low_detail = err_detail.lower()
        code = int(getattr(resp, "status_code", 0) or 0)
        if code == 403 and ("service control policy" in low_detail or "explicit deny" in low_detail):
            raise RuntimeError(
                tr(
                    "polly.err.scp_denied",
                    "Amazon Polly заблоковано політикою вашого AWS-акаунту (Free Plan SCP). Перейдіть в AWS Billing / Settings та переведіть акаунт на Paid Plan (або дочекайтесь активації акаунту).",
                )
            )
        raise RuntimeError(
            tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Amazon Polly", code=code, msg=err_detail[:160])
        )

    @staticmethod
    def fetch_polly_voices(api_key: str, secret_key: str, region: str = "us-east-1") -> List[Dict[str, Any]]:
        """Завантажує список голосів Amazon Polly через AWS SigV4 (DescribeVoices)."""
        ak = str(api_key or "").strip().strip("\"'")
        sk = str(secret_key or "").strip().strip("\"'")
        if not ak or not sk:
            raise RuntimeError(
                tr("polly.err.enter_keys_first", "Спочатку введіть Access Key ID та Secret Access Key Amazon Polly.")
            )
        clean_region = re.sub(r"[^a-z0-9-]", "", str(region or "us-east-1").strip().lower()) or "us-east-1"
        host = f"polly.{clean_region}.amazonaws.com"
        uri = "/v1/voices"
        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()

        voices: List[Dict[str, Any]] = []
        seen: set[str] = set()
        next_token: Optional[str] = None

        for _page in range(10):
            q_params: Dict[str, str] = {"NextToken": next_token} if next_token else {}
            headers, canonical_qs = _aws_sigv4_headers(
                method="GET",
                host=host,
                canonical_uri=uri,
                query_params=q_params,
                body_bytes=b"",
                access_key=ak,
                secret_key=sk,
                region=clean_region,
                service="polly",
            )
            req_url = f"https://{host}{uri}?{canonical_qs}" if canonical_qs else f"https://{host}{uri}"
            resp = (tm_ns() or sys.modules[__name__]).requests.get(req_url, headers=headers, proxies=proxies, timeout=20)
            if resp.status_code != 200:
                OnlineTTSEnginesMixin._raise_polly_http_error(resp)
            payload = resp.json() if resp.content else {}
            if not isinstance(payload, dict):
                break
            for v in payload.get("Voices") or []:
                if not isinstance(v, dict):
                    continue
                vid = str(v.get("Id", "")).strip()
                if not vid or vid in seen:
                    continue
                loc = str(v.get("LanguageCode", "")).strip()
                short_lang = _polly_short_lang(loc)
                if not is_polly_supported_for_lang(short_lang):
                    continue
                seen.add(vid)
                engines = [str(e).strip().lower() for e in (v.get("SupportedEngines") or []) if str(e).strip()]
                if not engines:
                    engines = ["standard"]
                g_raw = str(v.get("Gender", "")).strip().lower()
                gender: Optional[str] = "female" if g_raw == "female" else ("male" if g_raw == "male" else None)
                name = str(v.get("Name") or vid).strip()
                if "neural" in engines:
                    tier = "Neural"
                    rank = 0
                elif "generative" in engines:
                    tier = "Generative"
                    rank = 1
                else:
                    tier = "Standard"
                    rank = 2
                voices.append({
                    "id": vid,
                    "name": f"{name} ({loc}, {tier})",
                    "gender": gender,
                    "lang": short_lang,
                    "lang_code": loc,
                    "engines": engines,
                    "_rank": rank,
                })
            next_token = str(payload.get("NextToken") or "").strip() or None
            if not next_token:
                break

        voices.sort(key=lambda x: (x.get("_rank", 2), str(x.get("lang", "")), str(x.get("name", ""))))
        for v in voices:
            v.pop("_rank", None)
        return voices


    def _synth_local_tts_api(
        self,
        text: str,
        voice_id: str,
        api_key: str,
        speed: float,
        item: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, int]:
        cfg_item = item or {}
        api_base, speech_url = _normalize_local_tts_base_url(str(cfg_item.get("base_url", "")))
        model_id = str(cfg_item.get("model", "") or ONLINE_PROVIDERS["local_tts_api"]["default_model"]).strip() or "tts-1"
        custom_v = str(cfg_item.get("custom_voice", "") or "").strip()
        target_voice = custom_v if (not voice_id or voice_id == "__custom__") else str(voice_id).strip()
        if not target_voice:
            target_voice = "alloy"

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        clean_key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"

        payload: Dict[str, Any] = {
            "model": model_id,
            "input": text,
            "voice": target_voice,
            "response_format": "wav",
            "speed": round(max(0.25, min(4.0, float(speed))), 2),
        }
        proxies = {"http": None, "https": None} if _is_loopback_url(api_base) else (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
        try:
            resp = self._http_session.post(
                speech_url,
                headers=headers,
                json=payload,
                proxies=proxies,
                timeout=60,
            )
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(
                tr(
                    "local_tts.err.unreachable",
                    "Не вдалося підключитися до локального TTS-сервера ({url}). Переконайтеся, що сервер запущено.",
                    url=api_base,
                )
            ) from exc

        if resp.status_code != 200:
            err_detail = resp.text[:160]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict):
                    err_obj = err_json.get("error")
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        err_detail = str(err_obj["message"])[:160]
                    elif err_json.get("detail"):
                        err_detail = str(err_json["detail"])[:160]
            except Exception:
                pass
            raise RuntimeError(
                tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Local TTS API", code=resp.status_code, msg=err_detail)
            )

        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1).astype(np.float32)
        return data, int(sr)


    @staticmethod
    def fetch_local_tts_api_catalog(base_url: str, api_key: str = "") -> Tuple[List[Dict[str, Any]], List[str]]:
        """Перевіряє локальний OpenAI-сумісний TTS-сервер та знаходить голоси й моделі."""
        api_base, _ = _normalize_local_tts_base_url(base_url)
        headers: Dict[str, str] = {}
        clean_key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        proxies = {"http": None, "https": None} if _is_loopback_url(api_base) else (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
        req_mod = (tm_ns() or sys.modules[__name__]).requests

        reachable = False
        auth_error_code: Optional[int] = None
        voices: List[Dict[str, Any]] = []
        seen_v: set[str] = set()
        models: List[str] = []

        def _parse_voice_entries(raw_payload: Any) -> None:
            entries: List[Any] = []
            if isinstance(raw_payload, list):
                entries = raw_payload
            elif isinstance(raw_payload, dict):
                for key_name in ("voices", "data", "items"):
                    val = raw_payload.get(key_name)
                    if isinstance(val, list):
                        entries = val
                        break
            for entry in entries:
                if isinstance(entry, str):
                    vid = entry.strip()
                    if not vid or vid in seen_v:
                        continue
                    seen_v.add(vid)
                    voices.append({
                        "id": vid,
                        "name": vid,
                        "gender": _guess_kokoro_gender(vid),
                        "lang": "multi",
                    })
                elif isinstance(entry, dict):
                    vid = str(entry.get("id") or entry.get("voice_id") or entry.get("name") or "").strip()
                    if not vid or vid in seen_v:
                        continue
                    seen_v.add(vid)
                    vname = str(entry.get("name") or vid).strip()
                    g_raw = str(entry.get("gender", "")).strip().lower()
                    gender: Optional[str] = (
                        "female" if g_raw == "female" else ("male" if g_raw == "male" else _guess_kokoro_gender(vid))
                    )
                    voices.append({
                        "id": vid,
                        "name": vname,
                        "gender": gender,
                        "lang": "multi",
                    })

        for v_path in ("/audio/voices", "/voices"):
            try:
                v_resp = req_mod.get(f"{api_base}{v_path}", headers=headers, proxies=proxies, timeout=8)
                reachable = True
                if v_resp.status_code in (401, 403):
                    auth_error_code = v_resp.status_code
                    continue
                if v_resp.status_code == 200:
                    try:
                        _parse_voice_entries(v_resp.json())
                    except Exception:
                        pass
                    if voices:
                        break
            except requests.exceptions.RequestException:
                pass

        try:
            m_resp = req_mod.get(f"{api_base}/models", headers=headers, proxies=proxies, timeout=8)
            reachable = True
            if m_resp.status_code in (401, 403):
                auth_error_code = auth_error_code or m_resp.status_code
            elif m_resp.status_code == 200:
                raw_m = m_resp.json()
                m_list = raw_m.get("data") if isinstance(raw_m, dict) else (raw_m if isinstance(raw_m, list) else [])
                if not m_list and isinstance(raw_m, dict) and isinstance(raw_m.get("models"), list):
                    m_list = raw_m["models"]
                for m in m_list or []:
                    mid = str(m.get("id") if isinstance(m, dict) else m).strip()
                    if mid and mid not in models:
                        models.append(mid)
        except requests.exceptions.RequestException:
            pass

        if not reachable:
            raise RuntimeError(
                tr(
                    "local_tts.err.unreachable",
                    "Не вдалося підключитися до локального TTS-сервера ({url}). Переконайтеся, що сервер запущено.",
                    url=api_base,
                )
            )
        if auth_error_code and not voices and not models:
            raise RuntimeError(
                tr(
                    "local_tts.err.auth_required",
                    "Сервер повернув помилку доступу ({code}). Увімкніть «Сервер просить ключ доступу» та введіть ключ.",
                    code=auth_error_code,
                )
            )

        if not voices:
            voices = [dict(v) for v in ONLINE_PROVIDERS["local_tts_api"]["voices"]]
        return voices, models


    @staticmethod
    def fetch_fish_audio_voices(api_key: str, lang: Optional[str] = None) -> List[Dict[str, Any]]:
        """Завантажує власні та популярні голоси з Fish Audio API для обраної мови."""
        key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Fish Audio"))
        target_lang = (lang or str((tm_ns() or sys.modules[__name__]).config.get("app_language", "uk"))).strip().lower() or "uk"
        headers = {"Authorization": f"Bearer {key}"}
        voices: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        for self_only in (True, False):
            params: Dict[str, Any] = {
                "page_size": 15 if self_only else 30,
                "sort_by": "task_count",
            }
            if self_only:
                params["self_only"] = "true"
            else:
                params["language"] = target_lang
            resp = (tm_ns() or sys.modules[__name__]).requests.get("https://api.fish.audio/model", headers=headers, params=params, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=15)
            if resp.status_code != 200:
                if self_only:
                    continue
                raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Fish Audio API", code=resp.status_code, msg=resp.text[:140]))
            data = resp.json()
            items = data.get("items", []) if isinstance(data, dict) else []
            for m in items:
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("_id") or m.get("id") or "").strip()
                title = str(m.get("title") or "").strip()
                if not mid or not title or mid in seen_ids:
                    continue
                seen_ids.add(mid)
                tags_low = " ".join(str(t).lower() for t in (m.get("tags") or []))
                gender: Optional[str] = None
                if "female" in tags_low or "woman" in tags_low or "girl" in tags_low:
                    gender = "female"
                elif "male" in tags_low or "man" in tags_low or "boy" in tags_low:
                    gender = "male"
                m_langs = [str(l).lower() for l in (m.get("languages") or []) if l]
                v_lang = "multi" if (self_only or not m_langs) else (target_lang if target_lang in m_langs else m_langs[0])
                prefix = "★ " if self_only else ""
                lang_badge = f" [{','.join(m_langs[:2])}]" if m_langs else ""
                is_primary_lang = (not self_only and len(m_langs) > 0 and m_langs[0] == target_lang)
                is_pure_lang = (not self_only and m_langs == [target_lang])
                voices.append({
                    "id": mid,
                    "name": f"{prefix}{title}{lang_badge}",
                    "gender": gender,
                    "lang": v_lang,
                    "languages": m_langs,
                    "_sort_rank": 0 if self_only else (1 if is_pure_lang else (2 if is_primary_lang else 3)),
                })
        voices.sort(key=lambda x: x.get("_sort_rank", 3))
        for v in voices:
            v.pop("_sort_rank", None)
        return voices


    @staticmethod
    def fetch_google_cloud_voices(api_key: str) -> List[Dict[str, Any]]:
        """Завантажує список доступних голосів і моделей з Google Cloud Text-to-Speech API."""
        key = api_key.strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Google Cloud TTS"))
        url = "https://texttospeech.googleapis.com/v1/voices"
        resp = (tm_ns() or sys.modules[__name__]).requests.get(url, params={"key": key}, proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(), timeout=15)
        if resp.status_code != 200:
            err_detail = resp.text[:180]
            try:
                err_json = resp.json()
                if isinstance(err_json, dict) and isinstance(err_json.get("error"), dict):
                    err_detail = str(err_json["error"].get("message", err_detail))[:180]
            except Exception:
                pass
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Google Cloud TTS API", code=resp.status_code, msg=err_detail))

        raw_list = resp.json().get("voices", []) if isinstance(resp.json(), dict) else []
        voices: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _classify_model(vid: str) -> Tuple[str, bool]:
            low = vid.lower()
            if "chirp3-hd" in low:
                return "Chirp 3: HD", True
            if "chirp-hd" in low or "-chirp-" in low:
                return "Chirp HD", False
            if "neural2" in low:
                return "Neural2", False
            if "studio" in low:
                return "Studio", False
            if "journey" in low:
                return "Journey", False
            if "polyglot" in low:
                return "Polyglot", False
            if "news" in low:
                return "News", False
            if "casual" in low:
                return "Casual", False
            if "wavenet" in low:
                return "WaveNet", True
            if "standard" in low:
                return "Standard", True
            return "Other", False

        for v in raw_list:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("name", "")).strip()
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)

            lang_codes = v.get("languageCodes") or []
            primary_lc = str(lang_codes[0]) if lang_codes else ("-".join(vid.split("-")[:2]) if "-" in vid else "multi")
            short_lang = primary_lc.split("-")[0].lower() if "-" in primary_lc else primary_lc.lower()

            ssml_g = str(v.get("ssmlGender", "")).upper()
            gender: Optional[str] = "female" if ssml_g == "FEMALE" else ("male" if ssml_g == "MALE" else None)

            model_name, is_free = classify_google_voice_model(vid)
            short_label = vid
            prefix = f"{primary_lc}-"
            if vid.startswith(prefix):
                short_label = vid[len(prefix):]
            badge = "" if is_free else " 💎"
            display_name = f"{short_label} ({model_name}, {primary_lc}){badge}"

            voices.append({
                "id": vid,
                "name": display_name,
                "gender": gender,
                "lang": short_lang,
                "lang_code": primary_lc,
                "model": model_name,
                "is_free": is_free,
            })

        voices.sort(key=lambda x: (0 if x.get("is_free") else 1, str(x.get("model", "")), str(x.get("name", ""))))
        return voices


    @staticmethod
    def fetch_elevenlabs_voices(api_key: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Завантажує доступні голоси та TTS-моделі з ElevenLabs API."""
        key = api_key.strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="ElevenLabs"))
        headers = {"xi-api-key": key}
        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()

        resp = (tm_ns() or sys.modules[__name__]).requests.get("https://api.elevenlabs.io/v1/voices", headers=headers, proxies=proxies, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="ElevenLabs API", code=resp.status_code, msg=resp.text[:160]))
        raw_voices = resp.json().get("voices", []) if isinstance(resp.json(), dict) else []

        voices: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for v in raw_voices:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("voice_id", "")).strip()
            if not vid or vid in seen:
                continue
            seen.add(vid)
            name = str(v.get("name", vid)).strip()
            labels = v.get("labels") if isinstance(v.get("labels"), dict) else {}
            g_raw = str(labels.get("gender", "")).strip().lower()
            gender: Optional[str] = "female" if g_raw == "female" else ("male" if g_raw == "male" else None)
            category = str(v.get("category", "")).strip()
            disp = f"{name} [{category}]" if category else name
            voices.append({
                "id": vid,
                "name": disp,
                "gender": gender,
                "lang": "multi",
            })

        models: List[str] = []
        try:
            m_resp = (tm_ns() or sys.modules[__name__]).requests.get("https://api.elevenlabs.io/v1/models", headers=headers, proxies=proxies, timeout=12)
            if m_resp.status_code == 200 and isinstance(m_resp.json(), list):
                for m in m_resp.json():
                    if isinstance(m, dict) and m.get("can_do_text_to_speech", True):
                        mid = str(m.get("model_id", "")).strip()
                        if mid and mid not in models:
                            models.append(mid)
        except Exception:
            pass
        if not models:
            models = ["eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_multilingual_v2"]
        elif "eleven_flash_v2_5" in models:
            models.remove("eleven_flash_v2_5")
            models.insert(0, "eleven_flash_v2_5")
        return voices, models


    @staticmethod
    def fetch_openai_voices(api_key: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Перевіряє ключ OpenAI та отримує доступні TTS-моделі і голоси."""
        key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="OpenAI"))
        headers = {"Authorization": f"Bearer {key}"}
        resp = (tm_ns() or sys.modules[__name__]).requests.get(
            "https://api.openai.com/v1/models",
            headers=headers,
            proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(),
            timeout=15,
        )
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="OpenAI API", code=resp.status_code, msg=resp.text[:160]))

        data = resp.json().get("data", []) if isinstance(resp.json(), dict) else []
        models = [
            str(m.get("id", "")).strip()
            for m in data
            if isinstance(m, dict) and "tts" in str(m.get("id", "")).lower()
        ]
        models = sorted(set(models)) or ["tts-1", "tts-1-hd", "gpt-4o-mini-tts"]

        voices: List[Dict[str, Any]] = [
            {"id": "nova", "name": "Nova (OpenAI)", "gender": "female", "lang": "multi"},
            {"id": "shimmer", "name": "Shimmer (OpenAI)", "gender": "female", "lang": "multi"},
            {"id": "coral", "name": "Coral (OpenAI)", "gender": "female", "lang": "multi"},
            {"id": "sage", "name": "Sage (OpenAI)", "gender": "female", "lang": "multi"},
            {"id": "alloy", "name": "Alloy (OpenAI)", "gender": "male", "lang": "multi"},
            {"id": "onyx", "name": "Onyx (OpenAI)", "gender": "male", "lang": "multi"},
            {"id": "echo", "name": "Echo (OpenAI)", "gender": "male", "lang": "multi"},
            {"id": "ash", "name": "Ash (OpenAI)", "gender": "male", "lang": "multi"},
            {"id": "ballad", "name": "Ballad (OpenAI)", "gender": "male", "lang": "multi"},
            {"id": "fable", "name": "Fable (OpenAI)", "gender": None, "lang": "multi"},
            {"id": "verse", "name": "Verse (OpenAI)", "gender": None, "lang": "multi"},
        ]
        return voices, models


    @staticmethod
    def _group_edge_voices_by_lang(voices_raw: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        """Групує сирий список голосів Edge-TTS за кодом мови (uk, ru, en, ...)."""
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for v in voices_raw or []:
            if not isinstance(v, dict):
                continue
            loc = str(v.get("Locale", "")).strip()
            l_code = loc.split("-")[0].lower() if loc else ""
            if not l_code:
                continue
            short_name = str(v.get("ShortName", "")).strip()
            if not short_name:
                continue
            gender_raw = str(v.get("Gender", "")).strip().lower()
            gender = "female" if gender_raw == "female" else ("male" if gender_raw == "male" else None)
            display = short_name.split("-")[-1].replace("Neural", "").strip() or short_name
            grouped.setdefault(l_code, []).append({
                "id": short_name,
                "name": f"{display} ({loc} Neural)",
                "gender": gender,
                "lang": l_code,
            })
        return grouped


    @staticmethod
    def _fetch_edge_voices_via_requests(proxies: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        """Резервне завантаження списку голосів Edge-TTS через requests (стійкіше на Windows при WinError 64)."""
        from edge_tts.constants import SEC_MS_GEC_VERSION, VOICE_HEADERS, VOICE_LIST
        from edge_tts.drm import DRM

        for attempt in range(2):
            url = (
                f"{VOICE_LIST}&Sec-MS-GEC={DRM.generate_sec_ms_gec()}"
                f"&Sec-MS-GEC-Version={SEC_MS_GEC_VERSION}"
            )
            resp = (tm_ns() or sys.modules[__name__]).requests.get(
                url,
                headers=DRM.headers_with_muid(VOICE_HEADERS),
                proxies=proxies,
                timeout=(8.0, 15.0),
            )
            if resp.status_code == 403 and attempt == 0:
                server_date = resp.headers.get("Date")
                parsed = DRM.parse_rfc2616_date(server_date) if server_date else None
                if parsed is not None:
                    DRM.adj_clock_skew_seconds(parsed - DRM.get_unix_timestamp())
                    continue
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                raise RuntimeError("Invalid Edge-TTS voices response format")
            return data
        raise RuntimeError("Edge-TTS HTTP 403")


    @staticmethod
    def _fetch_edge_tts_voices_raw() -> List[Dict[str, Any]]:
        """Завантажує сирий список голосів Edge-TTS із підтримкою проксі, ретраїв та fallback через requests."""
        try:
            import edge_tts
        except ImportError:
            raise RuntimeError(tr("tts.err.edge_lib_missing", "Бібліотека edge-tts ще не встановлена."))

        import aiohttp

        async def _list() -> List[Dict[str, Any]]:
            last_exc: Optional[BaseException] = None
            for attempt in range(2):
                connector, http_proxy = get_edge_tts_proxy_config()
                if attempt > 0 and connector is None and http_proxy is None:
                    connector = aiohttp.TCPConnector(family=socket.AF_INET, force_close=True)
                try:
                    return await edge_tts.list_voices(connector=connector, proxy=http_proxy)
                except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                    last_exc = exc
                    if attempt >= 1:
                        raise
                    await asyncio.sleep(0.35)
            if last_exc is not None:
                raise last_exc
            return []

        aiohttp_err: Optional[Exception] = None
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(
            lambda lp, ctx: None if isinstance(ctx.get("exception"), ConnectionResetError) else lp.default_exception_handler(ctx)
        )
        try:
            return loop.run_until_complete(_list())
        except Exception as exc:
            aiohttp_err = exc
        finally:
            loop.close()

        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
        if proxies is None:
            custom_px = str((tm_ns() or sys.modules[__name__]).config.get("custom_proxy_url", "") or "").strip()
            if custom_px:
                proxies = tm_ns().TTSEngineManager._format_proxy_dict(custom_px)

        try:
            return OnlineTTSEnginesMixin._fetch_edge_voices_via_requests(proxies=proxies)
        except Exception as req_exc:
            raw_msg = str(aiohttp_err or req_exc)
            clean_msg = re.sub(r"\s*ssl:<[^>]+>", "", raw_msg).strip()
            raise RuntimeError(clean_msg) from (aiohttp_err or req_exc)


    @staticmethod
    def fetch_edge_tts_voices() -> List[Dict[str, Any]]:
        """Завантажує повний список голосів Microsoft Edge-TTS для всіх мов."""
        raw = OnlineTTSEnginesMixin._fetch_edge_tts_voices_raw()
        try:
            grouped = OnlineTTSEnginesMixin._group_edge_voices_by_lang(raw)
            if grouped:
                (tm_ns() or sys.modules[__name__]).DATA_DIR.mkdir(parents=True, exist_ok=True)
                ((tm_ns() or sys.modules[__name__]).DATA_DIR / "edge_voices_cache.json").write_text(
                    json.dumps(grouped, ensure_ascii=False), encoding="utf-8"
                )
        except Exception:
            pass

        voices: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for v in raw:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("ShortName", "")).strip()
            if not vid or vid in seen:
                continue
            seen.add(vid)
            locale = str(v.get("Locale", "")).strip()
            short_lang = locale.split("-")[0].lower() if "-" in locale else locale.lower()
            g_raw = str(v.get("Gender", "")).strip().lower()
            gender: Optional[str] = "female" if g_raw == "female" else ("male" if g_raw == "male" else None)
            short_name = vid.split("-")[-1].replace("Neural", "") if "-" in vid else vid
            voices.append({
                "id": vid,
                "name": f"{short_name} ({locale})",
                "gender": gender,
                "lang": short_lang,
                "lang_code": locale,
            })
        voices.sort(key=lambda x: (str(x.get("lang", "")), str(x.get("name", ""))))
        return voices


    @staticmethod
    def fetch_gemini_tts_voices(api_key: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Перевіряє ключ Google AI Studio та знаходить доступні Gemini TTS моделі."""
        key = str(api_key or "").strip().strip("\"'")
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Google AI Studio"))
        resp = (tm_ns() or sys.modules[__name__]).requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key},
            proxies=(tm_ns() or sys.modules[__name__]).get_active_api_proxies(),
            timeout=15,
        )
        if resp.status_code != 200:
            raise RuntimeError(tr("tts.err.provider_api", "{provider} помилка ({code}): {msg}", provider="Google AI Studio API", code=resp.status_code, msg=resp.text[:160]))

        raw_models = resp.json().get("models", []) if isinstance(resp.json(), dict) else []
        models: List[str] = []
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("name", "")).replace("models/", "").strip()
            if mid and "tts" in mid.lower() and mid not in models:
                models.append(mid)
        if not models:
            models = [
                "gemini-3.8-flash-lite-tts",
                "gemini-3.8-flash-tts",
                "gemini-3.1-flash-tts-preview",
                "gemini-2.5-pro-preview-tts",
                "gemini-2.5-flash-preview-tts",
            ]
        else:
            models.reverse()
        return list(ONLINE_PROVIDERS["gemini_tts"]["voices"]), models


    @classmethod
    def fetch_provider_catalog(
        cls,
        provider: str,
        api_key: str = "",
        region: str = "eastus",
        secret_key: str = "",
        base_url: str = "",
    ) -> Dict[str, Any]:
        """Універсальний пошук доступних голосів і моделей для будь-якого онлайн-провайдера."""
        prov = str(provider or "").strip().lower()
        if prov == "google":
            return {"voices": cls.fetch_google_cloud_voices(api_key), "models": []}
        if prov == "elevenlabs":
            voices, models = cls.fetch_elevenlabs_voices(api_key)
            return {"voices": voices, "models": models}
        if prov == "openai":
            voices, models = cls.fetch_openai_voices(api_key)
            return {"voices": voices, "models": models}
        if prov == "gemini_tts":
            voices, models = cls.fetch_gemini_tts_voices(api_key)
            return {"voices": voices, "models": models}
        if prov == "fish_audio":
            return {
                "voices": cls.fetch_fish_audio_voices(api_key),
                "models": list(FISH_AUDIO_API_MODELS),
            }
        if prov == "azure":
            return {"voices": cls.fetch_azure_voices(api_key, region=region), "models": []}
        if prov == "deepgram":
            return {"voices": cls.fetch_deepgram_voices(api_key), "models": []}
        if prov == "polly":
            return {"voices": cls.fetch_polly_voices(api_key, secret_key=secret_key, region=region or "us-east-1"), "models": []}
        if prov == "local_tts_api":
            voices, models = cls.fetch_local_tts_api_catalog(base_url=base_url, api_key=api_key)
            return {"voices": voices, "models": models}
        if prov == "edge":
            return {"voices": cls.fetch_edge_tts_voices(), "models": []}
        raise RuntimeError(tr("tts.err.provider_no_api_fetch", "Провайдер {provider} не підтримує пошук через API.", provider=prov))
