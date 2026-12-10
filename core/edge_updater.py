"""
core/edge_updater.py — Безпечне автооновлення pure-Python пакета edge-tts з PyPI.

Працює однаково для запуску з Python і для зібраної PyInstaller `.exe`-версії:
завантажує актуальний `py3-none-any.whl` із PyPI (із перевіркою SHA-256),
розпаковує у версіоновану теку `DATA_DIR/py_libs/v_<версія>` і підкладає
її на початок `sys.path`, якщо вона новіша за вбудовану.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import io
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core.config import DATA_DIR, config
from core.lazy_import import lazy_module

requests = lazy_module("requests")

EDGE_LIBS_DIR = DATA_DIR / "py_libs"
PYPI_EDGE_TTS_JSON_URL = "https://pypi.org/pypi/edge-tts/json"
DEFAULT_CHECK_INTERVAL_SEC = 86400.0  # раз на 24 години
_MIN_ERROR_RECHECK_SEC = 600.0

_STATE_LOCK = threading.Lock()
_UPDATE_IN_PROGRESS = False
_LAST_ATTEMPT_MONO = 0.0
_EDGE_SUBMODULE_RELOAD_LOCK = threading.Lock()


def parse_version_tuple(version_str: str) -> Tuple[int, ...]:
    """Перетворює рядок версії (наприклад, '7.4.2') у кортеж чисел для порівняння."""
    clean = str(version_str or "").strip()
    if not clean:
        return ()
    core_part = re.split(r"[+\-a-zA-Z]", clean, maxsplit=1)[0].strip(".")
    parts = [int(p) for p in core_part.split(".") if p.isdigit()]
    return tuple(parts)


def _read_metadata_version(dist_info_dir: Path) -> str:
    meta_file = dist_info_dir / "METADATA"
    if not meta_file.is_file():
        return ""
    try:
        for line in meta_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("version:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        return ""
    return ""


def _inspect_override_dir_version(ver_dir: Path) -> str:
    if not (ver_dir / "edge_tts" / "__init__.py").is_file():
        return ""
    for dist_dir in ver_dir.glob("edge_tts-*.dist-info"):
        if dist_dir.is_dir():
            ver = _read_metadata_version(dist_dir)
            if ver:
                return ver
    version_py = ver_dir / "edge_tts" / "version.py"
    if version_py.is_file():
        try:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', version_py.read_text(encoding="utf-8", errors="ignore"))
            if m:
                return m.group(1).strip()
        except OSError:
            pass
    name = ver_dir.name
    return name[2:] if name.startswith("v_") else ""


def _get_base_installed_version() -> str:
    """Повертає версію edge-tts із системного середовища / бандла (без урахування EDGE_LIBS_DIR)."""
    libs_norm = os.path.normcase(os.path.abspath(str(EDGE_LIBS_DIR)))
    clean_path = [
        p for p in sys.path
        if not os.path.normcase(os.path.abspath(str(p))).startswith(libs_norm)
    ]
    try:
        for dist in importlib.metadata.distributions(path=clean_path):
            if str(dist.metadata.get("Name", "")).strip().lower() in ("edge-tts", "edge_tts"):
                return str(dist.version or "").strip()
    except Exception:
        pass
    return ""


def get_active_edge_tts_version() -> str:
    """Повертає поточну активну версію edge-tts (завантажену або з бандла)."""
    mod = sys.modules.get("edge_tts")
    if mod is not None:
        v = str(getattr(mod, "__version__", "") or "").strip()
        if v:
            return v
    try:
        return str(importlib.metadata.version("edge-tts") or "").strip()
    except Exception:
        pass
    return _get_base_installed_version()


def _cleanup_old_override_dirs(keep_dir: Optional[Path]) -> None:
    if not EDGE_LIBS_DIR.is_dir():
        return
    keep_resolved = os.path.normcase(os.path.abspath(str(keep_dir))) if keep_dir else ""
    for child in list(EDGE_LIBS_DIR.iterdir()):
        if not child.is_dir():
            continue
        if child.name.startswith("_tmp_") or (
            child.name.startswith("v_") and os.path.normcase(os.path.abspath(str(child))) != keep_resolved
        ):
            shutil.rmtree(child, ignore_errors=True)


def activate_local_edge_tts_override() -> Optional[str]:
    """
    Якщо в ``DATA_DIR/py_libs`` є версія ``edge-tts``, новіша за вбудовану,
    додає її на початок ``sys.path``. Повертає версію активного override або None.
    """
    if not EDGE_LIBS_DIR.is_dir():
        return None

    best_tuple: Tuple[int, ...] = ()
    best_ver = ""
    best_dir: Optional[Path] = None
    for child in EDGE_LIBS_DIR.iterdir():
        if not child.is_dir() or not child.name.startswith("v_"):
            continue
        ver = _inspect_override_dir_version(child)
        ver_t = parse_version_tuple(ver)
        if ver_t and ver_t > best_tuple:
            best_tuple = ver_t
            best_ver = ver
            best_dir = child

    base_ver = _get_base_installed_version()
    base_tuple = parse_version_tuple(base_ver)

    libs_norm = os.path.normcase(os.path.abspath(str(EDGE_LIBS_DIR)))
    sys.path[:] = [
        p for p in sys.path
        if not os.path.normcase(os.path.abspath(str(p))).startswith(libs_norm)
    ]

    if best_dir is not None and (not base_tuple or best_tuple > base_tuple):
        sys.path.insert(0, str(best_dir))
        importlib.invalidate_caches()
        _cleanup_old_override_dirs(best_dir)
        return best_ver

    _cleanup_old_override_dirs(None)
    return None


def _reload_edge_tts_if_safe() -> bool:
    """Перезавантажує модулі edge_tts у пам'яті, якщо зараз немає активного синтезу."""
    if "edge_tts" not in sys.modules:
        return True
    try:
        from core.tts._compat import tm_ns

        ns = tm_ns()
        mgr = getattr(ns, "tts_manager", None) if ns is not None else None
        if mgr is not None and getattr(mgr, "_is_synthesizing", False):
            return False
    except Exception:
        pass

    with _EDGE_SUBMODULE_RELOAD_LOCK:
        for name in [k for k in list(sys.modules) if k == "edge_tts" or k.startswith("edge_tts.")]:
            sys.modules.pop(name, None)
        importlib.invalidate_caches()
        try:
            importlib.import_module("edge_tts")
            return True
        except Exception:
            return False


def _select_pure_wheel(pypi_data: Dict[str, Any]) -> Tuple[str, str, str]:
    info = pypi_data.get("info") or {}
    latest_ver = str(info.get("version") or "").strip()
    urls = pypi_data.get("urls") or []
    for entry in urls:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("packagetype", "")).strip().lower() != "bdist_wheel":
            continue
        fname = str(entry.get("filename", "")).strip()
        if fname.endswith("-none-any.whl") and ("py3" in fname or "py2.py3" in fname):
            dl_url = str(entry.get("url") or "").strip()
            sha256 = str((entry.get("digests") or {}).get("sha256") or "").strip().lower()
            if dl_url:
                return latest_ver, dl_url, sha256
    return latest_ver, "", ""


def _extract_edge_wheel_bytes(wheel_bytes: bytes, target_ver: str) -> Path:
    EDGE_LIBS_DIR.mkdir(parents=True, exist_ok=True)
    stage_dir = EDGE_LIBS_DIR / f"_tmp_{target_ver}_{os.getpid()}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as zf:
            members = [
                m for m in zf.namelist()
                if (m.startswith("edge_tts/") or (m.startswith("edge_tts-") and ".dist-info/" in m))
                and not m.endswith("/")
                and ".." not in Path(m).parts
            ]
            if not any(m == "edge_tts/__init__.py" for m in members):
                raise RuntimeError("Downloaded edge-tts wheel is missing edge_tts/__init__.py")
            for member in members:
                dest = stage_dir / member
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)

        final_dir = EDGE_LIBS_DIR / f"v_{target_ver}"
        if final_dir.exists():
            shutil.rmtree(final_dir, ignore_errors=True)
        stage_dir.replace(final_dir)
        return final_dir
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise


def check_and_update_edge_tts(
    *,
    force: bool = False,
    min_interval_sec: float = DEFAULT_CHECK_INTERVAL_SEC,
) -> Tuple[bool, str]:
    """
    Перевіряє PyPI на наявність новішої версії ``edge-tts`` і завантажує її
    у ``DATA_DIR/py_libs`` без використання ``pip`` (працює навіть у `.exe`).

    Повертає ``(was_updated, current_or_new_version)``.
    """
    global _LAST_ATTEMPT_MONO

    activate_local_edge_tts_override()
    cur_ver = get_active_edge_tts_version()
    now_wall = time.time()
    now_mono = time.monotonic()

    if not force:
        last_wall = float(config.get("edge_tts_last_check_ts", 0.0) or 0.0)
        if last_wall > 0.0 and (now_wall - last_wall) < float(min_interval_sec):
            return False, cur_ver
    else:
        if _LAST_ATTEMPT_MONO > 0.0 and min_interval_sec > 0.0 and (now_mono - _LAST_ATTEMPT_MONO) < min_interval_sec:
            return False, cur_ver

    _LAST_ATTEMPT_MONO = now_mono

    proxies = None
    try:
        from core.proxy_helper import get_active_api_proxies

        proxies = get_active_api_proxies()
    except Exception:
        proxies = None

    resp = requests.get(
        PYPI_EDGE_TTS_JSON_URL,
        headers={"Accept": "application/json", "User-Agent": "SilentVoice-TTS"},
        proxies=proxies,
        timeout=(6.0, 12.0),
    )
    resp.raise_for_status()
    pypi_data = resp.json()
    if not isinstance(pypi_data, dict):
        return False, cur_ver

    config.set("edge_tts_last_check_ts", now_wall)

    latest_ver, wheel_url, expected_sha256 = _select_pure_wheel(pypi_data)
    cur_tuple = parse_version_tuple(cur_ver)
    latest_tuple = parse_version_tuple(latest_ver)

    if not wheel_url or not latest_tuple or (cur_tuple and latest_tuple <= cur_tuple):
        return False, cur_ver

    whl_resp = requests.get(
        wheel_url,
        headers={"User-Agent": "SilentVoice-TTS"},
        proxies=proxies,
        timeout=(8.0, 30.0),
    )
    whl_resp.raise_for_status()
    wheel_bytes = whl_resp.content
    if expected_sha256:
        actual_sha256 = hashlib.sha256(wheel_bytes).hexdigest().lower()
        if actual_sha256 != expected_sha256:
            raise RuntimeError(
                f"SHA-256 mismatch for edge-tts {latest_ver}: expected {expected_sha256}, got {actual_sha256}"
            )

    _extract_edge_wheel_bytes(wheel_bytes, latest_ver)
    activate_local_edge_tts_override()
    reloaded = _reload_edge_tts_if_safe()
    note = "активовано одразу" if reloaded else "буде активовано після перезапуску"
    print(f"[EdgeUpdater] Оновлено edge-tts: {cur_ver or 'none'} -> {latest_ver} ({note}).", flush=True)
    return True, latest_ver


def _should_auto_check_edge_tts() -> bool:
    if bool(config.get("edge_tts_enabled", True)):
        for item in config.get("online_items", []) or []:
            if isinstance(item, dict) and str(item.get("provider", "")).strip() == "edge":
                return bool(item.get("installed", False))
    for key in (
        "active_engine",
        "fallback_engine",
        "selection_reader_tts_engine",
        "twitch_chat_tts_engine",
    ):
        val = str(config.get(key, "") or "").strip()
        if val == "online:edge" or val == "edge_tts":
            return True
    return False


def schedule_edge_tts_auto_update(*, force: bool = False, only_if_used: bool = True) -> bool:
    """Запускає неблокуючу фонову перевірку та оновлення ``edge-tts``."""
    global _UPDATE_IN_PROGRESS

    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen":
        return False

    if only_if_used and not force and not _should_auto_check_edge_tts():
        return False

    with _STATE_LOCK:
        if _UPDATE_IN_PROGRESS:
            return False
        _UPDATE_IN_PROGRESS = True

    def _worker() -> None:
        global _UPDATE_IN_PROGRESS
        try:
            check_and_update_edge_tts(
                force=force,
                min_interval_sec=_MIN_ERROR_RECHECK_SEC if force else DEFAULT_CHECK_INTERVAL_SEC,
            )
        except Exception as exc:
            print(f"[EdgeUpdater] Не вдалося перевірити оновлення edge-tts: {exc}", flush=True)
        finally:
            with _STATE_LOCK:
                _UPDATE_IN_PROGRESS = False

    threading.Thread(target=_worker, daemon=True, name="EdgeTTSAutoUpdate").start()
    return True
