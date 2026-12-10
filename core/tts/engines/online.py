"""core/tts/engines/online.py — Міксин хмарних TTS-провайдерів та завантаження каталогів голосів."""

from __future__ import annotations

import base64
from collections import deque
import gc
import gzip
import importlib
import inspect
import io
import ipaddress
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

asyncio = lazy_module("asyncio")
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
from core.tts.dsp import _fx_speed_and_pitch_array
from core.tts.specs import (
    AZURE_REGIONS,
    DEEPGRAM_SUPPORTED_LANGS,
    FISH_AUDIO_API_MODELS,
    ONLINE_PROVIDERS,
    check_google_quota,
    classify_google_voice_model,
    is_azure_supported_for_lang,
    is_deepgram_supported_for_lang,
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
            from core.edge_updater import activate_local_edge_tts_override

            activate_local_edge_tts_override()
        except Exception:
            pass
        try:
            import edge_tts
        except ImportError:
            raise RuntimeError(tr("tts.err.edge_not_installed_near", "Бібліотека edge-tts не встановлена. Натисніть «Встановити» біля Microsoft Edge-TTS у вкладці «Онлайн-голоси»."))
        from core.telegram_silero import SynthesisCancelledError

        if not voice_name:
            voice_name = ONLINE_PROVIDERS["edge"]["voices"][0]["id"]
        voice_name = str(voice_name).split("::", 1)[0].strip()
        if voice_name == "ru-RU-DariyaNeural":
            voice_name = "ru-RU-SvetlanaNeural"

        pct = int(round((speed - 1.0) * 100))
        rate_str = f"{pct:+d}%"

        comm_kwargs: Dict[str, Any] = {"rate": rate_str}
        try:
            sig_params = inspect.signature(edge_tts.Communicate.__init__).parameters
            accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
            for opt_key, opt_val in (
                ("connect_timeout", 8),
                ("receive_timeout", 15),
                ("max_retries", 2),
                ("retry_delay", 0.75),
            ):
                if accepts_kwargs or opt_key in sig_params:
                    comm_kwargs[opt_key] = opt_val
        except (TypeError, ValueError):
            pass

        async def _fetch() -> bytes:
            import aiohttp

            def _is_retryable_edge_exc(exc: BaseException) -> bool:
                if isinstance(exc, (aiohttp.ClientError, OSError, TimeoutError)):
                    return True
                cls_name = type(exc).__name__
                if cls_name in ("ConnectionClosedBeforeAudio", "NoAudioReceived", "IncompleteAudio", "WebSocketError"):
                    return True
                low_msg = str(exc).lower()
                return any(
                    m in low_msg
                    for m in ("closed the connection before sending any audio", "close code 1006", "no audio was received")
                )

            last_exc: Optional[BaseException] = None
            for attempt in range(2):
                if getattr(self, "_cancel_batch", False):
                    raise SynthesisCancelledError("Edge-TTS cancelled")
                buf = bytearray()
                connector, http_proxy = get_edge_tts_proxy_config()
                owned_connector = connector
                # Без проксі примусово використовуємо IPv4 (AF_INET) і чистий сокет без keep-alive:
                # на dual-stack Windows IPv6/залишені сокети Edge-TTS часто підвисають на 10-15 с і дають 1006.
                if connector is None and http_proxy is None:
                    owned_connector = aiohttp.TCPConnector(family=socket.AF_INET, force_close=True)
                    connector = owned_connector
                try:
                    comm = edge_tts.Communicate(
                        text,
                        voice_name,
                        connector=connector,
                        proxy=http_proxy,
                        **comm_kwargs,
                    )
                    async for chunk in comm.stream():
                        if getattr(self, "_cancel_batch", False):
                            raise SynthesisCancelledError("Edge-TTS cancelled")
                        if chunk["type"] == "audio":
                            buf.extend(chunk["data"])
                    return bytes(buf)
                except Exception as exc:
                    if isinstance(exc, SynthesisCancelledError) or not _is_retryable_edge_exc(exc):
                        raise
                    last_exc = exc
                    if getattr(self, "_cancel_batch", False) or buf or attempt >= 1:
                        raise
                    await asyncio.sleep(0.6)
                finally:
                    if owned_connector is not None and hasattr(owned_connector, "close"):
                        try:
                            res = owned_connector.close()
                            if inspect.isawaitable(res):
                                await res
                        except Exception:
                            pass
            if last_exc is not None:
                raise last_exc
            return b""

        loop = asyncio.new_event_loop()
        loop.set_exception_handler(
            lambda lp, ctx: None if isinstance(ctx.get("exception"), ConnectionResetError) else lp.default_exception_handler(ctx)
        )
        try:
            audio_bytes = loop.run_until_complete(_fetch())
        except Exception as exc:
            if isinstance(exc, SynthesisCancelledError):
                raise
            cls_name = type(exc).__name__
            low_msg = str(exc).lower()
            if cls_name in ("ConnectionClosedBeforeAudio", "NoAudioReceived", "IncompleteAudio") or any(
                m in low_msg
                for m in ("closed the connection before sending any audio", "close code 1006", "no audio was received")
            ):
                try:
                    from core.edge_updater import schedule_edge_tts_auto_update

                    schedule_edge_tts_auto_update(force=True, only_if_used=False)
                except Exception:
                    pass
                raise RuntimeError(
                    tr(
                        "tts.err.edge_closed_no_audio",
                        "Microsoft Edge-TTS розірвав з'єднання і не надіслав аудіо для голосу {voice}. Сервер Microsoft зараз перевантажений або тимчасово обмежує цей голос.",
                        voice=voice_name,
                    )
                ) from exc
            raise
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
        from xml.sax.saxutils import escape as _xml_escape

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
        """Завантажує власні голоси та курований/рейтинговий пул Fish Audio API для обраної мови."""
        key = re.sub(r"^bearer\s+", "", str(api_key or "").strip().strip("\"'"), flags=re.IGNORECASE).strip()
        if not key:
            raise RuntimeError(tr("tts.err.enter_key_first", "Спочатку введіть API ключ {provider}.", provider="Fish Audio"))
        raw_lang = (lang or str((tm_ns() or sys.modules[__name__]).config.get("app_language", "uk"))).strip().lower().replace("_", "-")
        short_lang = raw_lang.split("-", 1)[0] if "-" in raw_lang else raw_lang
        target_lang = "uk" if short_lang == "ua" else (short_lang or "uk")

        req_mod = (tm_ns() or sys.modules[__name__]).requests
        proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
        headers = {"Authorization": f"Bearer {key}"}
        voices: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _detect_gender(m_obj: Dict[str, Any], default_gender: Optional[str] = None) -> Optional[str]:
            tags_low = " ".join(str(t).lower() for t in (m_obj.get("tags") or []))
            if "female" in tags_low or "woman" in tags_low or "girl" in tags_low:
                return "female"
            if "male" in tags_low or "man" in tags_low or "boy" in tags_low:
                return "male"
            return default_gender

        # 1. Власні / клоновані голоси акаунту користувача
        self_resp = req_mod.get(
            "https://api.fish.audio/model",
            headers=headers,
            params={"self": "true", "sort_by": "created_at", "page_size": 20},
            proxies=proxies,
            timeout=15,
        )
        if self_resp.status_code in (401, 403):
            raise RuntimeError(
                tr(
                    "tts.err.provider_api",
                    "{provider} помилка ({code}): {msg}",
                    provider="Fish Audio API",
                    code=self_resp.status_code,
                    msg=self_resp.text[:140],
                )
            )
        if self_resp.status_code == 200:
            self_data = self_resp.json()
            for m in (self_data.get("items", []) if isinstance(self_data, dict) else []):
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("_id") or m.get("id") or "").strip()
                title = str(m.get("title") or "").strip()
                if not mid or not title or mid in seen_ids:
                    continue
                seen_ids.add(mid)
                m_langs = [str(l).lower() for l in (m.get("languages") or []) if l]
                lang_badge = f" [{','.join(m_langs[:2])}]" if m_langs else ""
                voices.append({
                    "id": mid,
                    "name": f"★ {title}{lang_badge}",
                    "gender": _detect_gender(m),
                    "lang": "multi",
                    "languages": m_langs,
                })

        # 2. Якщо для мови є курований пул відібраних голосів — повертаємо його (без сміття з топу)
        curated = [
            dict(v)
            for v in ONLINE_PROVIDERS.get("fish_audio", {}).get("voices", [])
            if str(v.get("lang", "")).strip().lower() == target_lang and str(v.get("id", "")).strip() not in seen_ids
        ]
        if curated:
            voices.extend(curated)
            return voices

        # 3. Для інших мов Fish Audio беремо 10 чоловічих + 10 жіночих за рейтингом score
        fetched_public: List[Dict[str, Any]] = []
        seen_public: set[str] = set()
        for gender_tag in ("male", "female"):
            resp = req_mod.get(
                "https://api.fish.audio/model",
                headers=headers,
                params={
                    "language": target_lang,
                    "tag": gender_tag,
                    "sort_by": "score",
                    "page_size": 10,
                },
                proxies=proxies,
                timeout=15,
            )
            if resp.status_code != 200:
                raise RuntimeError(
                    tr(
                        "tts.err.provider_api",
                        "{provider} помилка ({code}): {msg}",
                        provider="Fish Audio API",
                        code=resp.status_code,
                        msg=resp.text[:140],
                    )
                )
            data = resp.json()
            for m in (data.get("items", []) if isinstance(data, dict) else []):
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("_id") or m.get("id") or "").strip()
                title = str(m.get("title") or "").strip()
                if not mid or not title or mid in seen_ids or mid in seen_public:
                    continue
                seen_public.add(mid)
                m_langs = [str(l).lower() for l in (m.get("languages") or []) if l]
                v_lang = "multi" if not m_langs else (target_lang if target_lang in m_langs else m_langs[0])
                lang_badge = f" [{','.join(m_langs[:2])}]" if m_langs else ""
                is_primary_lang = len(m_langs) > 0 and m_langs[0] == target_lang
                is_pure_lang = m_langs == [target_lang]
                fetched_public.append({
                    "id": mid,
                    "name": f"{title}{lang_badge}",
                    "gender": _detect_gender(m, gender_tag),
                    "lang": v_lang,
                    "languages": m_langs,
                    "_sort_rank": 0 if is_pure_lang else (1 if is_primary_lang else 2),
                })

        non_spam = [v for v in fetched_public if len(v.get("languages") or []) <= 4]
        public_pool = non_spam if non_spam else fetched_public
        public_pool.sort(key=lambda x: x.get("_sort_rank", 2))
        for v in public_pool:
            v.pop("_sort_rank", None)
        voices.extend(public_pool)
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
            from core.edge_updater import activate_local_edge_tts_override

            activate_local_edge_tts_override()
        except Exception:
            pass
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
        if prov == "local_tts_api":
            voices, models = cls.fetch_local_tts_api_catalog(base_url=base_url, api_key=api_key)
            return {"voices": voices, "models": models}
        if prov == "edge":
            return {"voices": cls.fetch_edge_tts_voices(), "models": []}
        raise RuntimeError(tr("tts.err.provider_no_api_fetch", "Провайдер {provider} не підтримує пошук через API.", provider=prov))
