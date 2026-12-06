"""core/voice_presets.py — Збереження, оновлення та застосування пресетів голосу (TTS + DSP + опції рушія)."""

from __future__ import annotations

import copy
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core.config import config
from core.tts.dsp import get_engine_dsp_settings, save_engine_dsp_settings


_OMNIVOICE_OPT_KEYS = (
    "omnivoice_mode",
    "omnivoice_ref_path",
    "omnivoice_ref_text",
    "omnivoice_ref_text_path",
    "omnivoice_steps",
    "omnivoice_denoise",
    "omnivoice_design_gender",
    "omnivoice_design_age",
    "omnivoice_design_pitch",
    "omnivoice_design_accent",
    "omnivoice_design_seed",
)

_ONLINE_STYLE_KEYS = (
    "provider",
    "model",
    "model_filter",
    "reference_id",
    "region",
    "style",
    "style_degree",
    "role",
    "pitch_pct",
    "base_url",
    "custom_voice",
)

_AZURE_STYLE_DEFAULTS: Dict[str, Any] = {
    "region": "eastus",
    "style": "",
    "style_degree": 1.0,
    "role": "",
    "pitch_pct": 0,
}


def capture_current_voice_preset(
    name: str,
    preset_id: Optional[str] = None,
    hotkey: str = "",
    apply_to_all: bool = False,
) -> Dict[str, Any]:
    """Формує об'єкт пресета з поточного Головного TTS, голосу, DSP та опцій рушія."""
    engine_id = str(config.get("active_engine", "") or "").strip()
    voice_id = str(config.get("active_voice", "") or "").strip()
    dsp = copy.deepcopy(get_engine_dsp_settings(engine_id, voice_id)) if engine_id else {}

    engine_opts: Dict[str, Any] = {}
    if engine_id == "omnivoice":
        for key in _OMNIVOICE_OPT_KEYS:
            engine_opts[key] = copy.deepcopy(config.get(key))
    elif engine_id in ("qwen3_tts", "zonos3_mini"):
        engine_opts[f"{engine_id}_ref_path"] = str(config.get(f"{engine_id}_ref_path", "") or "")
        if engine_id == "qwen3_tts":
            engine_opts["qwen3_tts_ref_text"] = str(config.get("qwen3_tts_ref_text", "") or "")
    elif engine_id.startswith("online:"):
        tag = engine_id.split(":", 1)[1] if ":" in engine_id else ""
        if tag and tag != "edge":
            for item in config.get("online_items", []):
                if isinstance(item, dict) and str(item.get("id", "")) == tag:
                    engine_opts = {
                        k: copy.deepcopy(item[k])
                        for k in _ONLINE_STYLE_KEYS
                        if k in item
                    }
                    if str(item.get("provider", "")).strip() == "azure":
                        for k, default_val in _AZURE_STYLE_DEFAULTS.items():
                            engine_opts.setdefault(k, copy.deepcopy(default_val))
                    break

    clean_id = str(preset_id or f"vp_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}").strip()
    return {
        "id": clean_id,
        "name": str(name or "").strip(),
        "hotkey": str(hotkey or "").strip(),
        "apply_to_all": bool(apply_to_all),
        "engine": engine_id,
        "voice": voice_id,
        "dsp": dsp,
        "engine_opts": engine_opts,
    }


def list_voice_presets() -> List[Dict[str, Any]]:
    raw = config.get("voice_presets", [])
    if not isinstance(raw, list):
        return []
    return [dict(p) for p in raw if isinstance(p, dict) and str(p.get("id", "")).strip() and str(p.get("name", "")).strip()]


def save_new_voice_preset(
    name: str,
    hotkey: str = "",
    *,
    apply_to_all: bool = False,
) -> Optional[Dict[str, Any]]:
    clean_name = str(name or "").strip()
    if not clean_name:
        return None
    preset = capture_current_voice_preset(clean_name, hotkey=hotkey, apply_to_all=apply_to_all)
    presets = list_voice_presets()
    presets.append(preset)
    config.update({
        "voice_presets": presets,
        "active_voice_preset_id": preset["id"],
    })
    return preset


def update_voice_preset_from_current(preset_id: str) -> Optional[Dict[str, Any]]:
    pid = str(preset_id or "").strip()
    if not pid:
        return None
    presets = list_voice_presets()
    for idx, p in enumerate(presets):
        if str(p.get("id", "")) == pid:
            updated = capture_current_voice_preset(
                str(p.get("name", "")),
                preset_id=pid,
                hotkey=str(p.get("hotkey", "") or ""),
                apply_to_all=bool(p.get("apply_to_all", False)),
            )
            presets[idx] = updated
            config.update({
                "voice_presets": presets,
                "active_voice_preset_id": pid,
            })
            return updated
    return None


def set_voice_preset_hotkey(preset_id: str, hotkey: str) -> bool:
    pid = str(preset_id or "").strip()
    if not pid:
        return False
    clean_hk = str(hotkey or "").strip()
    presets = list_voice_presets()
    for p in presets:
        if str(p.get("id", "")) == pid:
            p["hotkey"] = clean_hk
            config.set("voice_presets", presets)
            return True
    return False


def reorder_voice_presets(ordered_ids: List[str]) -> bool:
    presets = list_voice_presets()
    if not presets or not ordered_ids:
        return False
    by_id = {str(p.get("id", "")): p for p in presets}
    reordered: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for pid in ordered_ids:
        if pid in by_id and pid not in seen:
            reordered.append(by_id[pid])
            seen.add(pid)
    for p in presets:
        pid = str(p.get("id", ""))
        if pid not in seen:
            reordered.append(p)
    if [str(p.get("id", "")) for p in reordered] == [str(p.get("id", "")) for p in presets]:
        return False
    config.set("voice_presets", reordered)
    return True


def rename_voice_preset(preset_id: str, new_name: str) -> bool:
    pid = str(preset_id or "").strip()
    clean = str(new_name or "").strip()
    if not pid or not clean:
        return False
    presets = list_voice_presets()
    for p in presets:
        if str(p.get("id", "")) == pid:
            p["name"] = clean
            config.set("voice_presets", presets)
            return True
    return False


def update_voice_preset_details(
    preset_id: str,
    *,
    name: Optional[str] = None,
    hotkey: Optional[str] = None,
    dsp: Optional[Dict[str, Any]] = None,
    apply_to_all: Optional[bool] = None,
    engine: Optional[str] = None,
    voice: Optional[str] = None,
) -> bool:
    """Оновлює назву, гарячу клавішу, режим застосування, рушій/голос та/або DSP-параметри збереженого пресету."""
    pid = str(preset_id or "").strip()
    if not pid:
        return False
    presets = list_voice_presets()
    for p in presets:
        if str(p.get("id", "")) == pid:
            if name is not None:
                clean_name = str(name).strip()
                if not clean_name:
                    return False
                p["name"] = clean_name
            if hotkey is not None:
                p["hotkey"] = str(hotkey).strip()
            if apply_to_all is not None:
                p["apply_to_all"] = bool(apply_to_all)
            if engine is not None:
                clean_eng = str(engine).strip()
                if clean_eng:
                    if clean_eng != str(p.get("engine", "") or "").strip():
                        p["engine_opts"] = {}
                    p["engine"] = clean_eng
            if voice is not None:
                p["voice"] = str(voice).strip()
            if isinstance(dsp, dict):
                p["dsp"] = copy.deepcopy(dsp)
            config.set("voice_presets", presets)
            if isinstance(dsp, dict) and str(config.get("active_voice_preset_id", "") or "").strip() == pid:
                if bool(p.get("apply_to_all", False)):
                    cur_eng = str(config.get("active_engine", "") or "").strip()
                    cur_voice = str(config.get("active_voice", "") or "").strip()
                    if cur_eng:
                        save_engine_dsp_settings(cur_eng, copy.deepcopy(dsp), cur_voice)
                elif str(config.get("active_engine", "") or "").strip() == str(p.get("engine", "") or "").strip():
                    save_engine_dsp_settings(
                        str(p.get("engine", "") or "").strip(),
                        copy.deepcopy(dsp),
                        str(p.get("voice", "") or "").strip(),
                    )
            return True
    return False


def delete_voice_preset(preset_id: str) -> bool:
    pid = str(preset_id or "").strip()
    presets = list_voice_presets()
    kept = [p for p in presets if str(p.get("id", "")) != pid]
    if len(kept) == len(presets):
        return False
    updates: Dict[str, Any] = {"voice_presets": kept}
    if str(config.get("active_voice_preset_id", "")) == pid:
        updates["active_voice_preset_id"] = ""
    config.update(updates)
    return True


def apply_voice_preset(
    preset_id: str,
    available_engines: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Застосовує збережений пресет до активного движка, голосу, DSP та параметрів рушія.
    Повертає (ok, preset_dict_or_None, reason_code).
    """
    pid = str(preset_id or "").strip()
    presets = list_voice_presets()
    preset = next((p for p in presets if str(p.get("id", "")) == pid), None)
    if not preset:
        return False, None, "not_found"

    if bool(preset.get("apply_to_all", False)):
        cur_eng = str(config.get("active_engine", "") or "").strip()
        cur_voice = str(config.get("active_voice", "") or "").strip()
        if not cur_eng:
            return False, preset, "empty_engine"
        config.set("active_voice_preset_id", pid)
        dsp = preset.get("dsp")
        if isinstance(dsp, dict) and dsp:
            save_engine_dsp_settings(cur_eng, dsp, cur_voice)
        return True, preset, "ok"

    eng_id = str(preset.get("engine", "") or "").strip()
    voice_id = str(preset.get("voice", "") or "").strip()
    if not eng_id:
        return False, preset, "empty_engine"

    if available_engines is not None:
        eng_entry = next((e for e in available_engines if str(e.get("id", "")) == eng_id), None)
        if eng_entry is None:
            return False, preset, "engine_unavailable"
        valid_voices = {str(v.get("id", "")) for v in (eng_entry.get("voices") or [])}
        if voice_id and valid_voices and voice_id not in valid_voices:
            # Якщо конкретний голос зник (напр. при зміні каталогу), підберемо перший доступний
            voice_id = next(iter(eng_entry["voices"]))["id"] if eng_entry.get("voices") else ""

    opts = preset.get("engine_opts") if isinstance(preset.get("engine_opts"), dict) else {}
    updates: Dict[str, Any] = {
        "active_engine": eng_id,
        "active_voice": voice_id,
        "active_voice_preset_id": pid,
    }
    if eng_id == "omnivoice":
        for key in _OMNIVOICE_OPT_KEYS:
            if key in opts:
                updates[key] = copy.deepcopy(opts[key])
    elif eng_id in ("qwen3_tts", "zonos3_mini"):
        rk = f"{eng_id}_ref_path"
        if rk in opts:
            updates[rk] = str(opts[rk] or "")
        if eng_id == "qwen3_tts" and "qwen3_tts_ref_text" in opts:
            updates["qwen3_tts_ref_text"] = str(opts["qwen3_tts_ref_text"] or "")
    elif eng_id.startswith("online:") and opts:
        tag = eng_id.split(":", 1)[1] if ":" in eng_id else ""
        if tag and tag != "edge":
            online_items = copy.deepcopy(config.get("online_items", []))
            changed_online = False
            for item in online_items:
                if isinstance(item, dict) and str(item.get("id", "")) == tag:
                    is_azure = str(item.get("provider", "")).strip() == "azure"
                    for k, val in opts.items():
                        if k in _ONLINE_STYLE_KEYS:
                            item[k] = copy.deepcopy(val)
                            changed_online = True
                    if is_azure:
                        for k, default_val in _AZURE_STYLE_DEFAULTS.items():
                            if k not in opts and item.get(k) != default_val:
                                item[k] = copy.deepcopy(default_val)
                                changed_online = True
                    break
            if changed_online:
                updates["online_items"] = online_items

    config.update(updates)
    dsp = preset.get("dsp")
    if isinstance(dsp, dict) and dsp:
        save_engine_dsp_settings(eng_id, dsp, voice_id)
    return True, preset, "ok"
