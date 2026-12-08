"""
core/lazy_import.py — Прозорий лінивий імпорт важких бібліотек для миттєвого запуску додатку.

`LazyModule` підвантажує реальний модуль лише при першому зверненні до будь-якого його атрибута
та повністю сумісний із `unittest.mock.patch` і збіркою PyInstaller.
"""

from __future__ import annotations

import importlib
import threading
import types
from typing import Any, Dict


_LAZY_LOCK = threading.Lock()
_LAZY_CACHE: Dict[str, "LazyModule"] = {}


class LazyModule(types.ModuleType):
    """Проксі-обгортка над модулем, що відкладає `importlib.import_module` до першого використання."""

    def __init__(self, target_name: str) -> None:
        super().__init__(target_name)
        object.__setattr__(self, "_lazy_target_name", target_name)
        object.__setattr__(self, "_lazy_loaded_mod", None)
        object.__setattr__(self, "_lazy_load_lock", threading.RLock())

    def _ensure_loaded(self) -> types.ModuleType:
        loaded = object.__getattribute__(self, "_lazy_loaded_mod")
        if loaded is not None:
            return loaded
        lock = object.__getattribute__(self, "_lazy_load_lock")
        with lock:
            loaded = object.__getattribute__(self, "_lazy_loaded_mod")
            if loaded is None:
                target_name = object.__getattribute__(self, "_lazy_target_name")
                loaded = importlib.import_module(target_name)
                object.__setattr__(self, "_lazy_loaded_mod", loaded)
            return loaded

    def __getattribute__(self, item: str) -> Any:
        if item in (
            "_lazy_target_name",
            "_lazy_loaded_mod",
            "_lazy_load_lock",
            "_ensure_loaded",
            "__class__",
            "__reduce__",
            "__reduce_ex__",
        ):
            return object.__getattribute__(self, item)
        if item == "__dict__":
            return self._ensure_loaded().__dict__
        return getattr(self._ensure_loaded(), item)

    def __setattr__(self, key: str, value: Any) -> None:
        setattr(self._ensure_loaded(), key, value)

    def __delattr__(self, item: str) -> None:
        delattr(self._ensure_loaded(), item)

    def __dir__(self) -> list[str]:
        return dir(self._ensure_loaded())

    def __repr__(self) -> str:
        target_name = object.__getattribute__(self, "_lazy_target_name")
        loaded = object.__getattribute__(self, "_lazy_loaded_mod")
        state = "loaded" if loaded is not None else "unloaded"
        return f"<LazyModule {target_name!r} ({state})>"


def lazy_module(name: str) -> Any:
    """Повертає спільний лінивий проксі-модуль для `name`."""
    with _LAZY_LOCK:
        cached = _LAZY_CACHE.get(name)
        if cached is None:
            cached = LazyModule(name)
            _LAZY_CACHE[name] = cached
        return cached


def _pyinstaller_import_hints() -> None:
    """Статичні підказки для PyInstaller, щоб гарантовано запакувати ліниво завантажувані пакети."""
    if False:  # pragma: no cover
        import aiohttp
        import aiohttp.web
        import numpy
        import requests
        import sounddevice
        import soundfile

        _ = (aiohttp, aiohttp.web, numpy, requests, sounddevice, soundfile)
