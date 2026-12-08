"""
ui/main_window/_compat.py — Проксі доступу до простору імен ui.main_window.
Зберігає 100% сумісність із unittest.mock.patch('ui.main_window.<symbol>') у всіх тестах.
"""

from __future__ import annotations

import subprocess as _real_subprocess
import sys
from typing import Any

from core.lazy_import import lazy_module

_real_requests: Any = lazy_module("requests")
from PySide6.QtWidgets import QMenu as _real_QMenu

from core.audio_router import (
    audio_router as _real_audio_router,
    check_vbcable_installed as _real_check_vbcable_installed,
    get_core_audio_active_all_device_names as _real_get_core_audio_active_all_device_names,
    get_input_devices as _real_get_input_devices,
    get_output_devices as _real_get_output_devices,
)
from core.config import config as _real_config
from core.obs_server import obs_server as _real_obs_server
from core.tts_manager import (
    is_ffmpeg_installed as _real_is_ffmpeg_installed,
    tts_manager as _real_tts_manager,
)
from core.win_api import (
    get_discrete_gpu_vram_gb as _real_get_discrete_gpu_vram_gb,
    has_hardware_gpu as _real_has_hardware_gpu,
)
from ui.dialogs import (
    LocalModelDownloadNoticeDialog as _real_LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog as _real_Qwen3QuantChoiceDialog,
    run_in_background as _real_run_in_background,
)


def _load_dialog_attr(attr_name: str) -> Any:
    import importlib

    _dialogs_mod = importlib.import_module("ui.dialogs")
    return getattr(_dialogs_mod, attr_name)


def mw_ns() -> Any:
    """Повертає завантажений модуль пакета ui.main_window, якщо він є в sys.modules."""
    return sys.modules.get("ui.main_window")


def mw_attr(name: str, default: Any) -> Any:
    """Повертає актуальне значення атрибута з ui.main_window (з урахуванням mock.patch)."""
    ns = mw_ns()
    if ns is not None and hasattr(ns, name):
        return getattr(ns, name)
    return default


class _ModuleAttrProxy:
    """Прозоро делегує звернення, виклики та запис атрибутів до поточного символу в ui.main_window."""

    def __init__(self, name: str, fallback: Any, loader: Any = None) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_fallback", fallback)
        object.__setattr__(self, "_loader", loader)

    def _resolve(self) -> Any:
        name = object.__getattribute__(self, "_name")
        ns = mw_ns()
        if ns is not None:
            ns_dict = getattr(ns, "__dict__", {})
            if name in ns_dict:
                val = ns_dict[name]
                if val is not self:
                    return val
        fallback = object.__getattribute__(self, "_fallback")
        if fallback is None:
            loader = object.__getattribute__(self, "_loader")
            if loader is not None:
                fallback = loader()
                object.__setattr__(self, "_fallback", fallback)
        return fallback

    def __getattr__(self, item: str) -> Any:
        return getattr(self._resolve(), item)

    def __setattr__(self, key: str, value: Any) -> None:
        setattr(self._resolve(), key, value)

    def __delattr__(self, item: str) -> None:
        delattr(self._resolve(), item)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._resolve()(*args, **kwargs)

    def __bool__(self) -> bool:
        return bool(self._resolve())

    def __repr__(self) -> str:
        return repr(self._resolve())


config: Any = _ModuleAttrProxy("config", _real_config)
tts_manager: Any = _ModuleAttrProxy("tts_manager", _real_tts_manager)
audio_router: Any = _ModuleAttrProxy("audio_router", _real_audio_router)
obs_server: Any = _ModuleAttrProxy("obs_server", _real_obs_server)
requests: Any = _ModuleAttrProxy("requests", _real_requests)
subprocess: Any = _ModuleAttrProxy("subprocess", _real_subprocess)
QMenu: Any = _ModuleAttrProxy("QMenu", _real_QMenu)
QuickPhraseDialog: Any = _ModuleAttrProxy(
    "QuickPhraseDialog",
    None,
    lambda: _load_dialog_attr("QuickPhraseDialog"),
)
LocalModelDownloadNoticeDialog: Any = _ModuleAttrProxy("LocalModelDownloadNoticeDialog", _real_LocalModelDownloadNoticeDialog)
LocalModelsDialog: Any = _ModuleAttrProxy(
    "LocalModelsDialog",
    None,
    lambda: _load_dialog_attr("LocalModelsDialog"),
)
Qwen3QuantChoiceDialog: Any = _ModuleAttrProxy("Qwen3QuantChoiceDialog", _real_Qwen3QuantChoiceDialog)
has_hardware_gpu: Any = _ModuleAttrProxy("has_hardware_gpu", _real_has_hardware_gpu)
get_discrete_gpu_vram_gb: Any = _ModuleAttrProxy("get_discrete_gpu_vram_gb", _real_get_discrete_gpu_vram_gb)
is_ffmpeg_installed: Any = _ModuleAttrProxy("is_ffmpeg_installed", _real_is_ffmpeg_installed)
FFmpegInstallDialog: Any = _ModuleAttrProxy(
    "FFmpegInstallDialog",
    None,
    lambda: _load_dialog_attr("FFmpegInstallDialog"),
)
get_core_audio_active_all_device_names: Any = _ModuleAttrProxy(
    "get_core_audio_active_all_device_names",
    _real_get_core_audio_active_all_device_names,
)
check_vbcable_installed: Any = _ModuleAttrProxy("check_vbcable_installed", _real_check_vbcable_installed)
get_output_devices: Any = _ModuleAttrProxy("get_output_devices", _real_get_output_devices)
get_input_devices: Any = _ModuleAttrProxy("get_input_devices", _real_get_input_devices)
run_in_background: Any = _ModuleAttrProxy("run_in_background", _real_run_in_background)
