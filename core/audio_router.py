"""
core/audio_router.py — Маршрутизація звуку через sounddevice (PortAudio):
- Одночасний вивід у 2 канали: Віртуальний мікрофон (VB-Cable для Discord/ігор) + Навушники (моніторинг для себе)
- Очищення країв аудіо (DC offset, Hann fade-in/fade-out, анти-кліпінг лімітер)
- Тихий звуковий відгук (тільки в навушники) при активації/відправці набору в грі
- Перевірка наявності VB-Cable та встановлення в 1 клік
"""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import queue
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple, Union

from core.config import DATA_DIR, config
from core.i18n import tr
from core.lazy_import import lazy_module
from core.win_api import shell32

if TYPE_CHECKING:
    from core.vban import VbanPlayback

_vban = lazy_module("core.vban")
np = lazy_module("numpy")
sd = lazy_module("sounddevice")
sf = lazy_module("soundfile")


def clean_audio_edges(
    samples: np.ndarray,
    sr: int,
    fade_in_ms: float = 6.0,
    fade_out_ms: float = 12.0,
    pad_tail_ms: float = 55.0,
) -> np.ndarray:
    """
    Розумне очищення країв аудіо (умовне зняття DC offset + адаптивний Hann fade-in/fade-out
    лише за потреби + короткий нульовий хвіст для чистого спорожнення буфера PortAudio),
    що прибирає клацання без «з'їдання» перших приголосних.
    """
    if samples is None or len(samples) == 0:
        return np.zeros(0, dtype=np.float32)

    x = np.asarray(samples, dtype=np.float32)
    if x.ndim == 2:
        if x.shape[1] == 0:
            return np.zeros(0, dtype=np.float32)
        if x.shape[1] == 1:
            x = x[:, 0].copy()
        elif x.shape[1] == 2:
            x = x.copy()
        else:
            x = np.mean(x, axis=1, dtype=np.float32)
    elif x.ndim > 2:
        x = np.mean(x.reshape(len(x), -1), axis=1, dtype=np.float32)
    else:
        x = x.copy()

    # 1. Умовне зняття DC offset (лише коли постійне зміщення реально відчутне, щоб не викривляти асиметричну мову)
    if x.ndim == 2:
        dc = np.mean(x, axis=0, keepdims=True)
        peak = np.max(np.abs(x), axis=0, keepdims=True)
        dc_mask = (np.abs(dc) > 0.005) & (np.abs(dc) > peak * 0.02)
        x -= np.where(dc_mask, dc, 0.0).astype(np.float32)
    else:
        dc_val = float(np.mean(x))
        peak_val = float(np.max(np.abs(x)))
        if abs(dc_val) > 0.005 and abs(dc_val) > peak_val * 0.02:
            x -= dc_val

    # 2. Адаптивний Hann fade-in: повний fade при різкому стрибку на старті, мікро-fade 2 мс якщо старт уже плавний
    head_slice = x[: min(8, len(x))]
    start_jump = float(np.max(np.abs(head_slice))) > 0.015
    eff_fade_in_ms = float(fade_in_ms) if start_jump else min(float(fade_in_ms), 2.0)
    n_in = min(int(sr * eff_fade_in_ms / 1000.0), len(x) // 4)
    if n_in > 0:
        hann_in = (0.5 * (1.0 - np.cos(np.pi * np.arange(n_in, dtype=np.float32) / float(n_in)))).astype(np.float32)
        if x.ndim == 2:
            x[:n_in] *= hann_in[:, None]
        else:
            x[:n_in] *= hann_in

    # 3. Адаптивний Hann fade-out: повний fade при обриві на кінці, короткий 3 мс якщо кінець уже тихий
    tail_slice = x[max(0, len(x) - 8) :]
    end_jump = float(np.max(np.abs(tail_slice))) > 0.015
    eff_fade_out_ms = float(fade_out_ms) if end_jump else min(float(fade_out_ms), 3.0)
    n_out = min(int(sr * eff_fade_out_ms / 1000.0), len(x) // 4)
    if n_out > 0:
        hann_out = (0.5 * (1.0 + np.cos(np.pi * np.arange(n_out, dtype=np.float32) / float(n_out)))).astype(np.float32)
        if x.ndim == 2:
            x[-n_out:] *= hann_out[:, None]
        else:
            x[-n_out:] *= hann_out

    # 4. Короткий нульовий хвіст для чистого спорожнення буфера PortAudio
    n_pad = int(sr * pad_tail_ms / 1000.0)
    if n_pad > 0:
        pad = np.zeros((n_pad, x.shape[1]), dtype=np.float32) if x.ndim == 2 else np.zeros(n_pad, dtype=np.float32)
        x = np.concatenate([x, pad], axis=0)

    return x


def apply_volume_and_limiter(samples: np.ndarray, volume_percent: int) -> np.ndarray:
    """Масштабує гучність (0..200%) із м'яким tanh-лімітером проти перевантаження."""
    if len(samples) == 0:
        return samples
    scale = max(0.0, float(volume_percent) / 100.0)
    if scale <= 0.0:
        return np.zeros_like(samples)
    if abs(scale - 1.0) < 1e-4:
        return np.clip(samples, -1.0, 1.0)

    scaled = samples * scale
    peak = float(np.max(np.abs(scaled)))
    if peak > 0.82:
        threshold = 0.82
        mask = np.abs(scaled) > threshold
        if np.any(mask):
            excess = np.abs(scaled[mask]) - threshold
            compressed = threshold + 0.17 * np.tanh(excess / 0.30)
            scaled[mask] = np.sign(scaled[mask]) * compressed
    return np.clip(scaled, -1.0, 1.0).astype(np.float32)


_SOUND_MAPPER_TOKENS: Tuple[str, ...] = (
    "sound mapper",
    "soundmapper",
    "переназначение звуков",
    "засіб зіставлення звуку",
    "перепризначення звуков",
    "asignador de sonido",
    "mappeur de sons",
    "mapowanie dźwięku",
)

_PRIMARY_SOUND_DRIVER_TOKENS: Tuple[str, ...] = (
    "primary sound",
    "первичный звуковой драйвер",
    "первичный драйвер записи",
    "основний звуковий драйвер",
    "первинний звуковий драйвер",
    "основний драйвер запису",
    "primärer soundtreiber",
    "primärer soundaufnahmetreiber",
    "controlador primario de sonido",
    "controlador primario de captura",
    "périphérique audio principal",
    "pilote de capture audio principal",
    "podstawowy sterownik dźwięku",
    "główny sterownik dźwięku",
    "podstawowy sterownik przechwytywania",
)


def _is_sound_mapper_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    return bool(low) and any(tok in low for tok in _SOUND_MAPPER_TOKENS)


def _is_virtual_default_device_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    if not low:
        return True
    return any(tok in low for tok in _SOUND_MAPPER_TOKENS) or any(tok in low for tok in _PRIMARY_SOUND_DRIVER_TOKENS)


def get_output_devices() -> List[Dict[str, object]]:
    """
    Повертає чистий список пристроїв виводу звуку без дублікатів між драйверами.
    Пріоритетно використовуються індекси MME (найстабільніший API у фонових потоках Windows),
    повні необрізані назви підтягуються з WASAPI / DirectSound, а якщо пристрій (наприклад,
    Bluetooth-навушники) доступний лише у WASAPI — він також потрапляє до списку.
    """
    result: List[Dict[str, object]] = []
    seen_mme_raw: set = set()
    seen_full_low: set = set()
    seen_prefix31: set = set()
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()

        # Карта повних назв із Windows WASAPI та Windows DirectSound (де назви не обрізані до 31 символу)
        exact_full_map: Dict[str, str] = {}
        prefix31_map: Dict[str, str] = {}
        prefix26_map: Dict[str, str] = {}
        wasapi_outputs: List[Tuple[int, str, int]] = []
        for api_target in ("Windows WASAPI", "Windows DirectSound"):
            for idx, dev in enumerate(devices):
                if int(dev.get("max_output_channels", 0)) <= 0:
                    continue
                h_idx = int(dev.get("hostapi", -1))
                h_name = hostapis[h_idx]["name"] if 0 <= h_idx < len(hostapis) else ""
                if h_name != api_target:
                    continue
                full_name = str(dev.get("name", "")).strip()
                low_full = full_name.lower()
                if _is_virtual_default_device_name(full_name):
                    continue
                exact_full_map.setdefault(low_full, full_name)
                prefix31_map.setdefault(low_full[:31], full_name)
                prefix26_map.setdefault(low_full[:26], full_name)
                if api_target == "Windows WASAPI":
                    wasapi_outputs.append((idx, full_name, int(dev.get("default_samplerate", 48000) or 48000)))

        # 1. Основний список формуємо за індексами MME (найстабільніший API у робочих потоках Windows)
        for idx, dev in enumerate(devices):
            if int(dev.get("max_output_channels", 0)) <= 0:
                continue
            h_idx = int(dev.get("hostapi", -1))
            h_name = hostapis[h_idx]["name"] if 0 <= h_idx < len(hostapis) else ""
            if h_name != "MME":
                continue
            raw_name = str(dev.get("name", "")).strip()
            low_raw = raw_name.lower()
            if _is_virtual_default_device_name(raw_name):
                continue
            if low_raw in seen_mme_raw:
                continue
            seen_mme_raw.add(low_raw)
            display_name = (
                exact_full_map.get(low_raw)
                or prefix31_map.get(low_raw[:31])
                or (prefix26_map.get(low_raw[:26]) if len(low_raw) >= 28 else None)
                or raw_name
            )
            seen_full_low.add(display_name.lower())
            seen_prefix31.add(display_name.lower()[:31])
            seen_prefix31.add(low_raw[:31])
            result.append({
                "index": idx,
                "name": display_name,
                "hostapi": h_name,
                "default_samplerate": int(dev.get("default_samplerate", 44100)),
            })

        # 2. Якщо пристрій є у Windows WASAPI (наприклад, щойно підключені Bluetooth/USB-навушники),
        # але його немає в MME — додаємо його, щоб навушники ніколи не зникали зі списку.
        for idx, full_name, sr_val in wasapi_outputs:
            low_full = full_name.lower()
            if low_full in seen_full_low or low_full[:31] in seen_prefix31:
                continue
            seen_full_low.add(low_full)
            seen_prefix31.add(low_full[:31])
            result.append({
                "index": idx,
                "name": full_name,
                "hostapi": "Windows WASAPI",
                "default_samplerate": sr_val,
            })
    except Exception as exc:
        print(f"[AudioRouter] get_output_devices error: {exc}")
    return result


def get_input_devices() -> List[Dict[str, object]]:
    """
    Повертає список фізичних мікрофонів (пристроїв вводу) без дублікатів між драйверами
    та без VB-Cable, щоб уникнути зациклення звуку.
    """
    result: List[Dict[str, object]] = []
    seen_names: set = set()
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()

        full_names_map: Dict[str, str] = {}
        for api_target in ("Windows WASAPI", "Windows DirectSound"):
            for dev in devices:
                if int(dev.get("max_input_channels", 0)) <= 0:
                    continue
                h_idx = int(dev.get("hostapi", -1))
                h_name = hostapis[h_idx]["name"] if 0 <= h_idx < len(hostapis) else ""
                if h_name != api_target:
                    continue
                full_name = str(dev.get("name", "")).strip()
                if not _is_virtual_default_device_name(full_name):
                    prefix = full_name[:26].lower()
                    if prefix not in full_names_map:
                        full_names_map[prefix] = full_name

        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            h_idx = int(dev.get("hostapi", -1))
            h_name = hostapis[h_idx]["name"] if 0 <= h_idx < len(hostapis) else ""
            if h_name != "MME":
                continue
            raw_name = str(dev.get("name", "")).strip()
            low_raw = raw_name.lower()
            if (
                _is_virtual_default_device_name(raw_name)
                or "cable" in low_raw
                or "vb-audio" in low_raw
            ):
                continue
            norm_key = raw_name[:26].lower()
            if norm_key in seen_names:
                continue
            seen_names.add(norm_key)
            display_name = full_names_map.get(norm_key, raw_name)
            if "cable" in display_name.lower() or "vb-audio" in display_name.lower():
                continue
            result.append({
                "index": idx,
                "name": display_name,
                "hostapi": h_name,
                "default_samplerate": int(dev.get("default_samplerate", 44100)),
            })
    except Exception as exc:
        print(f"[AudioRouter] get_input_devices error: {exc}")
    return result


def resolve_input_device_index(device_name: str) -> Optional[int]:
    """Знаходить MME-індекс фізичного мікрофона (або стандартного мікрофона Windows без VB-Cable)."""
    target = (device_name or "").strip().lower()
    mme_inputs = get_input_devices()
    if not mme_inputs:
        return None
    if target:
        for dev in mme_inputs:
            d_name = str(dev["name"]).strip().lower()
            if d_name == target or target in d_name or d_name in target:
                return int(dev["index"])  # type: ignore[arg-type]
    # Якщо обрано "Стандартний мікрофон Windows" або пристрій не знайдено — перевіряємо системний за замовчуванням
    try:
        def_in = sd.query_devices(None, "input")
        def_name = str(def_in.get("name", "")).strip().lower()
        if def_name and "cable" not in def_name and "vb-audio" not in def_name:
            for dev in mme_inputs:
                if str(dev["name"]).strip().lower()[:20] in def_name or def_name[:20] in str(dev["name"]).strip().lower():
                    return int(dev["index"])  # type: ignore[arg-type]
    except Exception:
        pass
    return int(mme_inputs[0]["index"])  # type: ignore[arg-type]


def resolve_output_device_index(device_name: str) -> Optional[int]:
    """Знаходить MME-індекс пристрою sounddevice за назвою (спочатку точний збіг, потім частковий)."""
    if not device_name or not device_name.strip() or device_name.strip() == "__off__":
        return None
    target = device_name.strip().lower()
    try:
        # Спочатку шукаємо серед очищеного списку MME-пристроїв із повними іменами
        mme_devices = get_output_devices()
        for dev in mme_devices:
            if str(dev["name"]).strip().lower() == target:
                return int(dev["index"])
        if "cable input" in target:
            for dev in mme_devices:
                d_name = str(dev["name"]).strip().lower()
                if "cable input" in d_name:
                    return int(dev["index"])
        prefix_len = 24
        for dev in mme_devices:
            d_name = str(dev["name"]).strip().lower()
            if target.startswith(d_name[:prefix_len]) or d_name.startswith(target[:prefix_len]):
                return int(dev["index"])
    except Exception as exc:
        print(f"[AudioRouter] resolve_output_device_index error: {exc}")
    return None


_VIRTUAL_ENHANCER_TOKENS = (
    "fxsound",
    "voicemeeter",
    "virtual",
    "sonar",
    "krisp",
    "broadcast",
    "wave link",
    "steam streaming",
    "oculus",
    "enhancer",
)


def _is_cable_device_name(name: str) -> bool:
    low = str(name or "").lower()
    return "cable" in low or "vb-audio" in low


def _is_virtual_enhancer_name(name: str) -> bool:
    low = str(name or "").lower()
    return any(tok in low for tok in _VIRTUAL_ENHANCER_TOKENS)


_CORE_AUDIO_COM_LOCK = threading.Lock()
_CORE_AUDIO_COM: Optional[Dict[str, Any]] = None


def _get_core_audio_com() -> Dict[str, Any]:
    """Ліниво кешує ctypes-структури та WINFUNCTYPE-прототипи COM/WinMM, щоб уникати GC-навантаження у циклі відтворення."""
    global _CORE_AUDIO_COM
    if _CORE_AUDIO_COM is not None:
        return _CORE_AUDIO_COM
    with _CORE_AUDIO_COM_LOCK:
        if _CORE_AUDIO_COM is not None:
            return _CORE_AUDIO_COM
        import uuid

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

            def __init__(self, text: str = "") -> None:
                if not text:
                    super().__init__()
                    return
                u = uuid.UUID(text)
                super().__init__(
                    u.time_low,
                    u.time_mid,
                    u.time_hi_version,
                    (ctypes.c_ubyte * 8)(*u.bytes[8:]),
                )

        class _PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]

        class _PROPVARIANT(ctypes.Structure):
            _fields_ = [
                ("vt", ctypes.c_ushort),
                ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort),
                ("val", ctypes.c_void_p),
                ("pad", ctypes.c_void_p),
            ]

        class _WAVEOUTCAPSW(ctypes.Structure):
            _fields_ = [
                ("wMid", wintypes.WORD),
                ("wPid", wintypes.WORD),
                ("vDriverVersion", wintypes.UINT),
                ("szPname", wintypes.WCHAR * 32),
                ("dwFormats", wintypes.DWORD),
                ("wChannels", wintypes.WORD),
                ("wReserved1", wintypes.WORD),
                ("dwSupport", wintypes.DWORD),
            ]

        _CORE_AUDIO_COM = {
            "GUID": _GUID,
            "PROPERTYKEY": _PROPERTYKEY,
            "PROPVARIANT": _PROPVARIANT,
            "WAVEOUTCAPSW": _WAVEOUTCAPSW,
            "clsid_enum": _GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
            "iid_enum": _GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}"),
            "pk_friendly_name": _PROPERTYKEY(_GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14),
            "release_fn": ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p),
            "get_default_fn": ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            ),
            "enum_endpoints_fn": ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
            ),
            "get_count_fn": ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)),
            "get_item_fn": ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
            ),
            "open_store_fn": ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
            ),
            "get_val_fn": ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)
            ),
        }
        return _CORE_AUDIO_COM


_PTR_SIZE = ctypes.sizeof(ctypes.c_void_p)


def _com_vtbl(ptr: ctypes.c_void_p, idx: int, fn_type: Any) -> Any:
    addr = int(ptr.value or 0)
    vptr = ctypes.c_size_t.from_address(addr).value
    fn_addr = ctypes.c_size_t.from_address(vptr + idx * _PTR_SIZE).value
    return fn_type(fn_addr)


def _com_release(ptr: Optional[ctypes.c_void_p], com: Dict[str, Any]) -> None:
    if ptr and ptr.value:
        _com_vtbl(ptr, 2, com["release_fn"])(ptr)


def _read_mmdevice_friendly_name(dev_ptr: ctypes.c_void_p, ole32: Any, com: Dict[str, Any]) -> str:
    store_ptr = ctypes.c_void_p()
    pv = com["PROPVARIANT"]()
    try:
        open_store = _com_vtbl(dev_ptr, 4, com["open_store_fn"])
        if open_store(dev_ptr, 0, ctypes.byref(store_ptr)) != 0 or not store_ptr.value:
            return ""
        get_val = _com_vtbl(store_ptr, 5, com["get_val_fn"])
        if get_val(store_ptr, ctypes.byref(com["pk_friendly_name"]), ctypes.byref(pv)) == 0 and pv.vt == 31 and pv.val:
            return str(ctypes.wstring_at(pv.val) or "").strip()
    finally:
        try:
            ole32.PropVariantClear(ctypes.byref(pv))
        except Exception:
            pass
        _com_release(store_ptr, com)
    return ""


def _get_core_audio_default_output_names() -> Dict[str, str]:
    """Query live Windows Core Audio defaults (eConsole, eMultimedia, eCommunications)."""
    result: Dict[str, str] = {}
    if not hasattr(ctypes, "windll"):
        return result
    try:
        com = _get_core_audio_com()
        ole32 = ctypes.windll.ole32
        hr_init = ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        should_uninit = hr_init in (0, 1)
        enum_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(com["clsid_enum"]),
                None,
                1,
                ctypes.byref(com["iid_enum"]),
                ctypes.byref(enum_ptr),
            )
            if hr != 0 or not enum_ptr.value:
                return result

            get_default = _com_vtbl(enum_ptr, 4, com["get_default_fn"])
            for key, role in (("console", 0), ("multimedia", 1), ("communications", 2)):
                dev_ptr = ctypes.c_void_p()
                try:
                    if get_default(enum_ptr, 0, role, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
                        continue
                    name = _read_mmdevice_friendly_name(dev_ptr, ole32, com)
                    if name:
                        result[key] = name
                finally:
                    _com_release(dev_ptr, com)
        finally:
            _com_release(enum_ptr, com)
            if should_uninit:
                ole32.CoUninitialize()
    except Exception:
        pass
    return result


def _get_windows_preferred_output_name() -> str:
    """Повертає актуальну назву пристрою виводу Windows за замовчуванням через WinMM."""
    if not hasattr(ctypes, "windll"):
        return ""
    try:
        com = _get_core_audio_com()
        winmm = ctypes.windll.winmm
        dev_id = wintypes.UINT(0)
        flags = wintypes.UINT(0)
        # DRVM_MAPPER_PREFERRED_GET = 0x2015
        res = winmm.waveOutMessage(wintypes.HANDLE(-1), 0x2015, ctypes.byref(dev_id), ctypes.byref(flags))
        if res != 0:
            return ""
        num_devs = winmm.waveOutGetNumDevs()
        if dev_id.value >= num_devs:
            return ""

        caps = com["WAVEOUTCAPSW"]()
        if winmm.waveOutGetDevCapsW(dev_id.value, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            return str(caps.szPname or "").strip()
    except Exception:
        pass
    return ""


def _get_sound_mapper_output_index() -> Optional[int]:
    """Повертає MME-індекс 'Microsoft Sound Mapper - Output', який маршрутизує у поточний дефолт Windows."""
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()
        for idx, dev in enumerate(devices):
            if int(dev.get("max_output_channels", 0)) <= 0:
                continue
            h_idx = int(dev.get("hostapi", -1))
            h_name = hostapis[h_idx]["name"] if 0 <= h_idx < len(hostapis) else ""
            if h_name == "MME" and _is_sound_mapper_name(str(dev.get("name", ""))):
                return idx
    except Exception:
        pass
    return None


_PA_REFRESH_LOCK = threading.Lock()
_LAST_CORE_AUDIO_SNAPSHOT: Optional[Tuple[str, str, str]] = None
_LAST_ACTIVE_CORE_AUDIO_OUTPUTS: Optional[Tuple[str, ...]] = None


def get_configured_audio_output_format() -> str:
    """Повертає налаштований формат виводу звуку ('auto' або 'int32')."""
    raw = str(config.get("audio_output_format", "auto") or "auto").strip().lower()
    return "int32" if raw in ("int32", "i32") else "auto"


def _describe_device_for_log(device_idx: Optional[int]) -> str:
    if device_idx is None:
        return "None (default)"
    try:
        info = sd.query_devices(device_idx, "output")
        name = str(info.get("name", "") or "").strip()
        return f"{device_idx} ({name!r})" if name else str(device_idx)
    except Exception:
        return str(device_idx)


def get_core_audio_active_device_names(data_flow: int = 0) -> Tuple[str, ...]:
    """
    Повертає актуальний відсортований кортеж назв активних пристроїв Windows Core Audio
    без перезавантаження PortAudio (data_flow: 0 = eRender/вивід, 1 = eCapture/мікрофони).
    """
    if not hasattr(ctypes, "windll"):
        return ()
    names: List[str] = []
    try:
        com = _get_core_audio_com()
        ole32 = ctypes.windll.ole32
        hr_init = ole32.CoInitializeEx(None, 2)
        should_uninit = hr_init in (0, 1)
        enum_ptr = ctypes.c_void_p()
        col_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(com["clsid_enum"]),
                None,
                1,
                ctypes.byref(com["iid_enum"]),
                ctypes.byref(enum_ptr),
            )
            if hr != 0 or not enum_ptr.value:
                return ()
            enum_endpoints = _com_vtbl(enum_ptr, 3, com["enum_endpoints_fn"])
            # DEVICE_STATE_ACTIVE = 1
            if enum_endpoints(enum_ptr, int(data_flow), 1, ctypes.byref(col_ptr)) != 0 or not col_ptr.value:
                return ()
            count = ctypes.c_uint32(0)
            get_count = _com_vtbl(col_ptr, 3, com["get_count_fn"])
            if get_count(col_ptr, ctypes.byref(count)) != 0:
                return ()
            get_item = _com_vtbl(col_ptr, 4, com["get_item_fn"])
            for i in range(int(count.value)):
                dev_ptr = ctypes.c_void_p()
                try:
                    if get_item(col_ptr, i, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
                        continue
                    name = _read_mmdevice_friendly_name(dev_ptr, ole32, com)
                    if name:
                        names.append(name)
                finally:
                    _com_release(dev_ptr, com)
        finally:
            _com_release(col_ptr, com)
            _com_release(enum_ptr, com)
            if should_uninit:
                ole32.CoUninitialize()
    except Exception:
        return ()
    return tuple(sorted(set(names), key=str.lower))


def get_core_audio_active_output_names() -> Tuple[str, ...]:
    """Повертає актуальний список активних пристроїв виводу Windows Core Audio (eRender)."""
    return get_core_audio_active_device_names(0)


def get_core_audio_active_all_device_names() -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """Повертає пару (пристрої_виводу, мікрофони) з Windows Core Audio для автооновлення списків."""
    return (
        get_core_audio_active_device_names(0),
        get_core_audio_active_device_names(1),
    )


def ensure_portaudio_synced_with_windows() -> bool:
    """
    Порівнює живий список активних пристроїв Windows Core Audio з останнім відомим станом
    і перезавантажує PortAudio ЛИШЕ тоді, коли пристрої реально змінилися (підключили або
    відключили навушники/Bluetooth). Повертає True, якщо PortAudio було оновлено.
    """
    global _LAST_ACTIVE_CORE_AUDIO_OUTPUTS
    live_outputs = get_core_audio_active_output_names()
    if not live_outputs:
        return False
    prev = _LAST_ACTIVE_CORE_AUDIO_OUTPUTS
    if prev is None:
        _LAST_ACTIVE_CORE_AUDIO_OUTPUTS = live_outputs
        # Якщо вже при першій перевірці в PortAudio бракує реального активного пристрою Windows — синхронізуємось
        missing_any = any(
            not _is_cable_device_name(name) and resolve_output_device_index(name) is None
            for name in live_outputs
        )
        if not missing_any:
            return False
    elif live_outputs == prev:
        return False

    _LAST_ACTIVE_CORE_AUDIO_OUTPUTS = live_outputs
    refreshed = refresh_portaudio_devices()
    if refreshed:
        _log_audio(
            f"[AudioRouter] Змінився список пристроїв Windows ({len(live_outputs)} активних): "
            f"оновлено PortAudio -> {list(live_outputs)}"
        )
    return refreshed


def _log_audio(msg: str) -> None:
    """Безпечний вивід діагностичних логів AudioRouter без UnicodeEncodeError на cp1252-консолях."""
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        try:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(msg.encode(enc, errors="replace").decode(enc, errors="replace"), flush=True)
        except Exception:
            pass
    except Exception:
        pass


def _core_audio_snapshot(core_defaults: Optional[Dict[str, str]] = None) -> Tuple[str, str, str]:
    info = core_defaults if core_defaults is not None else _get_core_audio_default_output_names()
    return (
        str(info.get("console", "")).strip().lower(),
        str(info.get("multimedia", "")).strip().lower(),
        str(info.get("communications", "")).strip().lower(),
    )


def _has_unregistered_real_default_output(core_defaults: Optional[Dict[str, str]] = None) -> bool:
    """Повертає True, якщо Windows вказує на реальний пристрій виводу, якого ще немає в кеші PortAudio."""
    info = core_defaults if core_defaults is not None else _get_core_audio_default_output_names()
    for role in ("console", "multimedia", "communications"):
        cand = str(info.get(role, "")).strip()
        if not cand or _is_cable_device_name(cand) or _is_virtual_enhancer_name(cand):
            continue
        if resolve_output_device_index(cand) is None:
            return True
    return False


def _slice_audio_from_seconds(
    samples: Optional[np.ndarray],
    sr: int,
    offset_sec: float,
    fade_in_ms: float = 6.0,
) -> np.ndarray:
    """Вирізає залишок аудіо з позиції offset_sec із коротким fade-in для безшовного перемикання пристрою."""
    if samples is None or len(samples) == 0 or sr <= 0:
        return np.zeros(0, dtype=np.float32)
    start_idx = max(0, min(len(samples), int(round(max(0.0, offset_sec) * float(sr)))))
    if len(samples) - start_idx <= int(0.05 * float(sr)):
        return np.zeros(0, dtype=np.float32)
    chunk = np.array(samples[start_idx:], dtype=np.float32, copy=True)
    fade_n = min(len(chunk), max(1, int(float(sr) * fade_in_ms / 1000.0)))
    if fade_n > 1:
        ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        if chunk.ndim == 2:
            chunk[:fade_n] *= ramp[:, None]
        else:
            chunk[:fade_n] *= ramp
    return chunk


def refresh_portaudio_devices() -> bool:
    """
    Перезавантажує кеш пристроїв PortAudio, щоб виявити щойно підключені
    навушники, USB-гарнітури чи Bluetooth без перезапуску програми.
    """
    router = globals().get("audio_router")
    if router is not None:
        return bool(router.refresh_devices())
    with _PA_REFRESH_LOCK:
        if hasattr(sd, "_terminate") and hasattr(sd, "_initialize"):
            try:
                sd._terminate()
                sd._initialize()
                return True
            except Exception as exc:
                print(f"[AudioRouter] refresh_portaudio_devices error: {exc}")
    return False


def resolve_default_output_device_index(skip_cable: bool = False, _allow_refresh: bool = True) -> Optional[int]:
    """
    Визначає MME-індекс актуального пристрою виводу Windows за замовчуванням.
    Якщо skip_cable=True і Windows перемкнула за замовчуванням на VB-Cable
    чи віртуальний підсилювач, перевіряє також Communications-пристрій,
    за потреби оновлює кеш PortAudio (після підключення навушників) або
    обирає реальні навушники/динаміки.
    """
    global _LAST_CORE_AUDIO_SNAPSHOT

    core_defaults = _get_core_audio_default_output_names()
    snap = _core_audio_snapshot(core_defaults)
    if _LAST_CORE_AUDIO_SNAPSHOT is not None and snap != _LAST_CORE_AUDIO_SNAPSHOT:
        # Windows змінила системний пристрій виводу — закриваємо старі потоки перед вибором нового
        router = globals().get("audio_router")
        if router is not None:
            router.stop_local()
    _LAST_CORE_AUDIO_SNAPSHOT = snap

    winmm_name = _get_windows_preferred_output_name()
    sd_name = ""
    try:
        def_dev = sd.query_devices(None, "output")
        sd_name = str(def_dev.get("name", "")).strip()
    except Exception:
        sd_name = ""

    if skip_cable:
        candidates = (
            core_defaults.get("console", ""),
            core_defaults.get("multimedia", ""),
            winmm_name,
            sd_name,
            core_defaults.get("communications", ""),
        )
        saw_unmatched_real = False
        for cand in candidates:
            if not cand or _is_cable_device_name(cand) or _is_virtual_enhancer_name(cand):
                continue
            idx = resolve_output_device_index(cand)
            if idx is not None:
                return idx
            saw_unmatched_real = True
        if saw_unmatched_real and _allow_refresh and refresh_portaudio_devices():
            return resolve_default_output_device_index(skip_cable=skip_cable, _allow_refresh=False)
        non_cable = resolve_non_cable_speaker_indices()
        if non_cable:
            return non_cable[0]
        return None

    pref_name = core_defaults.get("console", "") or winmm_name or sd_name
    if pref_name:
        idx = resolve_output_device_index(pref_name)
        if idx is not None:
            return idx
        if _allow_refresh and refresh_portaudio_devices():
            return resolve_default_output_device_index(skip_cable=False, _allow_refresh=False)

    mapper_idx = _get_sound_mapper_output_index()
    if mapper_idx is not None:
        return mapper_idx

    try:
        hostapis = sd.query_hostapis()
        for h in hostapis:
            if h.get("name") == "MME":
                def_idx = int(h.get("default_output_device", -1))
                if def_idx >= 0:
                    return def_idx
    except Exception:
        pass
    return None


def resolve_secondary_output_targets(_allow_refresh: bool = True) -> List[Optional[int]]:
    """Повертає список індексів пристроїв для Каналу 2 (моніторингу) з урахуванням пристрою за замовчуванням."""
    secondary_name = str(config.get("secondary_output_device", "")).strip()
    if secondary_name:
        sec_idx = resolve_output_device_index(secondary_name)
        if sec_idx is not None:
            return [sec_idx]
        if _allow_refresh and refresh_portaudio_devices():
            sec_idx = resolve_output_device_index(secondary_name)
            if sec_idx is not None:
                return [sec_idx]
            return [resolve_default_output_device_index(skip_cable=True, _allow_refresh=False)]
    target = resolve_default_output_device_index(skip_cable=True, _allow_refresh=_allow_refresh)
    return [target]


def resolve_playback_device_indices(
    primary_name: str,
    primary_off: bool,
) -> Tuple[Optional[int], List[Optional[int]]]:
    """
    Узгоджено визначає індекси (primary_idx, secondary_targets) з ОДНОГО й того самого знімка PortAudio:
    1) Спочатку синхронізує PortAudio з живим списком Windows Core Audio (якщо підключили/відключили навушники).
    2) Резолвить secondary_targets (це теж може оновити PortAudio при появі нових навушників).
    3) Лише ПІСЛЯ можливого оновлення PortAudio резолвить primary_idx, щоб Канал 1 ніколи не
       зсунувся на чужий індекс (наприклад, на колонки замість VB-Cable).
    4) Якщо primary_name задано явно (наприклад, VB-Cable), але пристрій не знайдено — НЕ
       підміняє його системними колонками за замовчуванням.
    """
    ensure_portaudio_synced_with_windows()
    secondary_targets = resolve_secondary_output_targets(_allow_refresh=True)

    primary_idx: Optional[int] = None
    if not primary_off:
        target_primary = primary_name or "CABLE Input (VB-Audio Virtual Cable)"
        primary_idx = resolve_output_device_index(target_primary)
        if primary_idx is None and refresh_portaudio_devices():
            primary_idx = resolve_output_device_index(target_primary)
            # Повторно резолвимо secondary_targets із того самого оновленого знімка PortAudio
            secondary_targets = resolve_secondary_output_targets(_allow_refresh=False)

    return primary_idx, secondary_targets


def resolve_non_cable_speaker_indices() -> List[int]:
    """
    Повертає список індексів реальних навушників/динаміків (не VB-Cable).
    Потрібно тоді, коли після встановлення VB-Cable Windows автоматично перемкнула
    системний пристрій за замовчуванням на CABLE In 16ch / CABLE Input, через що
    користувач перестає чути звук у своїх реальних колонках/навушниках.
    """
    scored: List[Tuple[int, int, int]] = []
    for pos, dev in enumerate(get_output_devices()):
        low = str(dev["name"]).lower()
        if _is_cable_device_name(low):
            continue
        # Пріоритет:
        # 0: реальні навушники/гарнітура
        # 1: реальні динаміки (Realtek / вбудовані / USB)
        # 2: монітор / HDMI / цифрові
        # 3: сторонні віртуальні аудіопрограми (FxSound, Voicemeeter, Sonar тощо)
        if _is_virtual_enhancer_name(low):
            rank = 3
        elif any(k in low for k in ("headphone", "headset", "earphone", "навуш", "гарнітур", "наушник", "bluetooth", "airpods")):
            rank = 0
        elif any(k in low for k in ("nvidia", "amd", "hdmi", "displayport", "monitor", "digital", "spdif")):
            rank = 2
        else:
            rank = 1
        scored.append((rank, pos, int(dev["index"])))  # type: ignore[arg-type]
    scored.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in scored]


def check_vbcable_installed() -> Tuple[bool, Optional[str]]:
    """Перевіряє, чи встановлено віртуальний мікрофон VB-Audio Virtual Cable (пріоритет CABLE Input)."""
    devices = get_output_devices()
    for dev in devices:
        name = str(dev["name"])
        if "cable input" in name.lower():
            return True, name
    for dev in devices:
        name = str(dev["name"])
        low = name.lower()
        if "cable" in low or "vb-audio" in low:
            return True, name
    return False, None


def download_and_install_vbcable(progress_cb: Optional[Callable[[int, str], None]] = None) -> Tuple[bool, str]:
    """
    Завантажує офіційний пакет VB-Cable та запускає інсталятор з правами адміністратора.
    """
    vbcable_dir = DATA_DIR / "vbcable"
    vbcable_dir.mkdir(parents=True, exist_ok=True)
    zip_path = vbcable_dir / "VBCABLE_Driver_Pack43.zip"
    url = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip"

    try:
        import urllib.request
        import zipfile

        if progress_cb:
            progress_cb(10, tr("vbcable.downloading", "Завантаження офіційного драйвера VB-Cable..."))

        if not zip_path.exists():
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as resp, open(zip_path, "wb") as out_f:
                total = int(resp.headers.get("Content-Length", 0) or 1_200_000)
                downloaded = 0
                while True:
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        pct = min(75, 10 + int(downloaded * 65 / total))
                        progress_cb(pct, tr("vbcable.downloading_kb", "Завантаження: {kb} КБ...", kb=downloaded // 1024))

        if progress_cb:
            progress_cb(80, tr("vbcable.extracting", "Розпакування архіву драйвера..."))

        with zipfile.ZipFile(zip_path, "r") as zf:
            root = vbcable_dir.resolve()
            for member in zf.infolist():
                dest = (vbcable_dir / member.filename).resolve()
                if dest != root and root not in dest.parents:
                    raise RuntimeError("Invalid file path inside VB-Cable archive.")
            zf.extractall(vbcable_dir)

        installer_exe = vbcable_dir / "VBCABLE_Setup_x64.exe"
        if not installer_exe.exists():
            installer_exe = vbcable_dir / "VBCABLE_Setup.exe"

        if not installer_exe.exists():
            return False, tr("vbcable.exe_missing", "Не знайдено VBCABLE_Setup_x64.exe в архіві.")

        if progress_cb:
            progress_cb(95, tr("vbcable.uac_prompt", "Запуск інсталятора VB-Cable (підтвердіть UAC)..."))

        res = shell32.ShellExecuteW(
            None,
            "runas",
            str(installer_exe),
            "",
            str(vbcable_dir),
            1,
        )
        if int(res) <= 32:
            return False, tr("vbcable.uac_cancelled", "Встановлення скасовано користувачем або заблоковано UAC.")

        if progress_cb:
            progress_cb(100, tr("vbcable.launched_progress", "Інсталятор VB-Cable запущено! Натисніть 'Install Driver' у вікні, що відкрилося."))
        return True, tr("vbcable.launched_ok", "Інсталятор VB-Cable запущено. Після натискання 'Install Driver' список пристроїв оновиться автоматично.")
    except Exception as exc:
        return False, tr("vbcable.error", "Помилка завантаження/встановлення VB-Cable: {err}", err=exc)


def _apply_stream_fade_in(samples: np.ndarray, sr: int, fade_in_ms: float = 12.0) -> np.ndarray:
    """М'який Hann fade-in на початку першого чанка стриму без обрізання хвоста."""
    if samples is None or len(samples) == 0:
        return np.zeros(0, dtype=np.float32)
    x = np.asarray(samples, dtype=np.float32).copy()
    n_in = min(int(sr * fade_in_ms / 1000.0), len(x) // 4)
    if n_in > 0:
        hann_in = (0.5 * (1.0 - np.cos(np.pi * np.arange(n_in, dtype=np.float32) / float(n_in)))).astype(np.float32)
        if x.ndim == 2:
            x[:n_in] *= hann_in[:, None]
        else:
            x[:n_in] *= hann_in
    return x


def _apply_live_gain_block(
    chunk: np.ndarray,
    prev_gain: float,
    target_gain: float,
    out: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Застосовує плавну зміну гучності на аудіоблок (без клацань) + м'який tanh-лімітер."""
    if len(chunk) == 0:
        return chunk
    if prev_gain <= 0.0 and target_gain <= 0.0:
        if out is not None:
            out.fill(0.0)
            return out
        return np.zeros_like(chunk)
    if abs(prev_gain - target_gain) < 1e-4:
        if abs(target_gain - 1.0) < 1e-4:
            return np.clip(chunk, -1.0, 1.0, out=out)
        if out is not None:
            np.multiply(chunk, np.float32(target_gain), out=out)
            scaled = out
        else:
            scaled = chunk * np.float32(target_gain)
    else:
        ramp = np.linspace(prev_gain, target_gain, len(chunk), dtype=np.float32)
        if out is not None:
            np.multiply(chunk, ramp[:, None] if chunk.ndim == 2 else ramp, out=out)
            scaled = out
        else:
            scaled = chunk * (ramp[:, None] if chunk.ndim == 2 else ramp)
    peak = float(np.max(np.abs(scaled)))
    if peak > 0.82:
        threshold = 0.82
        mask = np.abs(scaled) > threshold
        if np.any(mask):
            excess = np.abs(scaled[mask]) - threshold
            compressed = threshold + 0.17 * np.tanh(excess / 0.30)
            scaled[mask] = np.sign(scaled[mask]) * compressed
    return np.clip(scaled, -1.0, 1.0, out=out if out is scaled else None).astype(np.float32, copy=False)


def _read_track_target_gain(trk: Union["_DeviceTrack", "_StreamingDeviceTrack"]) -> float:
    getter = trk.volume_getter
    if getter is None:
        return 1.0
    try:
        return max(0.0, min(2.0, float(getter()) / 100.0))
    except Exception:
        return trk.current_gain


class _DeviceTrack:
    __slots__ = ("audio", "done_event", "cursor", "stopping", "volume_getter", "current_gain")

    def __init__(
        self,
        audio: np.ndarray,
        done_event: threading.Event,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> None:
        self.audio = audio
        self.done_event = done_event
        self.cursor = 0
        self.stopping = False
        self.volume_getter = volume_getter
        self.current_gain = 1.0
        if volume_getter is not None:
            self.current_gain = _read_track_target_gain(self)


class _StreamingDeviceTrack:
    __slots__ = ("chunks", "done_event", "cursor", "played_frames", "eof", "stopping", "volume_getter", "current_gain")

    def __init__(
        self,
        done_event: threading.Event,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> None:
        self.chunks: deque[np.ndarray] = deque()
        self.done_event = done_event
        self.cursor = 0
        self.played_frames = 0
        self.eof = False
        self.stopping = False
        self.volume_getter = volume_getter
        self.current_gain = 1.0
        if volume_getter is not None:
            self.current_gain = _read_track_target_gain(self)


class _LocalTrackHandle:
    """Керування відтворенням одного треку на одному локальному аудіопристрої."""

    def __init__(self, player: "_PersistentDevicePlayer", track: Union[_DeviceTrack, _StreamingDeviceTrack]) -> None:
        self._player = player
        self._track = track

    def stop(self) -> None:
        self._player.stop_track(self._track)

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._track.done_event.wait(timeout=timeout)

    def is_done(self) -> bool:
        return self._track.done_event.is_set()

    def progress_seconds(self) -> float:
        with self._player._lock:
            sr = max(1, int(self._player.samplerate or 48000))
            if isinstance(self._track, _StreamingDeviceTrack):
                return float(self._track.played_frames) / float(sr)
            return float(self._track.cursor) / float(sr)

    def mark_done(self) -> None:
        self._track.done_event.set()


class _StreamingTrackHandle(_LocalTrackHandle):
    """Потоковий трек, у який можна дописувати PCM-чанки на льоту."""

    def __init__(self, player: "_PersistentDevicePlayer", track: _StreamingDeviceTrack) -> None:
        super().__init__(player, track)
        self._stream_track = track

    def append(self, samples: np.ndarray, sr: int) -> None:
        self._player.append_stream(self._stream_track, samples, sr)

    def finish(self) -> None:
        self._player.finish_stream(self._stream_track)


class _HotSwapContext:
    """Стан поточного відтворення для перемикання динаміків/навушників на ходу."""

    __slots__ = (
        "sr",
        "prim_audio",
        "prim_handle",
        "prim_dev_idx",
        "allow_prim_fallback",
        "sec_audio",
        "sec_handles",
        "sec_dev_indices",
        "monitor_only",
        "primary_name",
        "recovery_attempts",
        "prim_vol_getter",
        "sec_vol_getter",
    )

    def __init__(
        self,
        *,
        sr: int,
        prim_audio: Optional[np.ndarray],
        prim_handle: Optional[_LocalTrackHandle],
        prim_dev_idx: Optional[int],
        allow_prim_fallback: bool,
        sec_audio: Optional[np.ndarray],
        sec_handles: List[_LocalTrackHandle],
        sec_dev_indices: List[Optional[int]],
        monitor_only: bool,
        primary_name: str,
        prim_vol_getter: Optional[Callable[[], int]] = None,
        sec_vol_getter: Optional[Callable[[], int]] = None,
    ) -> None:
        self.sr = sr
        self.prim_audio = prim_audio
        self.prim_handle = prim_handle
        self.prim_dev_idx = prim_dev_idx
        self.allow_prim_fallback = allow_prim_fallback
        self.sec_audio = sec_audio
        self.sec_handles = sec_handles
        self.sec_dev_indices = sec_dev_indices
        self.monitor_only = monitor_only
        self.primary_name = primary_name
        self.recovery_attempts = 0
        self.prim_vol_getter = prim_vol_getter
        self.sec_vol_getter = sec_vol_getter


def _resample_audio_fast(arr: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """
    Швидкий ресемплінг 2D-масиву (N, C) без холодної затримки імпорту scipy (~3.8 с):
    - Якщо `scipy.signal` уже завантажено — використовує `resample_poly`.
    - Інакше виконує векторизовану кубічну інтерполяцію Catmull-Rom на чистому NumPy (~1–2 мс).
    """
    n_in = len(arr)
    if src_sr <= 0 or dst_sr <= 0 or src_sr == dst_sr or n_in == 0:
        return arr
    if "scipy.signal" in sys.modules:
        import math
        from scipy.signal import resample_poly

        g = math.gcd(int(src_sr), int(dst_sr))
        return resample_poly(arr, int(dst_sr) // g, int(src_sr) // g, axis=0).astype(np.float32, copy=False)

    n_out = max(1, int(round(n_in * float(dst_sr) / float(src_sr))))
    if n_in < 4:
        pos = np.linspace(0.0, max(0.0, float(n_in - 1)), n_out, dtype=np.float64)
        idx0 = np.floor(pos).astype(np.int64)
        idx1 = np.minimum(idx0 + 1, n_in - 1)
        frac = (pos - idx0).astype(np.float32)
        if arr.ndim > 1:
            frac = frac[:, None]
        return ((1.0 - frac) * arr[idx0] + frac * arr[idx1]).astype(np.float32, copy=False)

    src = arr
    # За відсутності scipy.signal при даунсемплінгу додаємо легкий 3-точковий ФНЧ (0.25/0.5/0.25) проти аліасингу.
    if n_in >= 4 and src_sr > int(round(dst_sr * 1.05)):
        filtered = np.empty_like(arr, dtype=np.float32)
        filtered[0] = arr[0]
        filtered[-1] = arr[-1]
        filtered[1:-1] = (
            np.float32(0.25) * arr[:-2] + np.float32(0.5) * arr[1:-1] + np.float32(0.25) * arr[2:]
        )
        src = filtered

    pos = np.arange(n_out, dtype=np.float64) * (float(src_sr) / float(dst_sr))
    pos = np.minimum(pos, float(n_in - 1))
    i1 = np.floor(pos).astype(np.int64)
    t = (pos - i1).astype(np.float32)
    if src.ndim > 1:
        t = t[:, None]
    i0 = np.maximum(i1 - 1, 0)
    i2 = np.minimum(i1 + 1, n_in - 1)
    i3 = np.minimum(i1 + 2, n_in - 1)
    p0 = src[i0]
    p1 = src[i1]
    p2 = src[i2]
    p3 = src[i3]
    t2 = t * t
    t3 = t2 * t
    out = 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )
    return out.astype(np.float32, copy=False)


def _trim_leading_silence(
    arr: np.ndarray,
    sr: int,
    *,
    threshold: float = 0.008,
    min_trim_ms: float = 35.0,
    pre_roll_ms: float = 15.0,
) -> np.ndarray:
    """Обрізає зайву початкову тишу у прикладах голосів (залишаючи 15 мс запасу перед першим звуком)."""
    if arr is None or len(arr) == 0 or sr <= 0:
        return arr
    amp = np.abs(arr) if arr.ndim == 1 else np.max(np.abs(arr), axis=1)
    nz = np.flatnonzero(amp > threshold)
    if len(nz) == 0:
        return arr
    first_idx = int(nz[0])
    min_trim_samples = int(sr * (min_trim_ms / 1000.0))
    if first_idx <= min_trim_samples:
        return arr
    pre_roll = int(sr * (pre_roll_ms / 1000.0))
    start_idx = max(0, first_idx - pre_roll)
    return arr[start_idx:] if start_idx > 0 else arr


def _resolve_open_candidate_srs(dev_info: Dict[str, Any], preferred_sr: int) -> Tuple[List[int], bool]:
    """
    Визначає пріоритет частот дискретизації для відкриття аудіопотоку.
    Для Windows MME звіряється з парним WASAPI-пристроєм, щоб не відкривати 48 кГц навушники у 44.1 кГц.
    """
    native_sr = int(dev_info.get("default_samplerate", 48000) or 48000)
    dev_name = str(dev_info.get("name", "") or "").strip()
    hostapi_idx = dev_info.get("hostapi")
    is_mme = False
    wasapi_sr = 0

    if isinstance(hostapi_idx, int):
        try:
            hostapis = sd.query_hostapis()
            if 0 <= hostapi_idx < len(hostapis) and "mme" in str(hostapis[hostapi_idx].get("name", "")).lower():
                is_mme = True
                wasapi_api_idx = next(
                    (
                        i
                        for i, h in enumerate(hostapis)
                        if str(h.get("name", "")).strip() == "Windows WASAPI"
                    ),
                    -1,
                )
                if wasapi_api_idx >= 0 and dev_name:
                    low_name = dev_name.lower()
                    for cand in sd.query_devices():
                        if int(cand.get("max_output_channels", 0) or 0) <= 0:
                            continue
                        if int(cand.get("hostapi", -1)) != wasapi_api_idx:
                            continue
                        w_name = str(cand.get("name", "") or "").strip().lower()
                        if w_name == low_name or (len(low_name) >= 26 and w_name.startswith(low_name[:26])):
                            wasapi_sr = int(cand.get("default_samplerate", 0) or 0)
                            break
        except Exception:
            pass

    raw_srs: List[int] = []
    if is_mme:
        if wasapi_sr > 0:
            raw_srs.append(wasapi_sr)
        if preferred_sr in (44100, 48000, 96000):
            raw_srs.append(int(preferred_sr))
        raw_srs.extend((48000, native_sr, 44100, int(preferred_sr)))
    else:
        raw_srs.extend((native_sr, 48000, 44100, int(preferred_sr)))

    candidate_srs: List[int] = []
    for cand_sr in raw_srs:
        if cand_sr > 0 and cand_sr not in candidate_srs:
            candidate_srs.append(cand_sr)
    return candidate_srs, is_mme


class _PersistentDevicePlayer:
    """
    Постійний callback-потік для одного аудіопристрою:
    - Не відкриває й не закриває драйвер на кожному реченні (без пауз і клацань).
    - Працює у стерео (якщо пристрій підтримує >= 2 канали) або моно.
    - Автоматично переходить на int32, якщо пристрій відхиляє float32.
    - Закривається сам після idle_timeout_secs тиші.
    """

    def __init__(self, device_idx: Optional[int], preferred_sr: int, output_format: Optional[str] = None) -> None:
        self.device_idx = device_idx
        self.requested_format = output_format or get_configured_audio_output_format()
        self._lock = threading.Lock()
        self._tracks: List[_DeviceTrack] = []
        self._last_active_at = time.monotonic()
        self._last_callback_at = time.monotonic()
        self._broken = False
        self._closed = False
        self._stream: Optional[sd.OutputStream] = None
        self._mix_buf: Optional[np.ndarray] = None
        self._trk_buf: Optional[np.ndarray] = None
        self._is_mme: bool = False
        self.underflow_count: int = 0
        self.samplerate = 48000
        self.channels = 2
        self.dtype = "float32"
        self._open(preferred_sr)

    def _open(self, preferred_sr: int) -> None:
        dev_info: Dict[str, Any] = {}
        max_out_ch = 2
        dev_name = ""
        try:
            dev_info = dict(sd.query_devices(self.device_idx, "output") or {})
            dev_name = str(dev_info.get("name", "") or "").strip()
            max_out_ch = max(1, int(dev_info.get("max_output_channels", 2) or 2))
        except Exception:
            pass
        candidate_srs, self._is_mme = _resolve_open_candidate_srs(dev_info, int(preferred_sr))

        channel_candidates = (2, 1) if max_out_ch >= 2 else (1,)
        dtype_candidates = ("int32", "float32") if self.requested_format == "int32" else ("float32", "int32")
        last_exc: Optional[Exception] = None
        for ch in channel_candidates:
            for target_sr in candidate_srs:
                for dt in dtype_candidates:
                    try:
                        self.samplerate = target_sr
                        self.channels = ch
                        self.dtype = dt
                        stream_kwargs: Dict[str, Any] = {
                            "samplerate": target_sr,
                            "channels": ch,
                            "dtype": dt,
                            "device": self.device_idx,
                            "callback": self._callback,
                        }
                        if self._is_mme:
                            stream_kwargs["blocksize"] = 2048
                            stream_kwargs["latency"] = 0.35
                        stream = sd.OutputStream(**stream_kwargs)
                        stream.start()
                        self._stream = stream
                        now = time.monotonic()
                        self._last_active_at = now
                        self._last_callback_at = now
                        _log_audio(
                            f"[AudioRouter] Відкрито потік: idx={self.device_idx} ({dev_name or 'default'}) "
                            f"sr={target_sr} ch={ch} dtype={dt} fmt={self.requested_format}"
                        )
                        return
                    except Exception as exc:
                        last_exc = exc
        _log_audio(
            f"[AudioRouter] Не вдалося відкрити потік idx={self.device_idx} ({dev_name or 'default'}): {last_exc}"
        )
        raise RuntimeError(f"Cannot open audio device {self.device_idx}: {last_exc}")

    def _ensure_mix_buf(self, frames: int) -> np.ndarray:
        buf = getattr(self, "_mix_buf", None)
        if buf is None or buf.shape[0] < frames or buf.shape[1] != self.channels:
            buf = np.zeros((max(frames, 2048), self.channels), dtype=np.float32)
            self._mix_buf = buf
        view = buf[:frames]
        view.fill(0.0)
        return view

    def _ensure_trk_buf(self, frames: int) -> np.ndarray:
        buf = getattr(self, "_trk_buf", None)
        if buf is None or buf.shape[0] < frames or buf.shape[1] != self.channels:
            buf = np.zeros((max(frames, 2048), self.channels), dtype=np.float32)
            self._trk_buf = buf
        view = buf[:frames]
        view.fill(0.0)
        return view

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status) -> None:
        self._last_callback_at = time.monotonic()
        if status and getattr(status, "output_underflow", False):
            self.underflow_count = int(getattr(self, "underflow_count", 0)) + 1
        completed: List[threading.Event] = []
        with self._lock:
            if not self._tracks:
                outdata.fill(0)
                return
            self._last_active_at = self._last_callback_at
            mix = self._ensure_mix_buf(frames)
            remaining_tracks: List[Union[_DeviceTrack, _StreamingDeviceTrack]] = []
            for trk in self._tracks:
                target_gain = _read_track_target_gain(trk)
                if isinstance(trk, _StreamingDeviceTrack):
                    if trk.stopping:
                        if trk.chunks:
                            head = trk.chunks[0]
                            rem = len(head) - trk.cursor
                            fade_n = min(frames, max(0, rem), 64)
                            if fade_n > 0:
                                chunk = head[trk.cursor : trk.cursor + fade_n]
                                scratch = self._ensure_trk_buf(fade_n)
                                mix[:fade_n] += _apply_live_gain_block(chunk, trk.current_gain, 0.0, out=scratch)
                        trk.current_gain = 0.0
                        trk.chunks.clear()
                        completed.append(trk.done_event)
                        continue
                    written = 0
                    trk_buf = self._ensure_trk_buf(frames) if trk.volume_getter is not None else None
                    while written < frames and trk.chunks:
                        head = trk.chunks[0]
                        rem = len(head) - trk.cursor
                        if rem <= 0:
                            trk.chunks.popleft()
                            trk.cursor = 0
                            continue
                        take = min(frames - written, rem)
                        seg = head[trk.cursor : trk.cursor + take]
                        if trk_buf is not None:
                            trk_buf[written : written + take] = seg
                        else:
                            mix[written : written + take] += seg
                        trk.cursor += take
                        trk.played_frames += take
                        written += take
                        if trk.cursor >= len(head):
                            trk.chunks.popleft()
                            trk.cursor = 0
                    if trk_buf is not None and written > 0:
                        mix[:written] += _apply_live_gain_block(
                            trk_buf[:written], trk.current_gain, target_gain, out=trk_buf[:written]
                        )
                        trk.current_gain = target_gain
                    elif trk.volume_getter is not None:
                        trk.current_gain = target_gain
                    if not trk.chunks and trk.eof:
                        completed.append(trk.done_event)
                    else:
                        remaining_tracks.append(trk)
                    continue

                rem = len(trk.audio) - trk.cursor
                if rem <= 0:
                    completed.append(trk.done_event)
                    continue
                if trk.stopping:
                    fade_n = min(frames, rem, 64)
                    if fade_n > 0:
                        chunk = trk.audio[trk.cursor : trk.cursor + fade_n]
                        scratch = self._ensure_trk_buf(fade_n)
                        mix[:fade_n] += _apply_live_gain_block(chunk, trk.current_gain, 0.0, out=scratch)
                    trk.current_gain = 0.0
                    completed.append(trk.done_event)
                    continue
                take = min(frames, rem)
                seg = trk.audio[trk.cursor : trk.cursor + take]
                if trk.volume_getter is not None:
                    scratch = self._ensure_trk_buf(take)
                    mix[:take] += _apply_live_gain_block(seg, trk.current_gain, target_gain, out=scratch)
                    trk.current_gain = target_gain
                else:
                    mix[:take] += seg
                trk.cursor += take
                if trk.cursor >= len(trk.audio):
                    completed.append(trk.done_event)
                else:
                    remaining_tracks.append(trk)
            self._tracks = remaining_tracks
            np.clip(mix, -1.0, 1.0, out=mix)
            if self.dtype == "int32":
                outdata[:] = np.rint(mix * 2147483647.0).astype(np.int32)
            else:
                outdata[:] = mix
        for evt in completed:
            evt.set()

    def is_alive(self) -> bool:
        with self._lock:
            if self._closed or self._broken or self._stream is None:
                return False
            stream = self._stream
        try:
            return bool(stream.active)
        except Exception:
            return False

    def is_stalled(self, stall_secs: float = 0.45) -> bool:
        """Повертає True, якщо є незавершений трек, але аудіопотік/колбек зупинився (пристрій від'єднано)."""
        now = time.monotonic()
        with self._lock:
            if self._closed or self._broken or self._stream is None:
                return True
            has_pending = any(not trk.done_event.is_set() for trk in self._tracks)
            if not has_pending:
                return False
            last_cb = self._last_callback_at
            stream = self._stream
        try:
            if not bool(stream.active):
                return True
        except Exception:
            return True
        return (now - last_cb) > stall_secs

    def is_idle_expired(self, idle_secs: float, now: float) -> bool:
        with self._lock:
            if self._closed:
                return True
            if self._tracks:
                return False
            return (now - self._last_active_at) >= idle_secs

    def _prepare_audio(self, samples: np.ndarray, sr: int) -> np.ndarray:
        arr = np.asarray(samples, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr[:, None]
        elif arr.ndim == 2 and arr.shape[1] > 2:
            arr = np.mean(arr, axis=1, dtype=np.float32)[:, None]

        if arr.shape[1] == 1 and self.channels == 2:
            arr = np.repeat(arr, 2, axis=1)
        elif arr.shape[1] == 2 and self.channels == 1:
            arr = np.mean(arr, axis=1, dtype=np.float32)[:, None]

        if int(sr) != self.samplerate and len(arr) > 0:
            arr = _resample_audio_fast(arr, int(sr), self.samplerate)
        return np.ascontiguousarray(arr, dtype=np.float32)

    def enqueue(
        self,
        samples: np.ndarray,
        sr: int,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> _LocalTrackHandle:
        prepared = self._prepare_audio(samples, sr)
        done_event = threading.Event()
        trk = _DeviceTrack(prepared, done_event, volume_getter=volume_getter)
        with self._lock:
            if self._closed or self._broken or self._stream is None:
                raise RuntimeError("Device stream is not active")
            self._tracks.append(trk)
            self._last_active_at = time.monotonic()
        return _LocalTrackHandle(self, trk)

    def enqueue_stream(
        self,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> _StreamingTrackHandle:
        done_event = threading.Event()
        trk = _StreamingDeviceTrack(done_event, volume_getter=volume_getter)
        with self._lock:
            if self._closed or self._broken or self._stream is None:
                raise RuntimeError("Device stream is not active")
            self._tracks.append(trk)
            self._last_active_at = time.monotonic()
        return _StreamingTrackHandle(self, trk)

    def append_stream(self, track: _StreamingDeviceTrack, samples: np.ndarray, sr: int) -> None:
        if samples is None or len(samples) == 0:
            return
        prepared = self._prepare_audio(samples, sr)
        if len(prepared) == 0:
            return
        with self._lock:
            if self._closed or self._broken or self._stream is None or track.stopping or track.eof:
                return
            track.chunks.append(prepared)
            self._last_active_at = time.monotonic()

    def finish_stream(self, track: _StreamingDeviceTrack) -> None:
        mark_done = False
        with self._lock:
            track.eof = True
            if not track.chunks and (self._closed or self._broken or self._stream is None or track not in self._tracks):
                mark_done = True
        if mark_done:
            track.done_event.set()

    def stop_track(self, track: Union[_DeviceTrack, _StreamingDeviceTrack]) -> None:
        with self._lock:
            track.stopping = True
            if isinstance(track, _StreamingDeviceTrack):
                track.eof = True
            self._last_active_at = time.monotonic()
        track.done_event.set()

    @property
    def output_latency_ms(self) -> float:
        try:
            if self._stream is not None:
                lat = float(getattr(self._stream, "latency", 0.0) or 0.0)
                return max(0.0, lat * 1000.0)
        except Exception:
            pass
        return 0.0

    def close(self, abort: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            tracks = self._tracks
            self._tracks = []
            stream = self._stream
            self._stream = None
        for trk in tracks:
            trk.done_event.set()
        if stream is not None:
            # На Windows MME stream.stop() може надовго зависати після витягування навушників,
            # тому спершу негайно скидаємо буфери через stream.abort().
            try:
                if abort and hasattr(stream, "abort"):
                    stream.abort()
                else:
                    stream.stop()
            except Exception:
                try:
                    stream.stop()
                except Exception:
                    pass
            try:
                stream.close()
            except Exception:
                pass


class DualAudioRouter:
    """
    Відтворює аудіо одночасно у два канали:
    1. Основний пристрій (Віртуальний мікрофон VB-Cable -> у гру / Discord)
    2. Додатковий пристрій (Навушники / Динаміки -> собі для контролю)
    """

    _IDLE_STREAM_TIMEOUT = 15.0
    _STREAM_MIN_PREBUFFER_SEC = 0.50
    _STREAM_MIN_MEASURE_SEC = 0.45
    _STREAM_MAX_LIVE_RTF = 0.90

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._play_lock = threading.Lock()
        self._play_lock_owner: Optional[int] = None
        self._is_playing = False
        self._mic_lock = threading.Lock()
        self._mic_stream: Optional[sd.Stream] = None
        self._mic_active_key: Optional[Tuple[int, int]] = None
        self._players_lock = threading.Lock()
        self._players: Dict[Optional[int], _PersistentDevicePlayer] = {}
        self._idle_timer: Optional[threading.Timer] = None
        # «Покоління» ексклюзивних відтворень (прослуховування зразків):
        # кожен новий запит робить усі попередні (і ті, що ще чекають у черзі на lock) застарілими.
        self._gen_lock = threading.Lock()
        self._generation = 0
        self._active_generation: Optional[int] = None
        self._next_track_volume_getter: Optional[Callable[[], int]] = None

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    def stop(self) -> None:
        """Миттєво зупиняє поточне відтворення на всіх пристроях."""
        self._stop_event.set()

    def begin_exclusive_playback(self) -> int:
        """
        Зупиняє поточне відтворення та скасовує всі раніше поставлені в чергу ексклюзивні відтворення.
        Повертає токен, який треба передати в play_samples/play_wav_file(generation=...).
        """
        with self._gen_lock:
            self._generation += 1
            gen = self._generation
        self._stop_event.set()
        return gen

    @property
    def current_generation(self) -> int:
        return self._generation

    def _should_stop(self) -> bool:
        if self._stop_event.is_set():
            return True
        active = self._active_generation
        return active is not None and active != self._generation

    def _schedule_idle_reap(self) -> None:
        with self._players_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if not self._players:
                return
            timer = threading.Timer(self._IDLE_STREAM_TIMEOUT, self._reap_idle_players)
            timer.daemon = True
            self._idle_timer = timer
            timer.start()

    def _reap_idle_players(self) -> None:
        now = time.monotonic()
        to_close: List[_PersistentDevicePlayer] = []
        has_more = False
        with self._players_lock:
            self._idle_timer = None
            for dev_idx in list(self._players.keys()):
                player = self._players[dev_idx]
                if not player.is_alive() or player.is_idle_expired(self._IDLE_STREAM_TIMEOUT, now):
                    to_close.append(self._players.pop(dev_idx))
            has_more = bool(self._players)
        for player in to_close:
            player.close()
        if has_more:
            self._schedule_idle_reap()

    def _enqueue_on_device(
        self,
        samples: np.ndarray,
        sr: int,
        device_idx: Optional[int],
    ) -> Optional[_LocalTrackHandle]:
        if len(samples) == 0 or self._should_stop():
            return None
        want_fmt = get_configured_audio_output_format()
        with self._players_lock:
            player = self._players.get(device_idx)
            if player is not None and (not player.is_alive() or player.requested_format != want_fmt):
                self._players.pop(device_idx, None)
                player.close()
                player = None
            if player is None:
                try:
                    player = _PersistentDevicePlayer(device_idx, sr, output_format=want_fmt)
                    self._players[device_idx] = player
                except Exception:
                    return None
        vol_getter = self._next_track_volume_getter
        try:
            handle = player.enqueue(samples, sr, volume_getter=vol_getter)
            self._schedule_idle_reap()
            return handle
        except Exception:
            with self._players_lock:
                if self._players.get(device_idx) is player:
                    self._players.pop(device_idx, None)
            player.close()
            try:
                player = _PersistentDevicePlayer(device_idx, sr)
                with self._players_lock:
                    self._players[device_idx] = player
                handle = player.enqueue(samples, sr, volume_getter=vol_getter)
                self._schedule_idle_reap()
                return handle
            except Exception:
                player.close()
                return None

    def _start_on_single_device(
        self,
        samples: np.ndarray,
        sr: int,
        device_idx: Optional[int],
        allow_speaker_fallback: bool = True,
    ) -> Optional[_LocalTrackHandle]:
        if len(samples) == 0 or self._should_stop():
            return None

        handle = self._enqueue_on_device(samples, sr, device_idx)
        if handle is not None:
            return handle

        # Якщо обрано віртуальний кабель / явний Канал 1 — НЕ перекидаємо його у фізичні динаміки,
        # щоб не дублювати звук в навушниках і колонках ноутбука одночасно.
        if not allow_speaker_fallback:
            print(f"[AudioRouter] Канал 1 недоступний (index={device_idx}) — резервний вивід у динаміки вимкнено.")
            return None

        # Якщо стандартний пристрій моніторингу зайнятий/недоступний — пробуємо резервні динаміки/навушники
        for alt_idx in resolve_non_cable_speaker_indices():
            if alt_idx != device_idx:
                handle = self._enqueue_on_device(samples, sr, alt_idx)
                if handle is not None:
                    return handle

        print(f"[AudioRouter] Не вдалося відкрити аудіопристрій (index={device_idx})")
        return None

    def _start_on_single_device_with_vol(
        self,
        samples: np.ndarray,
        sr: int,
        device_idx: Optional[int],
        allow_speaker_fallback: bool = True,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> Optional[_LocalTrackHandle]:
        prev = self._next_track_volume_getter
        self._next_track_volume_getter = volume_getter
        try:
            return self._start_on_single_device(samples, sr, device_idx, allow_speaker_fallback)
        finally:
            self._next_track_volume_getter = prev

    def _start_stream_on_single_device_with_vol(
        self,
        device_idx: Optional[int],
        preferred_sr: int,
        allow_speaker_fallback: bool = True,
        volume_getter: Optional[Callable[[], int]] = None,
    ) -> Optional[_StreamingTrackHandle]:
        prev = self._next_track_volume_getter
        self._next_track_volume_getter = volume_getter
        try:
            return self._start_stream_on_single_device(device_idx, preferred_sr, allow_speaker_fallback)
        finally:
            self._next_track_volume_getter = prev

    def _close_player_for_device(self, device_idx: Optional[int], abort: bool = True) -> None:
        with self._players_lock:
            player = self._players.pop(device_idx, None)
        if player is not None:
            player.close(abort=abort)

    def _enqueue_secondary_remaining(
        self,
        hot_swap: _HotSwapContext,
        targets: List[Optional[int]],
        rem_sec: np.ndarray,
        local_handles: List[_LocalTrackHandle],
    ) -> None:
        new_sec_handles: List[_LocalTrackHandle] = []
        new_sec_devs: List[Optional[int]] = []
        active_prim_dev = (
            hot_swap.prim_dev_idx
            if (hot_swap.prim_handle is not None and not hot_swap.prim_handle.is_done() and not hot_swap.monitor_only)
            else None
        )
        seen_devs = set(new_sec_devs)
        for t_idx in targets:
            if t_idx is not None and t_idx == active_prim_dev:
                continue
            h = self._start_on_single_device_with_vol(
                rem_sec,
                hot_swap.sr,
                t_idx,
                True,
                hot_swap.sec_vol_getter,
            )
            if h is not None:
                opened_idx = h._player.device_idx
                if opened_idx in seen_devs:
                    h.stop()
                    h.mark_done()
                    continue
                seen_devs.add(opened_idx)
                new_sec_handles.append(h)
                new_sec_devs.append(opened_idx)
                local_handles.append(h)
        hot_swap.sec_handles = new_sec_handles
        hot_swap.sec_dev_indices = new_sec_devs

    def _handle_live_output_change(
        self,
        hot_swap: _HotSwapContext,
        local_handles: List[_LocalTrackHandle],
        core_defaults: Dict[str, str],
        *,
        snap_changed: bool,
        sec_stalled: bool,
        prim_stalled: bool,
    ) -> None:
        global _LAST_CORE_AUDIO_SNAPSHOT

        if prim_stalled and hot_swap.prim_handle is not None and not snap_changed:
            hot_swap.prim_handle.mark_done()
            self._close_player_for_device(hot_swap.prim_dev_idx, abort=True)
            if hot_swap.prim_handle in local_handles:
                local_handles.remove(hot_swap.prim_handle)
            hot_swap.prim_handle = None

        if hot_swap.sec_audio is None or (not snap_changed and not sec_stalled):
            return
        if not any(not h.is_done() for h in hot_swap.sec_handles):
            return

        if sec_stalled:
            hot_swap.recovery_attempts += 1
            if hot_swap.recovery_attempts > 3:
                for old_h in list(hot_swap.sec_handles):
                    old_h.stop()
                    old_h.mark_done()
                    if old_h in local_handles:
                        local_handles.remove(old_h)
                for old_idx in list(hot_swap.sec_dev_indices):
                    if old_idx != hot_swap.prim_dev_idx or prim_stalled:
                        self._close_player_for_device(old_idx, abort=True)
                hot_swap.sec_handles = []
                hot_swap.sec_dev_indices = []
                return

        if hot_swap.prim_handle is not None and not prim_stalled and not hot_swap.prim_handle.is_done():
            sec_offset_sec = hot_swap.prim_handle.progress_seconds()
        else:
            sec_offset_sec = max((h.progress_seconds() for h in hot_swap.sec_handles), default=0.0)

        secondary_name = str(config.get("secondary_output_device", "")).strip()
        if secondary_name:
            need_pa_refresh = resolve_output_device_index(secondary_name) is None
        else:
            need_pa_refresh = _has_unregistered_real_default_output(core_defaults)

        _LAST_CORE_AUDIO_SNAPSHOT = _core_audio_snapshot(core_defaults)

        if not need_pa_refresh:
            candidate_targets = resolve_secondary_output_targets(_allow_refresh=False)
            if not sec_stalled and candidate_targets == hot_swap.sec_dev_indices:
                return

            rem_sec = _slice_audio_from_seconds(hot_swap.sec_audio, hot_swap.sr, sec_offset_sec)
            for old_h in list(hot_swap.sec_handles):
                old_h.stop()
                old_h.mark_done()
                if old_h in local_handles:
                    local_handles.remove(old_h)
            for old_idx in list(hot_swap.sec_dev_indices):
                if old_idx != hot_swap.prim_dev_idx or prim_stalled:
                    self._close_player_for_device(old_idx, abort=True)
            hot_swap.sec_handles = []
            hot_swap.sec_dev_indices = []

            if len(rem_sec) > 0:
                self._enqueue_secondary_remaining(hot_swap, candidate_targets, rem_sec, local_handles)
            return

        # Портативні/нові USB чи Bluetooth навушники ще не в кеші PortAudio:
        # перезавантажуємо PortAudio і підхоплюємо відтворення з точного місця.
        prim_offset_sec: Optional[float] = None
        if hot_swap.prim_handle is not None and hot_swap.prim_audio is not None and not prim_stalled and not hot_swap.prim_handle.is_done():
            prim_offset_sec = hot_swap.prim_handle.progress_seconds()

        for old_h in list(local_handles):
            old_h.stop()
            old_h.mark_done()
        local_handles.clear()
        hot_swap.sec_handles = []
        hot_swap.sec_dev_indices = []
        hot_swap.prim_handle = None

        self.refresh_devices()

        if hot_swap.prim_audio is not None and prim_offset_sec is not None:
            rem_prim = _slice_audio_from_seconds(hot_swap.prim_audio, hot_swap.sr, prim_offset_sec)
            if len(rem_prim) > 0:
                new_prim_idx: Optional[int] = None
                if hot_swap.primary_name:
                    new_prim_idx = resolve_output_device_index(hot_swap.primary_name)
                else:
                    new_prim_idx = resolve_default_output_device_index(skip_cable=False, _allow_refresh=False)
                if new_prim_idx is not None or not hot_swap.primary_name:
                    new_prim_h = self._start_on_single_device_with_vol(
                        rem_prim,
                        hot_swap.sr,
                        new_prim_idx,
                        hot_swap.allow_prim_fallback,
                        hot_swap.prim_vol_getter,
                    )
                    if new_prim_h is not None:
                        hot_swap.prim_handle = new_prim_h
                        hot_swap.prim_dev_idx = new_prim_h._player.device_idx
                        local_handles.append(new_prim_h)

        rem_sec = _slice_audio_from_seconds(hot_swap.sec_audio, hot_swap.sr, sec_offset_sec)
        if len(rem_sec) > 0:
            candidate_targets = resolve_secondary_output_targets(_allow_refresh=False)
            self._enqueue_secondary_remaining(hot_swap, candidate_targets, rem_sec, local_handles)

    def _wait_handles(
        self,
        local_handles: List[_LocalTrackHandle],
        vban_handle: Optional[VbanPlayback] = None,
        hot_swap: Optional[_HotSwapContext] = None,
    ) -> None:
        stopped_sent = False
        last_dev_poll = time.monotonic()
        last_snap = _core_audio_snapshot() if hot_swap is not None else None
        underflows_start = {id(h._player): int(getattr(h._player, "underflow_count", 0)) for h in local_handles}
        seen_players = {id(h._player): h._player for h in local_handles}

        try:
            while any(not h.is_done() for h in local_handles) or (
                vban_handle is not None and not vban_handle.done_event.is_set()
            ):
                for h in local_handles:
                    seen_players.setdefault(id(h._player), h._player)
                    underflows_start.setdefault(id(h._player), int(getattr(h._player, "underflow_count", 0)))
                if self._should_stop():
                    if not stopped_sent:
                        stopped_sent = True
                        for h in local_handles:
                            h.stop()
                        if vban_handle is not None:
                            vban_handle.stop()
                    if vban_handle is not None:
                        vban_handle.wait(timeout=0.2)
                    for h in local_handles:
                        h.wait(timeout=0.1)
                    break

                now = time.monotonic()
                stalled_handles = [h for h in local_handles if not h.is_done() and h._player.is_stalled(0.45)]
                if hot_swap is None:
                    if stalled_handles:
                        for h in stalled_handles:
                            h.mark_done()
                            self._close_player_for_device(h._player.device_idx, abort=True)
                    self._stop_event.wait(timeout=0.015)
                    continue

                if stalled_handles or (now - last_dev_poll >= 0.40):
                    last_dev_poll = now
                    core_defaults = _get_core_audio_default_output_names()
                    snap = _core_audio_snapshot(core_defaults)
                    snap_changed = last_snap is not None and snap != last_snap
                    last_snap = snap

                    sec_stalled = any(h in stalled_handles for h in hot_swap.sec_handles)
                    prim_stalled = hot_swap.prim_handle is not None and hot_swap.prim_handle in stalled_handles
                    if snap_changed or sec_stalled or prim_stalled:
                        self._handle_live_output_change(
                            hot_swap,
                            local_handles,
                            core_defaults,
                            snap_changed=snap_changed,
                            sec_stalled=sec_stalled,
                            prim_stalled=prim_stalled,
                        )

                self._stop_event.wait(timeout=0.015)
        finally:
            for pid_key, player in seen_players.items():
                delta = int(getattr(player, "underflow_count", 0)) - underflows_start.get(pid_key, 0)
                if delta > 0:
                    _log_audio(
                        f"[AudioRouter] Попередження: виявлено {delta} пропусків аудіобуфера (underflow) "
                        f"на пристрої idx={getattr(player, 'device_idx', None)} (sr={getattr(player, 'samplerate', 0)})."
                    )

    def _notify_playback_queued(
        self,
        local_handles: List[_LocalTrackHandle],
        on_playback_queued: Optional[Callable[[float], None]],
    ) -> None:
        if on_playback_queued is None or self._should_stop():
            return
        lat_ms = max(
            (h._player.output_latency_ms for h in local_handles),
            default=85.0,
        )
        if lat_ms <= 0.0:
            lat_ms = 85.0
        on_playback_queued(lat_ms)

    def play_samples(
        self,
        raw_samples: np.ndarray,
        sr: int,
        monitor_only: bool = False,
        generation: Optional[int] = None,
        *,
        send_primary: bool = True,
        vban_stream_override: Optional[str] = None,
        extra_gain_pct: int = 100,
        on_playback_queued: Optional[Callable[[float], None]] = None,
    ) -> None:
        """
        Синхронно (у робочому потоці) відтворює підготовлений масив аудіо
        одночасно у віртуальний мікрофон та навушники.
        Якщо monitor_only=True (наприклад, прослуховування прикладів голосів у меню),
        звук іде в навушники (або основний вивід, якщо моніторинг вимкнено).
        generation — токен з begin_exclusive_playback(): якщо поки запит чекав своєї черги
        вже прийшов новіший, цей запит просто пропускається (без нескінченних повторів).
        """
        if raw_samples is None or len(raw_samples) == 0:
            return
        if generation is not None and generation != self._generation:
            return

        with self._play_lock:
            if generation is not None and generation != self._generation:
                return
            self._play_lock_owner = threading.get_ident()
            self._stop_event.clear()
            self._active_generation = generation
            self._is_playing = True
            try:
                cleaned = clean_audio_edges(raw_samples, sr)
                gain_pct = max(0, min(200, int(extra_gain_pct)))
                if gain_pct != 100:
                    cleaned = apply_volume_and_limiter(cleaned, gain_pct)

                primary_name = str(config.get("primary_output_device", "")).strip()
                primary_off = primary_name == "__off__"
                primary_vol = int(config.get("primary_volume", 100))
                secondary_enabled = bool(config.get("secondary_enabled", True))
                secondary_vol = int(config.get("secondary_volume", 85))

                def _live_primary_vol() -> int:
                    return max(0, min(200, int(config.get("primary_volume", 100))))

                def _live_secondary_vol_tts() -> int:
                    if not bool(config.get("secondary_enabled", True)):
                        return 0
                    return max(0, min(200, int(config.get("secondary_volume", 85))))

                init_sec_nonzero = secondary_vol > 0

                def _live_monitor_vol() -> int:
                    v = max(0, min(200, int(config.get("secondary_volume", 85))))
                    if v > 0 or init_sec_nonzero:
                        return v
                    return 90

                primary_idx, secondary_targets = resolve_playback_device_indices(primary_name, primary_off)

                if monitor_only:
                    _log_audio(
                        f"[AudioRouter] Маршрут [preview]: secondary={[ _describe_device_for_log(i) for i in secondary_targets ]}"
                    )
                    mon_handles: List[_LocalTrackHandle] = []
                    for t_idx in secondary_targets:
                        h = self._start_on_single_device_with_vol(cleaned, sr, t_idx, True, _live_monitor_vol)
                        if h is not None:
                            mon_handles.append(h)
                    self._notify_playback_queued(mon_handles, on_playback_queued)
                    hot_swap = _HotSwapContext(
                        sr=sr,
                        prim_audio=None,
                        prim_handle=None,
                        prim_dev_idx=None,
                        allow_prim_fallback=False,
                        sec_audio=cleaned,
                        sec_handles=list(mon_handles),
                        sec_dev_indices=[h._player.device_idx for h in mon_handles],
                        monitor_only=True,
                        primary_name=primary_name,
                        sec_vol_getter=_live_monitor_vol,
                    )
                    self._wait_handles(mon_handles, hot_swap=hot_swap)
                    return

                # Mirror speech to a VBAN receiver without changing local outputs.
                # vban_stream_override == "" disables VBAN for this utterance; None uses default stream name.
                vban_handle: Optional[VbanPlayback] = None
                if bool(config.get("vban_enabled", False)) and vban_stream_override != "":
                    vban_vol = max(0, min(200, int(config.get("vban_volume", 100))))
                    eff_stream = (
                        vban_stream_override.strip()
                        if vban_stream_override is not None
                        else str(config.get("vban_stream_name", "SilentVoice") or "SilentVoice")
                    )
                    vban_target = (
                        str(config.get("vban_address", "")).strip(),
                        int(config.get("vban_port", 6980) or 6980),
                        eff_stream or "SilentVoice",
                    )
                    if vban_target[0] and vban_vol > 0:
                        try:
                            vban_handle = _vban.start_samples(
                                cleaned,
                                sr,
                                *vban_target,
                                kind="speech",
                                gain=float(vban_vol) / 100.0,
                                gain_getter=lambda: max(0.0, min(2.0, float(config.get("vban_volume", 100)) / 100.0)),
                            )
                        except Exception as exc:
                            print(f"[VBAN] Не вдалося надіслати звук: {exc}")

                # Формуємо унікальний список задач (role, device_idx, samples_array, allow_speaker_fallback, vol_getter),
                # щоб ніколи не відкривати один і той самий пристрій двічі.
                device_jobs: List[Tuple[str, Optional[int], np.ndarray, bool, Callable[[], int]]] = []
                used_indices: set = set()
                prim_samples: Optional[np.ndarray] = None
                sec_samples_for_swap: Optional[np.ndarray] = None
                prim_vol_getter_used: Optional[Callable[[], int]] = None
                sec_vol_getter_used: Optional[Callable[[], int]] = None
                allow_prim_fallback = False

                # 1. Основний вивід (Віртуальний мікрофон / обраний пристрій; якщо не знайдено — вимкнено)
                if send_primary and not primary_off and primary_idx is not None:
                    prim_samples = cleaned
                    prim_vol_getter_used = _live_primary_vol
                    device_jobs.append(("primary", primary_idx, prim_samples, allow_prim_fallback, _live_primary_vol))
                    used_indices.add(primary_idx)

                # 2. Додатковий вивід (Навушники / колонки для самоконтролю та OBS)
                if secondary_enabled or not send_primary:
                    sec_getter = _live_secondary_vol_tts if send_primary else _live_monitor_vol
                    sec_samples_for_swap = cleaned
                    sec_vol_getter_used = sec_getter
                    for s_idx in secondary_targets:
                        if s_idx not in used_indices:
                            device_jobs.append(("secondary", s_idx, sec_samples_for_swap, True, sec_getter))
                            used_indices.add(s_idx)

                _log_audio(
                    f"[AudioRouter] Маршрут [tts]: primary={_describe_device_for_log(primary_idx) if (send_primary and not primary_off and primary_idx is not None) else 'off'}, "
                    f"secondary={[ _describe_device_for_log(i) for i in secondary_targets ] if (secondary_enabled or not send_primary) else 'off'}"
                )

                local_handles: List[_LocalTrackHandle] = []
                prim_handle: Optional[_LocalTrackHandle] = None
                sec_handles: List[_LocalTrackHandle] = []
                for role, dev_idx, job_samples, allow_fb, vol_getter in device_jobs:
                    h = self._start_on_single_device_with_vol(job_samples, sr, dev_idx, allow_fb, vol_getter)
                    if h is not None:
                        local_handles.append(h)
                        if role == "primary":
                            prim_handle = h
                        else:
                            sec_handles.append(h)

                hot_swap = _HotSwapContext(
                    sr=sr,
                    prim_audio=prim_samples,
                    prim_handle=prim_handle,
                    prim_dev_idx=prim_handle._player.device_idx if prim_handle is not None else primary_idx,
                    allow_prim_fallback=allow_prim_fallback,
                    sec_audio=sec_samples_for_swap,
                    sec_handles=sec_handles,
                    sec_dev_indices=[h._player.device_idx for h in sec_handles],
                    monitor_only=False,
                    primary_name=primary_name,
                    prim_vol_getter=prim_vol_getter_used,
                    sec_vol_getter=sec_vol_getter_used,
                )

                self._notify_playback_queued(local_handles, on_playback_queued)
                self._wait_handles(local_handles, vban_handle, hot_swap=hot_swap)
                if vban_handle is not None and vban_handle.status == "failed" and vban_handle.error:
                    print(f"[VBAN] Не вдалося надіслати звук: {vban_handle.error}")
            finally:
                self._play_lock_owner = None
                self._is_playing = False
                self._active_generation = None

    def _enqueue_stream_on_device(
        self,
        device_idx: Optional[int],
        preferred_sr: int,
    ) -> Optional[_StreamingTrackHandle]:
        if self._should_stop():
            return None
        want_fmt = get_configured_audio_output_format()
        with self._players_lock:
            player = self._players.get(device_idx)
            if player is not None and (not player.is_alive() or player.requested_format != want_fmt):
                self._players.pop(device_idx, None)
                player.close()
                player = None
            if player is None:
                try:
                    player = _PersistentDevicePlayer(device_idx, preferred_sr, output_format=want_fmt)
                    self._players[device_idx] = player
                except Exception:
                    return None
        vol_getter = self._next_track_volume_getter
        try:
            handle = player.enqueue_stream(volume_getter=vol_getter)
            self._schedule_idle_reap()
            return handle
        except Exception:
            with self._players_lock:
                if self._players.get(device_idx) is player:
                    self._players.pop(device_idx, None)
            player.close()
            try:
                player = _PersistentDevicePlayer(device_idx, preferred_sr)
                with self._players_lock:
                    self._players[device_idx] = player
                handle = player.enqueue_stream(volume_getter=vol_getter)
                self._schedule_idle_reap()
                return handle
            except Exception:
                player.close()
                return None

    def _start_stream_on_single_device(
        self,
        device_idx: Optional[int],
        preferred_sr: int,
        allow_speaker_fallback: bool = True,
    ) -> Optional[_StreamingTrackHandle]:
        if self._should_stop():
            return None
        handle = self._enqueue_stream_on_device(device_idx, preferred_sr)
        if handle is not None:
            return handle
        if not allow_speaker_fallback:
            print(f"[AudioRouter] Канал 1 недоступний (index={device_idx}) — резервний вивід у динаміки вимкнено.")
            return None
        for alt_idx in resolve_non_cable_speaker_indices():
            if alt_idx != device_idx:
                handle = self._enqueue_stream_on_device(alt_idx, preferred_sr)
                if handle is not None:
                    return handle
        print(f"[AudioRouter] Не вдалося відкрити аудіопристрій (index={device_idx})")
        return None

    def _collect_adaptive_prebuffer(
        self,
        it: Iterator[Tuple[np.ndarray, int]],
        first_chunk: np.ndarray,
        stream_sr: int,
        first_ready_t: float,
        generation: Optional[int],
    ) -> Tuple[np.ndarray, bool]:
        """
        Накопичує стартовий буфер і перевіряє реальний темп генерації (RTF після 1-го чанка).
        - На швидкому ПК (RTF <= 0.90 після буфера >= 0.50 с) одразу запускає живий стримінг.
        - На слабшому ПК (RTF > 0.90) дозбирує чанки до кінця генерації, щоб відтворити фразу плавно без заїкань.
        """
        prebuf: List[np.ndarray] = [first_chunk]
        total_dur = len(first_chunk) / float(stream_sr)
        post_first_dur = 0.0
        while not self._should_stop():
            if generation is not None and generation != self._generation:
                return np.zeros(0, dtype=np.float32), False
            try:
                raw_chunk, chunk_sr = next(it)
            except StopIteration:
                combined = prebuf[0] if len(prebuf) == 1 else np.concatenate(prebuf, axis=0)
                return combined, True
            if raw_chunk is None or len(raw_chunk) == 0:
                continue
            arr = np.asarray(raw_chunk, dtype=np.float32)
            csr = max(1, int(chunk_sr))
            prebuf.append(arr)
            dur_s = len(arr) / float(csr)
            total_dur += dur_s
            post_first_dur += dur_s
            post_first_dt = max(0.0, time.monotonic() - first_ready_t)
            if (
                total_dur >= self._STREAM_MIN_PREBUFFER_SEC
                and post_first_dur >= self._STREAM_MIN_MEASURE_SEC
                and (post_first_dt / max(1e-6, post_first_dur)) <= self._STREAM_MAX_LIVE_RTF
            ):
                combined = prebuf[0] if len(prebuf) == 1 else np.concatenate(prebuf, axis=0)
                return combined, False
        return np.zeros(0, dtype=np.float32), False

    def play_stream(
        self,
        chunk_iter: Iterable[Tuple[np.ndarray, int]],
        *,
        monitor_only: bool = False,
        generation: Optional[int] = None,
        send_primary: bool = True,
        vban_stream_override: Optional[str] = None,
        extra_gain_pct: int = 100,
        adaptive_prebuffer: bool = False,
        on_first_chunk: Optional[Callable[[np.ndarray, int, float], None]] = None,
        on_generation_done: Optional[Callable[[np.ndarray, int], None]] = None,
    ) -> Tuple[np.ndarray, int]:
        """
        Потокове відтворення аудіо по мірі надходження PCM-чанків (наприклад, зі стримінгу Qwen3-TTS / ZONOS3-Mini).
        При adaptive_prebuffer=True автоматично перевіряє, чи встигає генерація за реальним часом (RTF <= 0.90),
        щоб на швидкому ПК грати одразу, а на слабшому буферизувати без заїкань.
        Повертає повний склеєний масив (samples, sr) для кешування.
        """
        if generation is not None and generation != self._generation:
            return np.zeros(0, dtype=np.float32), 24000

        it = iter(chunk_iter)
        first_samples: Optional[np.ndarray] = None
        stream_sr = 24000
        try:
            for raw_chunk, chunk_sr in it:
                if raw_chunk is not None and len(raw_chunk) > 0:
                    first_samples = np.asarray(raw_chunk, dtype=np.float32)
                    stream_sr = max(1, int(chunk_sr))
                    break
        except Exception:
            close_fn = getattr(it, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            raise

        if first_samples is None or len(first_samples) == 0:
            close_fn = getattr(it, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            return np.zeros(0, dtype=np.float32), stream_sr

        first_ready_t = time.monotonic()

        if generation is not None and generation != self._generation:
            close_fn = getattr(it, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            return np.zeros(0, dtype=np.float32), stream_sr

        gain_pct = max(0, min(200, int(extra_gain_pct)))
        producer_error: List[Optional[BaseException]] = [None]
        producer_done = threading.Event()
        producer_stop = threading.Event()

        with self._play_lock:
            if generation is not None and generation != self._generation:
                close_fn = getattr(it, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass
                return np.zeros(0, dtype=np.float32), stream_sr
            self._play_lock_owner = threading.get_ident()
            self._stop_event.clear()
            self._active_generation = generation
            self._is_playing = True
            local_handles: List[_StreamingTrackHandle] = []
            vban_q: Optional["queue.Queue[Optional[Tuple[np.ndarray, int]]]"] = None
            vban_done = threading.Event()
            vban_cur_lock = threading.Lock()
            vban_cur_holder: List[Optional[VbanPlayback]] = [None]
            vban_vol = 0
            vban_thread: Optional[threading.Thread] = None

            try:
                if adaptive_prebuffer:
                    first_samples, _ = self._collect_adaptive_prebuffer(
                        it, first_samples, stream_sr, first_ready_t, generation
                    )
                    if len(first_samples) == 0 or self._should_stop():
                        return np.zeros(0, dtype=np.float32), stream_sr

                collected_chunks: List[np.ndarray] = [first_samples]
                primary_name = str(config.get("primary_output_device", "")).strip()
                primary_off = primary_name == "__off__"
                secondary_enabled = bool(config.get("secondary_enabled", True))
                secondary_vol = int(config.get("secondary_volume", 85))

                def _live_primary_vol_s() -> int:
                    return max(0, min(200, int(config.get("primary_volume", 100))))

                def _live_secondary_vol_s() -> int:
                    if not bool(config.get("secondary_enabled", True)):
                        return 0
                    return max(0, min(200, int(config.get("secondary_volume", 85))))

                init_sec_nz_s = secondary_vol > 0

                def _live_monitor_vol_s() -> int:
                    v = max(0, min(200, int(config.get("secondary_volume", 85))))
                    if v > 0 or init_sec_nz_s:
                        return v
                    return 90

                primary_idx, secondary_targets = resolve_playback_device_indices(primary_name, primary_off)
                _log_audio(
                    f"[AudioRouter] Маршрут [stream/{'preview' if monitor_only else 'tts'}]: "
                    f"primary={_describe_device_for_log(primary_idx) if (not monitor_only and send_primary and not primary_off and primary_idx is not None) else 'off'}, "
                    f"secondary={[ _describe_device_for_log(i) for i in secondary_targets ] if (monitor_only or secondary_enabled or not send_primary) else 'off'}"
                )

                if monitor_only:
                    for t_idx in secondary_targets:
                        h = self._start_stream_on_single_device_with_vol(t_idx, stream_sr, True, _live_monitor_vol_s)
                        if h is not None:
                            local_handles.append(h)
                else:
                    if bool(config.get("vban_enabled", False)) and vban_stream_override != "":
                        vban_vol = max(0, min(200, int(config.get("vban_volume", 100))))
                        eff_stream = (
                            vban_stream_override.strip()
                            if vban_stream_override is not None
                            else str(config.get("vban_stream_name", "SilentVoice") or "SilentVoice")
                        )
                        vban_target = (
                            str(config.get("vban_address", "")).strip(),
                            int(config.get("vban_port", 6980) or 6980),
                            eff_stream or "SilentVoice",
                        )
                        if vban_target[0] and vban_vol > 0:
                            vban_q = queue.Queue()

                            def _vban_stream_worker() -> None:
                                try:
                                    while not producer_stop.is_set() and not self._should_stop():
                                        try:
                                            pkt = vban_q.get(timeout=0.05)  # type: ignore[union-attr]
                                        except queue.Empty:
                                            continue
                                        if pkt is None:
                                            break
                                        vsamp, vsr = pkt
                                        try:
                                            cur_vv = max(0, min(200, int(config.get("vban_volume", 100))))
                                            vh = _vban.start_samples(
                                                vsamp,
                                                vsr,
                                                *vban_target,
                                                kind="speech",
                                                gain=float(cur_vv) / 100.0,
                                                gain_getter=lambda: max(0.0, min(2.0, float(config.get("vban_volume", 100)) / 100.0)),
                                            )
                                        except Exception as exc:
                                            print(f"[VBAN] Не вдалося надіслати звук: {exc}")
                                            continue
                                        with vban_cur_lock:
                                            vban_cur_holder[0] = vh
                                        while not vh.done_event.wait(timeout=0.015):
                                            if producer_stop.is_set() or self._should_stop():
                                                vh.stop()
                                                vh.wait(timeout=0.2)
                                                break
                                        with vban_cur_lock:
                                            vban_cur_holder[0] = None
                                finally:
                                    vban_done.set()

                            vban_thread = threading.Thread(target=_vban_stream_worker, daemon=True, name="VbanStreamBridge")
                            vban_thread.start()
                        else:
                            vban_done.set()
                    else:
                        vban_done.set()

                    used_indices: set = set()
                    allow_prim_fallback = False
                    if send_primary and not primary_off and primary_idx is not None:
                        h = self._start_stream_on_single_device_with_vol(
                            primary_idx, stream_sr, allow_prim_fallback, _live_primary_vol_s
                        )
                        if h is not None:
                            local_handles.append(h)
                            used_indices.add(primary_idx)
                            used_indices.add(h._player.device_idx)

                    if secondary_enabled or not send_primary:
                        sec_getter_s = _live_secondary_vol_s if send_primary else _live_monitor_vol_s
                        for s_idx in secondary_targets:
                            if s_idx not in used_indices:
                                h = self._start_stream_on_single_device_with_vol(s_idx, stream_sr, True, sec_getter_s)
                                if h is not None:
                                    local_handles.append(h)
                                    used_indices.add(s_idx)
                                    used_indices.add(h._player.device_idx)

                if monitor_only:
                    vban_done.set()

                def _push_chunk(chunk_arr: np.ndarray, chunk_sr: int, *, is_first: bool) -> None:
                    arr = _apply_stream_fade_in(chunk_arr, chunk_sr) if is_first else np.asarray(chunk_arr, dtype=np.float32)
                    if gain_pct != 100:
                        arr = apply_volume_and_limiter(arr, gain_pct)
                    for h in local_handles:
                        h.append(arr, chunk_sr)
                    if vban_q is not None and vban_vol > 0:
                        vban_q.put((arr, chunk_sr))

                _push_chunk(first_samples, stream_sr, is_first=True)
                self._schedule_idle_reap()

                if on_first_chunk is not None and not self._should_stop():
                    lat_ms = max((h._player.output_latency_ms for h in local_handles), default=85.0)
                    if lat_ms <= 0.0:
                        lat_ms = 85.0
                    on_first_chunk(first_samples, stream_sr, lat_ms)

                def _producer() -> None:
                    try:
                        for raw_chunk, chunk_sr in it:
                            if producer_stop.is_set() or self._should_stop():
                                break
                            if raw_chunk is None or len(raw_chunk) == 0:
                                continue
                            arr = np.asarray(raw_chunk, dtype=np.float32)
                            csr = max(1, int(chunk_sr))
                            collected_chunks.append(arr)
                            _push_chunk(arr, csr, is_first=False)
                        if not producer_stop.is_set() and not self._should_stop():
                            tail_n = int(stream_sr * 0.055)
                            if tail_n > 0:
                                tail = np.zeros(tail_n, dtype=np.float32)
                                for h in local_handles:
                                    h.append(tail, stream_sr)
                            full = (
                                collected_chunks[0]
                                if len(collected_chunks) == 1
                                else np.concatenate(collected_chunks, axis=0)
                            )
                            if on_generation_done is not None:
                                try:
                                    on_generation_done(full, stream_sr)
                                except Exception:
                                    pass
                    except BaseException as exc:
                        producer_error[0] = exc
                    finally:
                        close_fn = getattr(it, "close", None)
                        if callable(close_fn):
                            try:
                                close_fn()
                            except Exception:
                                pass
                        for h in local_handles:
                            h.finish()
                        if vban_q is not None:
                            vban_q.put(None)
                        producer_done.set()

                prod_thread = threading.Thread(target=_producer, daemon=True, name="AudioStreamProducer")
                prod_thread.start()

                stopped_sent = False
                while (
                    not producer_done.is_set()
                    or any(not h.is_done() for h in local_handles)
                    or not vban_done.is_set()
                ):
                    if self._should_stop():
                        if not stopped_sent:
                            stopped_sent = True
                            producer_stop.set()
                            for h in local_handles:
                                h.stop()
                            if vban_q is not None:
                                vban_q.put(None)
                            with vban_cur_lock:
                                cur_v = vban_cur_holder[0]
                            if cur_v is not None:
                                cur_v.stop()
                        for h in local_handles:
                            h.wait(timeout=0.1)
                        vban_done.wait(timeout=0.2)
                        break

                    stalled = [h for h in local_handles if not h.is_done() and h._player.is_stalled(0.45)]
                    if stalled:
                        for h in stalled:
                            h.mark_done()
                            self._close_player_for_device(h._player.device_idx, abort=True)

                    time.sleep(0.015)

                prod_thread.join(timeout=0.5)
                if vban_thread is not None:
                    vban_thread.join(timeout=0.3)

                if producer_error[0] is not None and not self._should_stop():
                    raise producer_error[0]

                full_audio = (
                    collected_chunks[0]
                    if len(collected_chunks) == 1
                    else np.concatenate(collected_chunks, axis=0)
                )
                return full_audio, stream_sr
            finally:
                producer_stop.set()
                close_fn = getattr(it, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass
                for h in local_handles:
                    h.finish()
                self._play_lock_owner = None
                self._is_playing = False
                self._active_generation = None

    def prewarm_monitor_device(self) -> None:
        """Фоново відкриває постійний аудіопотік навушників/монітора, щоб перше прослуховування стартувало без затримки."""
        def _warm() -> None:
            try:
                want_fmt = get_configured_audio_output_format()
                targets = resolve_secondary_output_targets(_allow_refresh=False)
                if not targets:
                    return
                dev_idx = targets[0]
                with self._players_lock:
                    existing = self._players.get(dev_idx)
                    if existing is not None and existing.is_alive() and existing.requested_format == want_fmt:
                        return
                player = _PersistentDevicePlayer(dev_idx, 24000, output_format=want_fmt)
                replaced: Optional[_PersistentDevicePlayer] = None
                with self._players_lock:
                    cur = self._players.get(dev_idx)
                    if cur is not None and cur.is_alive() and cur.requested_format == want_fmt:
                        replaced = player
                    else:
                        if cur is not None:
                            replaced = cur
                        self._players[dev_idx] = player
                if replaced is not None:
                    replaced.close(abort=True)
                self._schedule_idle_reap()
            except Exception:
                pass

        threading.Thread(target=_warm, daemon=True, name="AudioMonitorPrewarm").start()

    def play_wav_file(
        self,
        wav_path: str | Path,
        monitor_only: bool = False,
        generation: Optional[int] = None,
        *,
        trim_leading_silence: bool = False,
    ) -> float:
        """Зчитує аудіофайл (.wav/.ogg/.mp3/.flac) та відтворює його (зі збереженням стерео). Повертає тривалість у секундах."""
        p = Path(wav_path)
        if not p.exists():
            return 0.0
        if generation is not None and generation != self._generation:
            return 0.0
        try:
            data, sr = sf.read(str(p), dtype="float32")
        except Exception:
            import io
            import subprocess
            from core.tts.specs import _find_ffmpeg_exe

            ffmpeg_exe = _find_ffmpeg_exe()
            if not ffmpeg_exe:
                raise
            res = subprocess.run(
                [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(p), "-f", "wav", "pipe:1"],
                capture_output=True,
                timeout=20,
            )
            if res.returncode != 0 or not res.stdout:
                raise RuntimeError(res.stderr.decode("utf-8", errors="replace").strip()[:200] or f"Cannot decode {p.name}")
            data, sr = sf.read(io.BytesIO(res.stdout), dtype="float32")
        arr = np.asarray(data, dtype=np.float32)
        if arr.ndim == 2 and arr.shape[1] > 2:
            arr = np.mean(arr, axis=1).astype(np.float32)
        if trim_leading_silence:
            arr = _trim_leading_silence(arr, int(sr))
        dur = len(arr) / float(sr) if sr > 0 else 0.0
        self.play_samples(arr, int(sr), monitor_only=monitor_only, generation=generation)
        return dur

    def play_feedback_beep(self, kind: str = "start") -> None:
        """
        Відтворює дуже м'який короткий звуковий сигнал ТІЛЬКИ в навушники (моніторинг),
        коли режим набору тексту увімкнувся або був скасований.
        """
        if kind not in ("start", "cancel"):
            return
        if self._is_playing:
            return
        # Start and cancel cues are independent toggles sharing a single volume level.
        if kind == "start" and not config.get("sound_feedback", True):
            return
        if kind == "cancel" and not config.get("cancel_sound_enabled", True):
            return
        vol_pct = max(0, min(200, int(config.get("sound_feedback_volume", 100))))
        if vol_pct <= 0:
            return
        vol_scale = float(vol_pct) / 100.0

        def _beep_worker():
            if not self._play_lock.acquire(blocking=False):
                return
            self._play_lock_owner = threading.get_ident()
            try:
                self._stop_event.clear()
                sr = 44100
                if kind == "start":
                    dur = 0.065
                    freq1, freq2 = 520.0, 740.0
                    base_amp = 0.115
                else:
                    # Легкий м'який спадний тон виходу / скасування в стилі сигналу старту
                    dur = 0.072
                    freq1, freq2 = 680.0, 450.0
                    base_amp = 0.105
                amp = base_amp * vol_scale

                n = int(sr * dur)
                freq = np.linspace(freq1, freq2, n, dtype=np.float32)
                phase = 2.0 * np.pi * np.cumsum(freq) / float(sr)
                wave = amp * np.sin(phase)
                # Плавне вікно Ганна без клацань на краях
                env = np.sin(np.pi * np.arange(n, dtype=np.float32) / float(max(1, n))) ** 2
                wave = (wave * env).astype(np.float32)

                sec_targets = resolve_secondary_output_targets()
                sec_idx = sec_targets[0] if sec_targets else None
                h = self._start_on_single_device(wave, sr, sec_idx, allow_speaker_fallback=True)
                if h is not None:
                    self._wait_handles([h])
            except Exception:
                pass
            finally:
                self._play_lock_owner = None
                self._play_lock.release()

        threading.Thread(target=_beep_worker, daemon=True).start()

    def stop_local(self, abort: bool = True) -> None:
        """Закриває всі відкриті локальні аудіопотоки."""
        with self._players_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            players = list(self._players.values())
            self._players.clear()
        for player in players:
            player.close(abort=abort)

    def refresh_devices(self) -> bool:
        """
        Закриває активні потоки й оновлює список пристроїв PortAudio,
        щоб підхопити щойно підключені навушники чи мікрофони без перезапуску.
        """
        tid = threading.get_ident()
        already_holds = self._play_lock_owner == tid
        if not already_holds:
            if not self._play_lock.acquire(blocking=False):
                return False
            self._play_lock_owner = tid
        refreshed = False
        try:
            with _PA_REFRESH_LOCK:
                self.stop_local()
                self.stop_mic_passthrough()
                if hasattr(sd, "_terminate") and hasattr(sd, "_initialize"):
                    try:
                        sd._terminate()
                        sd._initialize()
                        refreshed = True
                    except Exception as exc:
                        print(f"[AudioRouter] refresh_devices error: {exc}")
        finally:
            if not already_holds:
                self._play_lock_owner = None
                self._play_lock.release()
        if refreshed:
            self.sync_mic_passthrough()
        return refreshed

    def stop_vban(self) -> None:
        """Зупиняє фоновий VBAN-потік та закриває UDP-сокет при виході."""
        if "core.vban" in sys.modules:
            _vban.shutdown_vban()

    def shutdown(self) -> None:
        """Повна зупинка всіх аудіоканалів (локальні потоки, мікрофон, VBAN)."""
        self.stop()
        self.stop_mic_passthrough()
        self.stop_local()
        self.stop_vban()

    def stop_mic_passthrough(self) -> None:
        """Зупиняє фонове мікшування фізичного мікрофона у Канал 1."""
        with self._mic_lock:
            if self._mic_stream is not None:
                try:
                    self._mic_stream.stop()
                    self._mic_stream.close()
                except Exception:
                    pass
                self._mic_stream = None
            self._mic_active_key = None

    def sync_mic_passthrough(self) -> None:
        """Запускає або зупиняє передачу фізичного мікрофона у Канал 1 згідно з налаштуваннями."""
        enabled = bool(config.get("mic_passthrough_enabled", False))
        primary_name = str(config.get("primary_output_device", "")).strip()
        if not enabled or not primary_name or primary_name == "__off__":
            self.stop_mic_passthrough()
            return

        primary_idx = resolve_output_device_index(primary_name)
        mic_name = str(config.get("mic_passthrough_device", "")).strip()
        mic_idx = resolve_input_device_index(mic_name)
        if primary_idx is None or mic_idx is None:
            self.stop_mic_passthrough()
            return

        new_key = (mic_idx, primary_idx)
        with self._mic_lock:
            if self._mic_stream is not None and self._mic_active_key == new_key:
                return
            if self._mic_stream is not None:
                try:
                    self._mic_stream.stop()
                    self._mic_stream.close()
                except Exception:
                    pass
                self._mic_stream = None
                self._mic_active_key = None

            def _mic_callback(indata: np.ndarray, outdata: np.ndarray, frames: int, time_info, status) -> None:
                vol = max(0.0, float(config.get("mic_passthrough_volume", 100)) / 100.0)
                if vol <= 0.0:
                    outdata.fill(0.0)
                else:
                    np.multiply(indata, vol, out=outdata)
                    np.clip(outdata, -1.0, 1.0, out=outdata)

            for sr in (48000, 44100):
                try:
                    stream = sd.Stream(
                        device=(mic_idx, primary_idx),
                        samplerate=sr,
                        channels=1,
                        dtype="float32",
                        blocksize=1024,
                        latency="low",
                        callback=_mic_callback,
                    )
                    stream.start()
                    self._mic_stream = stream
                    self._mic_active_key = new_key
                    return
                except Exception:
                    continue
            print(f"[AudioRouter] Не вдалося запустити мікшування мікрофона ({mic_idx} -> {primary_idx})")


audio_router = DualAudioRouter()
