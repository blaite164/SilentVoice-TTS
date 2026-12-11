"""core/tts/installer.py — Фонове встановлення та видалення локальних моделей, Edge/Telethon та FFmpeg."""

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
from core.tts.specs import (
    ENGINE_SPECS,
    FFMPEG_DIR,
    FFMPEG_DOWNLOAD_URLS,
    FFMPEG_ENGINE_ID,
    FFMPEG_EXE,
    format_exception_message,
    is_ffmpeg_installed,
    translate_error_message,
)


class ModelInstallerMixin:
    def _install_pip_online_library(
        self,
        item_id: str,
        pip_package: Union[str, List[str]],
        import_name: str,
        display_name: str,
        step1_text: str,
        step2_text: str,
        config_flag: str = "installed",
    ) -> None:
        """Спільний фоновий інсталятор Python-бібліотек для онлайн-провайдерів (edge-tts, telethon)."""
        pkgs = [pip_package] if isinstance(pip_package, str) else list(pip_package)

        def _worker() -> None:
            try:
                self.download_progress.emit(item_id, 15, step1_text)
                updated_via_wheel = False
                if import_name == "edge_tts":
                    try:
                        from core.edge_updater import activate_local_edge_tts_override, check_and_update_edge_tts

                        activate_local_edge_tts_override()
                        _, _ver = check_and_update_edge_tts(force=True, min_interval_sec=0.0)
                        updated_via_wheel = bool(_ver)
                    except Exception:
                        updated_via_wheel = False
                if not updated_via_wheel and not getattr(sys, "frozen", False):
                    extra_kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
                    subprocess.run(
                        [sys.executable, "-m", "pip", "install", "--upgrade", *pkgs],
                        check=True,
                        capture_output=True,
                        **extra_kw,
                    )
                self.download_progress.emit(item_id, 75, step2_text)
                importlib.import_module(import_name)

                items: List[Dict[str, Any]] = list((tm_ns() or sys.modules[__name__]).config.get("online_items", []))
                for x in items:
                    if str(x.get("id")) == item_id:
                        x[config_flag] = True
                        break
                (tm_ns() or sys.modules[__name__]).config.set("online_items", items)

                self.download_progress.emit(item_id, 100, tr("tts.dl.installed", "Встановлено!"))
                self.model_status_changed.emit(f"online:{item_id}", True)
            except Exception as exc:
                raw_err = format_exception_message(exc)
                translated_err = translate_error_message(raw_err) or raw_err
                err_text = tr(
                    "tts.err.pkg_install_failed",
                    "Помилка встановлення {name}: {err}",
                    name=display_name,
                    err=translated_err,
                )
                print(f"\n[TTSManager] Помилка встановлення {display_name}: {raw_err}", file=sys.stderr, flush=True)
                self.download_failed.emit(item_id, tr("tts.dl.error_prefix", "Помилка: {err}", err=translated_err))
                self.error_occurred.emit(err_text)

        threading.Thread(target=_worker, daemon=True, name=f"Install_{import_name}_{item_id}").start()


    def install_edge_tts_library(self, item_id: str) -> None:
        """Встановлює та активує бібліотеку edge-tts для доданого блоку Microsoft Edge-TTS."""
        self._install_pip_online_library(
            item_id=item_id,
            pip_package="edge-tts",
            import_name="edge_tts",
            display_name="Microsoft Edge-TTS",
            step1_text=tr("tts.dl.edge_installing", "Встановлення бібліотеки edge-tts..."),
            step2_text=tr("tts.dl.edge_checking", "Перевірка модуля edge-tts..."),
        )


    def install_telethon_library(self, item_id: str) -> None:
        """Встановлює та активує бібліотеки telethon + qrcode для блоку Silero Bot (Telegram)."""
        self._install_pip_online_library(
            item_id=item_id,
            pip_package=["telethon", "pysocks", "qrcode"],
            import_name="telethon",
            display_name="Telethon (Telegram)",
            step1_text=tr("tg.dl.telethon_installing", "Встановлення бібліотеки Telethon..."),
            step2_text=tr("tg.dl.telethon_checking", "Перевірка модуля Telethon..."),
        )


    class _DownloadCancelledError(Exception):
        """Внутрішній виняток при скасуванні завантаження користувачем."""


    def cancel_download(self, engine_id: str) -> None:
        """Запитує негайну зупинку активного завантаження моделі."""
        ev = self._download_cancel_flags.get(engine_id)
        if ev is not None:
            ev.set()


    def is_downloading(self, engine_id: str) -> bool:
        with self._download_lock:
            return engine_id in self._downloading_engines


    def get_download_progress(self, engine_id: str) -> Optional[Tuple[int, str]]:
        with self._download_lock:
            return self._download_progress_state.get(engine_id)


    def download_engine_model(self, engine_id: str) -> None:
        """Запускає фонове завантаження/встановлення обраного движка з прогрес-баром."""
        with self._download_lock:
            if engine_id in self._downloading_engines:
                return
            self._downloading_engines.add(engine_id)
            ev = threading.Event()
            self._download_cancel_flags[engine_id] = ev
            self._download_progress_state[engine_id] = (1, tr("tts.dl.preparing", "Підготовка до встановлення..."))
        threading.Thread(
            target=self._download_worker,
            args=(engine_id, ev),
            daemon=True,
            name=f"Download_{engine_id}",
        ).start()


    def install_ffmpeg(self) -> None:
        """Завантажує та розпаковує ffmpeg.exe у data/engines/ffmpeg, якщо його немає в системі."""
        with self._download_lock:
            if FFMPEG_ENGINE_ID in self._downloading_engines:
                return
            self._downloading_engines.add(FFMPEG_ENGINE_ID)
            ev = threading.Event()
            self._download_cancel_flags[FFMPEG_ENGINE_ID] = ev
            self._download_progress_state[FFMPEG_ENGINE_ID] = (
                1,
                tr("tts.dl.ffmpeg_preparing", "Підготовка до встановлення FFmpeg..."),
            )
        threading.Thread(
            target=self._ffmpeg_install_worker,
            args=(ev,),
            daemon=True,
            name="Download_FFmpeg",
        ).start()


    def _ffmpeg_install_worker(self, cancel_event: threading.Event) -> None:
        def _check_cancel() -> None:
            if cancel_event.is_set() or not self._running:
                raise self._DownloadCancelledError("Cancelled by user")

        def _emit_progress(pct: int, label: str) -> None:
            with self._download_lock:
                self._download_progress_state[FFMPEG_ENGINE_ID] = (pct, label)
            self.download_progress.emit(FFMPEG_ENGINE_ID, pct, label)

        def _cleanup_parts() -> None:
            if (tm_ns() or sys.modules[__name__]).FFMPEG_DIR.exists():
                for part_f in (tm_ns() or sys.modules[__name__]).FFMPEG_DIR.glob("*.part"):
                    try:
                        part_f.unlink(missing_ok=True)
                    except OSError:
                        pass
                for tmp_f in (tm_ns() or sys.modules[__name__]).FFMPEG_DIR.glob("*.tmp"):
                    try:
                        tmp_f.unlink(missing_ok=True)
                    except OSError:
                        pass

        self._active_downloads += 1
        zip_path = (tm_ns() or sys.modules[__name__]).FFMPEG_DIR / "ffmpeg.zip"
        try:
            _check_cancel()
            if (tm_ns() or sys.modules[__name__]).is_ffmpeg_installed():
                _emit_progress(100, tr("tts.dl.installed", "Встановлено!"))
                self.model_status_changed.emit(FFMPEG_ENGINE_ID, True)
                return

            (tm_ns() or sys.modules[__name__]).FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
            _emit_progress(2, tr("tts.dl.ffmpeg_downloading", "Завантаження FFmpeg..."))

            last_exc: Optional[Exception] = None
            downloaded = False
            for url in FFMPEG_DOWNLOAD_URLS:
                _check_cancel()
                try:
                    self._download_url_with_progress(
                        url,
                        zip_path,
                        FFMPEG_ENGINE_ID,
                        2,
                        84,
                        tr("tts.dl.ffmpeg_downloading", "Завантаження FFmpeg..."),
                        cancel_event=cancel_event,
                    )
                    downloaded = True
                    break
                except self._DownloadCancelledError:
                    raise
                except Exception as exc:
                    last_exc = exc
                    zip_path.unlink(missing_ok=True)
                    _cleanup_parts()

            if not downloaded:
                raise last_exc or RuntimeError(
                    tr("tts.err.file_download_failed", "Не вдалося завантажити файл {name}", name="ffmpeg.zip")
                )

            _check_cancel()
            _emit_progress(90, tr("tts.dl.ffmpeg_extracting", "Розпакування ffmpeg.exe..."))
            tmp_exe = (tm_ns() or sys.modules[__name__]).FFMPEG_DIR / "ffmpeg.exe.tmp"
            extracted = False
            import zipfile

            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    if Path(member.filename).name.lower() == "ffmpeg.exe":
                        with zf.open(member, "r") as src, open(tmp_exe, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        extracted = True
                        break
            zip_path.unlink(missing_ok=True)
            if not extracted or not tmp_exe.is_file() or tmp_exe.stat().st_size < 1_000_000:
                tmp_exe.unlink(missing_ok=True)
                raise RuntimeError("Downloaded archive does not contain a valid ffmpeg.exe")
            os.replace(tmp_exe, (tm_ns() or sys.modules[__name__]).FFMPEG_EXE)

            # Clear cached audio so previously OLA-processed phrases re-render cleanly with FFmpeg.
            self._audio_cache.clear()
            _emit_progress(100, tr("tts.dl.installed", "Встановлено!"))
            self.model_status_changed.emit(FFMPEG_ENGINE_ID, True)
        except self._DownloadCancelledError:
            zip_path.unlink(missing_ok=True)
            _cleanup_parts()
            self.download_cancelled.emit(FFMPEG_ENGINE_ID)
            self.status_changed.emit(tr("tts.dl.cancelled", "Завантаження скасовано"))
        except Exception as exc:
            zip_path.unlink(missing_ok=True)
            _cleanup_parts()
            if cancel_event.is_set():
                self.download_cancelled.emit(FFMPEG_ENGINE_ID)
                self.status_changed.emit(tr("tts.dl.cancelled", "Завантаження скасовано"))
                return
            raw_err = format_exception_message(exc)
            translated_err = translate_error_message(raw_err) or raw_err
            err_text = tr(
                "tts.err.model_install_failed",
                "Помилка встановлення {title}: {err}",
                title="FFmpeg",
                err=translated_err,
            )
            print(f"\n[TTSManager] Помилка встановлення FFmpeg: {raw_err}", file=sys.stderr, flush=True)
            self.download_failed.emit(FFMPEG_ENGINE_ID, tr("tts.dl.error_prefix", "Помилка: {err}", err=translated_err))
            self.error_occurred.emit(err_text)
        finally:
            self._active_downloads = max(0, self._active_downloads - 1)
            with self._download_lock:
                self._downloading_engines.discard(FFMPEG_ENGINE_ID)
                self._download_cancel_flags.pop(FFMPEG_ENGINE_ID, None)


    def delete_engine_model(self, engine_id: str) -> None:
        """Видаляє локальні файли обраного движка з папки data/engines/<engine_id>."""
        eng_dir = (tm_ns() or sys.modules[__name__]).ENGINES_DIR / engine_id
        try:
            with self._model_lock:
                worker = getattr(self, "_local_worker", None)
                remote = getattr(self, "_remote_loaded_engines", None)
                if engine_id in ("piper", "silero", "holos", "teratts") and worker is not None and worker.is_running():
                    worker.unload(engine_id)
                    if remote is not None:
                        remote.discard(engine_id)
                    # Якщо у Windows файл ще тримається завантаженим рантаймом у воркері — закриваємо процес воркера
                    if not remote or engine_id in worker.loaded_engines():
                        worker.shutdown()
                        if remote is not None:
                            remote.clear()
                if engine_id == "piper":
                    self._piper_cache.clear()
                elif engine_id == "silero":
                    self._release_silero_cache_locked()
                elif engine_id == "holos":
                    self._holos_model = None
                elif engine_id == "teratts":
                    for obj in (
                        getattr(self._teratts_accent, "accents", None),
                        getattr(getattr(self._teratts_model, "tokenizer", None), "dic", None),
                    ):
                        if obj is not None and hasattr(obj, "close"):
                            obj.close()
                    self._teratts_accent = None
                    self._teratts_model = None
                elif engine_id == "omnivoice":
                    from core.omnivoice_tts import shutdown_omnivoice_tts
                    shutdown_omnivoice_tts()
                elif engine_id in ("qwen3_tts", "zonos3_mini", "kokoro_82m", "soprano_1_1"):
                    from core.llama_tts import shutdown_llama_tts
                    shutdown_llama_tts()
                    if engine_id == "kokoro_82m":
                        from core.kokoro_onnx_tts import kokoro_onnx_engine
                        kokoro_onnx_engine.unload()
                self._warmed_models = {item for item in self._warmed_models if item[0] != engine_id}

            if threading.current_thread() is threading.main_thread():
                gc.collect()

            delete_err: Optional[Exception] = None
            if eng_dir.exists():
                for attempt in range(4):
                    try:
                        (tm_ns() or sys.modules[__name__]).shutil.rmtree(eng_dir)
                        delete_err = None
                        break
                    except OSError as exc:
                        delete_err = exc
                        if threading.current_thread() is threading.main_thread():
                            gc.collect()
                        if attempt < 3:
                            (tm_ns() or sys.modules[__name__]).time.sleep(0.1)
                if eng_dir.exists():
                    (tm_ns() or sys.modules[__name__]).shutil.rmtree(eng_dir, ignore_errors=True)
            if engine_id in ("qwen3_tts", "zonos3_mini", "kokoro_82m", "soprano_1_1"):
                from core.llama_tts import LLAMA_TTS_DIR, is_any_llama_tts_installed
                if not is_any_llama_tts_installed() and LLAMA_TTS_DIR.exists():
                    (tm_ns() or sys.modules[__name__]).shutil.rmtree(LLAMA_TTS_DIR, ignore_errors=True)
            elif engine_id == "omnivoice":
                from core.omnivoice_tts import OMNIVOICE_RUNTIME_DIR, OMNIVOICE_WHISPER_DIR
                for extra_dir in (OMNIVOICE_RUNTIME_DIR, OMNIVOICE_WHISPER_DIR):
                    if extra_dir.exists():
                        (tm_ns() or sys.modules[__name__]).shutil.rmtree(extra_dir, ignore_errors=True)

            if self.is_engine_installed(engine_id):
                self.model_status_changed.emit(engine_id, True)
                err_msg = delete_err or OSError("Model files are still locked and could not be removed.")
                self.error_occurred.emit(
                    tr("tts.err.model_delete_failed", "Не вдалося видалити модель {id}: {err}", id=engine_id, err=err_msg)
                )
                return

            self.model_status_changed.emit(engine_id, False)
            self.status_changed.emit(tr("tts.status.model_deleted", "Модель {title} видалено.", title=ENGINE_SPECS.get(engine_id, {}).get("title", engine_id)))
        except Exception as exc:
            self.error_occurred.emit(tr("tts.err.model_delete_failed", "Не вдалося видалити модель {id}: {err}", id=engine_id, err=exc))


    def _resolve_active_proxies_dict(self) -> Optional[Dict[str, str]]:
        """Повертає словник активного проксі (кастомного або системного)."""
        custom_px = str((tm_ns() or sys.modules[__name__]).config.get("custom_proxy_url", "") or "").strip()
        if custom_px:
            return self._format_proxy_dict(custom_px)
        return (tm_ns() or sys.modules[__name__]).get_active_api_proxies()


    def _download_worker(self, engine_id: str, cancel_event: Optional[threading.Event] = None) -> None:
        spec = ENGINE_SPECS.get(engine_id)
        if not spec:
            return
        eng_dir = (tm_ns() or sys.modules[__name__]).ENGINES_DIR / engine_id
        eng_dir.mkdir(parents=True, exist_ok=True)
        cancel_evt = cancel_event or self._download_cancel_flags.setdefault(engine_id, threading.Event())

        def _check_cancel() -> None:
            if cancel_evt.is_set() or not self._running:
                raise self._DownloadCancelledError("Cancelled by user")

        def _emit_progress(pct: int, label: str) -> None:
            with self._download_lock:
                self._download_progress_state[engine_id] = (pct, label)
            self.download_progress.emit(engine_id, pct, label)

        def _dl_simple(url: str, dest: Path, eid: str, bpct: int, spct: int, lbl: str) -> None:
            self._download_url_with_progress(
                url,
                dest,
                eid,
                bpct,
                spct,
                lbl,
                cancel_event=cancel_evt,
            )

        install_succeeded = False
        self._active_downloads += 1
        try:
            _check_cancel()
            # A second click or a stale install action should never rewrite live model files.
            ready_marker = eng_dir / "ready.marker"
            if engine_id == "teratts" and ready_marker.exists():
                self.model_status_changed.emit(engine_id, True)
                return
            if engine_id == "holos" and self.is_engine_installed(engine_id):
                self.model_status_changed.emit(engine_id, True)
                return
            _emit_progress(2, tr("tts.dl.preparing", "Підготовка до встановлення..."))

            if "files" in spec:
                files = self.get_files_for_engine(engine_id)
                if not files:
                    raise RuntimeError(tr("tts.err.no_voices_for_lang", "Модель {title} не має голосів для обраної мови.", title=spec["title"]))
                total_files = len(files)
                for idx, (fname, url) in enumerate(files):
                    _check_cancel()
                    dest = eng_dir / fname
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    base_pct = int((idx / total_files) * 100)
                    span_pct = int(100 / total_files)
                    self._download_url_with_progress(
                        url,
                        dest,
                        engine_id,
                        base_pct,
                        span_pct,
                        tr("tts.dl.file_progress", "Завантаження {fname} ({idx}/{total})...", fname=fname, idx=idx + 1, total=total_files),
                        cancel_event=cancel_evt,
                    )
                if engine_id == "holos":
                    required = ("encoder.onnx", "prosody.onnx", "decoder.onnx", "holos_onnx.json", "voices.npz")
                    bundle_dir = eng_dir / "onnx"
                    if not all((bundle_dir / name).is_file() for name in required):
                        raise IOError("HolosTTS ONNX FP32 bundle is incomplete")
                    # Keep the old model files until the replacement bundle is complete.
                    (eng_dir / "ready.marker").write_text("onnx-fp32", encoding="utf-8")
                    (tm_ns() or sys.modules[__name__]).shutil.rmtree(eng_dir / "onnx-int8", ignore_errors=True)
                    for legacy_name in ("holos.pt", "voices.pt"):
                        (eng_dir / legacy_name).unlink(missing_ok=True)
            elif engine_id == "teratts":
                ruaccent_dir = eng_dir / "ruaccent"
                ruaccent_dir.mkdir(parents=True, exist_ok=True)

                # Збираємо повний перелік файлів через HF Tree API (із підтримкою дзеркала hf-mirror.com),
                # щоб завантажувати кожен файл із живим прогрес-баром, швидкістю, проксі та миттєвим скасуванням.
                def _hf_list_files(repo_id: str, subpath: str) -> List[str]:
                    _check_cancel()
                    bases = ["https://huggingface.co"]
                    if bool((tm_ns() or sys.modules[__name__]).config.get("use_download_bypass", True)):
                        bases.append("https://hf-mirror.com")
                    custom_px = str((tm_ns() or sys.modules[__name__]).config.get("custom_proxy_url", "") or "").strip()
                    px = self._format_proxy_dict(custom_px) if custom_px else (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
                    last_e: Optional[Exception] = None
                    for base_api in bases:
                        _check_cancel()
                        api_url = f"{base_api}/api/models/{repo_id}/tree/main/{subpath}".rstrip("/")
                        try:
                            r = (tm_ns() or sys.modules[__name__]).requests.get(api_url, proxies=px, timeout=10.0)
                            if r.status_code == 200:
                                return [
                                    str(item.get("path", ""))
                                    for item in r.json()
                                    if isinstance(item, dict) and item.get("type") == "file" and item.get("path")
                                ]
                        except Exception as exc:
                            last_e = exc
                    if last_e is not None:
                        raise last_e
                    return []

                _emit_progress(4, tr("tts.dl.teratts_dicts", "Завантаження TeraTTS та словників..."))
                download_tasks: List[Tuple[str, Path, str]] = []

                ra_subpaths = (
                    "nn/nn_accent",
                    "nn/nn_stress_usage_predictor",
                    "nn/nn_yo_homograph_resolver",
                    "dictionary",
                    "nn/nn_omograph/turbo",
                )
                for sp in ra_subpaths:
                    for rel_path in _hf_list_files("ruaccent/accentuator", sp):
                        dest_p = ruaccent_dir / rel_path
                        if not dest_p.exists() or dest_p.stat().st_size == 0:
                            url = f"https://huggingface.co/ruaccent/accentuator/resolve/main/{rel_path}"
                            download_tasks.append((url, dest_p, Path(rel_path).name))

                tera_model_dir = eng_dir / "TeraTTS" / "natasha-g2p-vits"
                for rel_path in _hf_list_files("TeraTTS/natasha-g2p-vits", "exported"):
                    if rel_path.endswith((".txt", ".onnx", ".json")):
                        dest_p = tera_model_dir / rel_path
                        if not dest_p.exists() or dest_p.stat().st_size == 0:
                            url = f"https://huggingface.co/TeraTTS/natasha-g2p-vits/resolve/main/{rel_path}"
                            download_tasks.append((url, dest_p, Path(rel_path).name))

                total_files = max(1, len(download_tasks))
                for idx, (url, dest_p, short_name) in enumerate(download_tasks):
                    _check_cancel()
                    dest_p.parent.mkdir(parents=True, exist_ok=True)
                    base_pct = 5 + int((idx / total_files) * 90)
                    span_pct = max(1, int(90 / total_files))
                    self._download_url_with_progress(
                        url,
                        dest_p,
                        engine_id,
                        base_pct,
                        span_pct,
                        tr("tts.dl.file_progress", "Завантаження {fname} ({idx}/{total})...", fname=short_name, idx=idx + 1, total=total_files),
                        cancel_event=cancel_evt,
                    )

                _check_cancel()
                _emit_progress(96, tr("tts.dl.teratts_model", "Індексація словників TeraTTS..."))
                acc_loaded, tts_loaded = self._load_teratts_fast(eng_dir)
                with self._model_lock:
                    self._teratts_accent = acc_loaded
                    self._teratts_model = tts_loaded
                _check_cancel()
                (eng_dir / "ready.marker").write_text("ok", encoding="utf-8")
            elif engine_id == "qwen3_tts":
                from core.checksums import verify_file_sha256
                from core.llama_tts import (
                    QWEN3_LEGACY_MODEL_FILES,
                    QWEN3_MMPROJ_FILE,
                    QWEN3_MMPROJ_URL,
                    QWEN3_RUACCENT_DIR,
                    get_qwen3_model_spec,
                    install_llama_tts_runtime,
                    is_qwen3_ruaccent_installed,
                    warmup_qwen3_tts,
                )

                cur_lang = self._current_lang()
                px_dict = self._resolve_active_proxies_dict()
                q_spec = get_qwen3_model_spec(lang=cur_lang)
                model_file = q_spec["file"]
                model_url = q_spec["url"]
                model_sha256 = str(q_spec.get("sha256") or "").strip().lower()

                # Видаляємо лише застарілі кванти (Q5_K_M / Q4_K_M), зберігаючи Base-Q8_0 і RU-Stress-Q8_0 поруч
                for old_name in QWEN3_LEGACY_MODEL_FILES:
                    try:
                        (eng_dir / old_name).unlink(missing_ok=True)
                    except OSError:
                        pass

                install_llama_tts_runtime(
                    engine_id=engine_id,
                    progress_cb=_emit_progress,
                    download_fn=_dl_simple,
                    cancel_check=_check_cancel,
                    proxies=px_dict,
                )
                need_ruaccent = (cur_lang == "ru") and (not is_qwen3_ruaccent_installed())
                model_span = 40 if need_ruaccent else 45
                mmproj_span = 22 if need_ruaccent else 29
                downloads = [
                    (model_url, eng_dir / model_file, model_file, 25, model_span, model_sha256),
                    (QWEN3_MMPROJ_URL, eng_dir / QWEN3_MMPROJ_FILE, QWEN3_MMPROJ_FILE, 25 + model_span, mmproj_span, ""),
                ]
                for idx, (url, dest_f, fname, bpct, spct, expected_sha) in enumerate(downloads, start=1):
                    _check_cancel()
                    if not dest_f.exists() or dest_f.stat().st_size == 0:
                        _dl_simple(
                            url,
                            dest_f,
                            engine_id,
                            bpct,
                            spct,
                            tr(
                                "tts.dl.file_progress",
                                "Завантаження {fname} ({idx}/{total})...",
                                fname=fname,
                                idx=idx,
                                total=len(downloads),
                            ),
                        )
                    if expected_sha and dest_f.exists():
                        verify_file_sha256(dest_f, expected_sha, label=fname, unlink_on_error=True)

                if need_ruaccent:
                    ruaccent_dir = QWEN3_RUACCENT_DIR
                    ruaccent_dir.mkdir(parents=True, exist_ok=True)

                    def _hf_list_ra_files(subpath: str) -> List[str]:
                        _check_cancel()
                        bases = ["https://huggingface.co"]
                        if bool((tm_ns() or sys.modules[__name__]).config.get("use_download_bypass", True)):
                            bases.append("https://hf-mirror.com")
                        last_e: Optional[Exception] = None
                        for base_api in bases:
                            _check_cancel()
                            api_url = f"{base_api}/api/models/ruaccent/accentuator/tree/main/{subpath}".rstrip("/")
                            try:
                                r = (tm_ns() or sys.modules[__name__]).requests.get(api_url, proxies=px_dict, timeout=10.0)
                                if r.status_code == 200:
                                    return [
                                        str(item.get("path", ""))
                                        for item in r.json()
                                        if isinstance(item, dict) and item.get("type") == "file" and item.get("path")
                                    ]
                            except Exception as exc:
                                last_e = exc
                        if last_e is not None:
                            raise last_e
                        return []

                    _emit_progress(87, tr("tts.dl.qwen3_ruaccent", "Завантаження словників RUAccent..."))
                    ra_tasks: List[Tuple[str, Path, str]] = []
                    for sp in (
                        "nn/nn_accent",
                        "nn/nn_stress_usage_predictor",
                        "nn/nn_yo_homograph_resolver",
                        "dictionary",
                        "nn/nn_omograph/turbo",
                    ):
                        for rel_path in _hf_list_ra_files(sp):
                            dest_p = ruaccent_dir / rel_path
                            if not dest_p.exists() or dest_p.stat().st_size == 0:
                                url = f"https://huggingface.co/ruaccent/accentuator/resolve/main/{rel_path}"
                                ra_tasks.append((url, dest_p, Path(rel_path).name))

                    total_ra = max(1, len(ra_tasks))
                    for idx, (url, dest_p, short_name) in enumerate(ra_tasks):
                        _check_cancel()
                        dest_p.parent.mkdir(parents=True, exist_ok=True)
                        bpct = 87 + int((idx / total_ra) * 10)
                        spct = max(1, int(10 / total_ra))
                        self._download_url_with_progress(
                            url,
                            dest_p,
                            engine_id,
                            bpct,
                            spct,
                            tr("tts.dl.file_progress", "Завантаження {fname} ({idx}/{total})...", fname=short_name, idx=idx + 1, total=total_ra),
                            cancel_event=cancel_evt,
                        )

                    _check_cancel()
                    db_acc = ruaccent_dir / "accents_cache.sqlite"
                    acc_gz = ruaccent_dir / "dictionary" / "accents.json.gz"
                    if (not db_acc.exists() or db_acc.stat().st_size == 0) and acc_gz.exists():
                        from core.tts.engines.teratts import TeraTTSEngine
                        with gzip.open(str(acc_gz)) as f:
                            TeraTTSEngine.build_sqlite_kv(db_acc, json.load(f).items())

                if str((tm_ns() or sys.modules[__name__]).config.get("active_engine", "") or "").strip() == "qwen3_tts":
                    warmup_qwen3_tts(lang=cur_lang)
            elif engine_id == "kokoro_82m":
                from core.llama_tts import (
                    get_llama_engine_downloads,
                    install_llama_tts_runtime,
                    resolve_kokoro_device,
                    warmup_llama_tts,
                )

                if resolve_kokoro_device() == "cpu":
                    from core.kokoro_onnx_tts import KOKORO_ONNX_DIR, KOKORO_ONNX_DOWNLOAD_FILES

                    KOKORO_ONNX_DIR.mkdir(parents=True, exist_ok=True)
                    total_files = len(KOKORO_ONNX_DOWNLOAD_FILES)
                    for idx, (fname, url, bpct, spct) in enumerate(KOKORO_ONNX_DOWNLOAD_FILES, start=1):
                        _check_cancel()
                        dest_f = KOKORO_ONNX_DIR / fname
                        if not dest_f.exists() or dest_f.stat().st_size == 0:
                            _dl_simple(
                                url,
                                dest_f,
                                engine_id,
                                bpct,
                                spct,
                                tr(
                                    "tts.dl.file_progress",
                                    "Завантаження {fname} ({idx}/{total})...",
                                    fname=fname,
                                    idx=idx,
                                    total=total_files,
                                ),
                            )
                else:
                    px_dict = self._resolve_active_proxies_dict()
                    install_llama_tts_runtime(
                        engine_id=engine_id,
                        progress_cb=_emit_progress,
                        download_fn=_dl_simple,
                        cancel_check=_check_cancel,
                        proxies=px_dict,
                    )
                    downloads = get_llama_engine_downloads(engine_id, lang=self._current_lang())
                    for idx, (url, dest_f, fname, bpct, spct) in enumerate(downloads, start=1):
                        _check_cancel()
                        dest_f.parent.mkdir(parents=True, exist_ok=True)
                        if not dest_f.exists() or dest_f.stat().st_size == 0:
                            _dl_simple(
                                url,
                                dest_f,
                                engine_id,
                                bpct,
                                spct,
                                tr(
                                    "tts.dl.file_progress",
                                    "Завантаження {fname} ({idx}/{total})...",
                                    fname=fname,
                                    idx=idx,
                                    total=len(downloads),
                                ),
                            )
                    if str((tm_ns() or sys.modules[__name__]).config.get("active_engine", "") or "").strip() == engine_id:
                        warmup_llama_tts(engine_id, lang=self._current_lang())
            elif engine_id in ("zonos3_mini", "soprano_1_1"):
                from core.llama_tts import (
                    get_llama_engine_downloads,
                    install_llama_tts_runtime,
                    warmup_llama_tts,
                )

                px_dict = self._resolve_active_proxies_dict()
                install_llama_tts_runtime(
                    engine_id=engine_id,
                    progress_cb=_emit_progress,
                    download_fn=_dl_simple,
                    cancel_check=_check_cancel,
                    proxies=px_dict,
                )
                downloads = get_llama_engine_downloads(engine_id, lang=self._current_lang())
                for idx, (url, dest_f, fname, bpct, spct) in enumerate(downloads, start=1):
                    _check_cancel()
                    dest_f.parent.mkdir(parents=True, exist_ok=True)
                    if not dest_f.exists() or dest_f.stat().st_size == 0:
                        _dl_simple(
                            url,
                            dest_f,
                            engine_id,
                            bpct,
                            spct,
                            tr(
                                "tts.dl.file_progress",
                                "Завантаження {fname} ({idx}/{total})...",
                                fname=fname,
                                idx=idx,
                                total=len(downloads),
                            ),
                        )
                if str((tm_ns() or sys.modules[__name__]).config.get("active_engine", "") or "").strip() == engine_id:
                    warmup_llama_tts(engine_id, lang=self._current_lang())
            elif engine_id == "omnivoice":
                from core.omnivoice_tts import (
                    OMNIVOICE_QUANT_SPECS,
                    get_omnivoice_quant_spec,
                    get_omnivoice_weight_downloads,
                    install_omnivoice_runtime,
                    install_omnivoice_whisper,
                    warmup_omnivoice_tts,
                )

                px_dict = self._resolve_active_proxies_dict()
                q_spec = get_omnivoice_quant_spec()
                keep_files = {q_spec["base_file"], q_spec["codec_file"]}
                for spec_item in OMNIVOICE_QUANT_SPECS.values():
                    for fname_key in ("base_file", "codec_file"):
                        old_f = spec_item[fname_key]
                        if old_f not in keep_files:
                            try:
                                (eng_dir / old_f).unlink(missing_ok=True)
                            except OSError:
                                pass

                install_omnivoice_runtime(
                    engine_id=engine_id,
                    progress_cb=_emit_progress,
                    download_fn=_dl_simple,
                    cancel_check=_check_cancel,
                    proxies=px_dict,
                )
                install_omnivoice_whisper(
                    engine_id=engine_id,
                    progress_cb=_emit_progress,
                    download_fn=_dl_simple,
                    cancel_check=_check_cancel,
                    proxies=px_dict,
                )
                downloads = get_omnivoice_weight_downloads()
                for idx, (url, dest_f, fname, bpct, spct) in enumerate(downloads, start=1):
                    _check_cancel()
                    dest_f.parent.mkdir(parents=True, exist_ok=True)
                    if not dest_f.exists() or dest_f.stat().st_size == 0:
                        _dl_simple(
                            url,
                            dest_f,
                            engine_id,
                            bpct,
                            spct,
                            tr(
                                "tts.dl.file_progress",
                                "Завантаження {fname} ({idx}/{total})...",
                                fname=fname,
                                idx=idx,
                                total=len(downloads),
                            ),
                        )
                if str((tm_ns() or sys.modules[__name__]).config.get("active_engine", "") or "").strip() == "omnivoice":
                    warmup_omnivoice_tts(lang=self._current_lang())

            _emit_progress(100, tr("tts.dl.installed", "Встановлено!"))
            self.model_status_changed.emit(
                engine_id,
                self.is_engine_installed(engine_id) if engine_id == "kokoro_82m" else True,
            )
            install_succeeded = True
        except self._DownloadCancelledError:
            for part_f in list(eng_dir.rglob("*.part")) + list(eng_dir.rglob("*.part.meta")):
                try:
                    part_f.unlink(missing_ok=True)
                except Exception:
                    pass
            print(f"[TTSManager] Завантаження {spec['title']} скасовано користувачем.", flush=True)
            self.download_cancelled.emit(engine_id)
            self.status_changed.emit(tr("tts.dl.cancelled", "Завантаження скасовано"))
        except Exception as exc:
            if cancel_evt.is_set():
                for part_f in list(eng_dir.rglob("*.part")) + list(eng_dir.rglob("*.part.meta")):
                    try:
                        part_f.unlink(missing_ok=True)
                    except Exception:
                        pass
                self.download_cancelled.emit(engine_id)
                self.status_changed.emit(tr("tts.dl.cancelled", "Завантаження скасовано"))
                return
            raw_err = format_exception_message(exc)
            translated_err = translate_error_message(raw_err) or raw_err
            err_text = tr("tts.err.model_install_failed", "Помилка встановлення {title}: {err}", title=spec["title"], err=translated_err)
            print(f"\n[TTSManager] Оригінал помилки ({spec['title']}): {raw_err}", file=sys.stderr)
            print(f"[TTSManager] Переклад ({get_ui_language()}): {err_text}", file=sys.stderr)
            import traceback

            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
            self.download_failed.emit(engine_id, tr("tts.dl.error_prefix", "Помилка: {err}", err=translated_err))
            self.error_occurred.emit(err_text)
        finally:
            self._active_downloads = max(0, self._active_downloads - 1)
            with self._download_lock:
                self._downloading_engines.discard(engine_id)
                self._download_cancel_flags.pop(engine_id, None)
            if install_succeeded:
                self.schedule_smart_warmup(0.35, "post_install")
