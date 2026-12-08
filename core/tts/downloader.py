"""core/tts/downloader.py — Багатопотокове завантаження файлів, докачка та Multi-Proxy Swarm."""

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

concurrent = type("_ConcurrentProxy", (), {"futures": lazy_module("concurrent.futures")})()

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


class HttpDownloaderMixin:
    @staticmethod
    def _parse_content_range_total(content_range: str) -> int:
        if not content_range or "/" not in content_range:
            return 0
        tail = content_range.rsplit("/", 1)[-1].strip()
        if tail.isdigit():
            return int(tail)
        return 0


    def _build_candidate_urls(self, url: str, bypass_enabled: bool) -> List[str]:
        urls_to_try = [url]
        if url.endswith("/v3_de.pt"):
            for de_m in (
                "https://huggingface.co/maerkeov/silero-tts-de/resolve/main/v3_de.pt",
                "https://hf-mirror.com/maerkeov/silero-tts-de/resolve/main/v3_de.pt",
            ):
                if de_m not in urls_to_try:
                    urls_to_try.append(de_m)
        # Офіційне дзеркало GitLab Generic Packages для бінарників OmniVoice Runtime
        m_ov = re.match(
            r"^https://github\.com/blaite164/SilentVoice-TTS/releases/download/omnivoice-runtime-v?([^/]+)/([^/?#]+)$",
            url,
            re.IGNORECASE,
        )
        if m_ov:
            ov_ver, ov_asset = m_ov.group(1), m_ov.group(2)
            gl_mirror = (
                f"https://gitlab.com/api/v4/projects/blaite164%2Fsilentvoice-tts"
                f"/packages/generic/omnivoice-runtime/{ov_ver}/{ov_asset}"
            )
            if gl_mirror not in urls_to_try:
                urls_to_try.append(gl_mirror)
        if bypass_enabled:
            if "huggingface.co/" in url:
                mirror_url = url.replace("https://huggingface.co/", "https://hf-mirror.com/")
                if mirror_url not in urls_to_try:
                    urls_to_try.append(mirror_url)
            elif "github.com/" in url and "/releases/download/" in url:
                for gh_mirror in (
                    f"https://gh-proxy.com/{url}",
                    f"https://ghfast.top/{url}",
                ):
                    if gh_mirror not in urls_to_try:
                        urls_to_try.append(gh_mirror)
        return urls_to_try


    def _race_candidate_urls(
        self,
        urls: List[str],
        cancel_event: Optional[threading.Event] = None,
    ) -> List[str]:
        """
        Одночасно перевіряє швидкість основного сервера та дзеркал на фрагменті (до 256 КБ / ~1.8 с),
        зберігає розмір файлу й фінальний CDN-URL (без зайвого 302) і ставить найшвидший сервер першим.
        """
        if len(urls) <= 1:
            return list(urls)
        is_pt = urllib.parse.urlparse(urls[0]).path.lower().endswith(".pt")
        scored: List[Tuple[float, int, str]] = []
        failed: List[Tuple[int, str]] = []
        lock = threading.Lock()
        probe_bytes = 262144

        def _probe_one(idx_and_url: Tuple[int, str]) -> None:
            idx, u = idx_and_url
            if cancel_event is not None and cancel_event.is_set():
                return
            t0 = time.monotonic()
            resp = None
            try:
                resp = (tm_ns() or sys.modules[__name__]).requests.get(
                    u,
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Range": f"bytes=0-{probe_bytes - 1}",
                        "Accept-Encoding": "identity",
                    },
                    stream=True,
                    timeout=(2.5, 2.5),
                )
                if resp.status_code not in (200, 206):
                    with lock:
                        failed.append((idx, u))
                        self._url_probe_meta[u] = {"ok": False, "ts": time.monotonic()}
                    return
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    with lock:
                        failed.append((idx, u))
                        self._url_probe_meta[u] = {"ok": False, "ts": time.monotonic()}
                    return
                supports_range = resp.status_code == 206
                total_sz = (
                    self._parse_content_range_total(resp.headers.get("Content-Range", ""))
                    if supports_range
                    else 0
                )
                resolved_u = str(getattr(resp, "url", "") or u)
                t_first_chunk: Optional[float] = None
                first_chunk_len = 0
                sample = bytearray()
                for chunk in resp.iter_content(chunk_size=32768):
                    if cancel_event is not None and cancel_event.is_set():
                        return
                    if not chunk:
                        continue
                    need = probe_bytes - len(sample)
                    if need > 0:
                        part = chunk[:need]
                        sample.extend(part)
                        if t_first_chunk is None:
                            t_first_chunk = time.monotonic()
                            first_chunk_len = len(part)
                    if len(sample) >= probe_bytes or (time.monotonic() - t0) > 1.8:
                        break
                if len(sample) < 512 or (is_pt and bytes(sample[:2]) != b"PK"):
                    with lock:
                        failed.append((idx, u))
                        self._url_probe_meta[u] = {"ok": False, "ts": time.monotonic()}
                    return
                t_end = time.monotonic()
                total_elapsed = max(0.05, t_end - t0)
                effective_bps = len(sample) / total_elapsed
                bytes_after_first = len(sample) - first_chunk_len
                if t_first_chunk is not None and bytes_after_first >= 65536 and (t_end - t_first_chunk) >= 0.10:
                    sustained_bps = bytes_after_first / (t_end - t_first_chunk)
                    speed_bps = 0.6 * sustained_bps + 0.4 * effective_bps
                else:
                    speed_bps = effective_bps
                # Якщо основний сервер уже швидкий (>= 500 КБ/с), даємо йому невелику перевагу 15%
                effective_score = speed_bps * 1.15 if (idx == 0 and speed_bps >= 500 * 1024) else speed_bps
                with lock:
                    scored.append((effective_score, -idx, u))
                    self._url_probe_meta[u] = {
                        "ok": True,
                        "ts": time.monotonic(),
                        "total": total_sz if supports_range else 0,
                        "resolved_url": resolved_u,
                        "speed_bps": speed_bps,
                    }
            except Exception:
                with lock:
                    failed.append((idx, u))
                    self._url_probe_meta[u] = {"ok": False, "ts": time.monotonic()}
            finally:
                self._close_response_immediately(resp)

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(urls)) as pool:
            list(pool.map(_probe_one, enumerate(urls)))

        if not scored:
            return list(urls)
        scored.sort(reverse=True)
        failed.sort(key=lambda item: item[0])
        ordered = [u for _, _, u in scored] + [u for _, u in failed if u not in {x[2] for x in scored}]
        for u in urls:
            if u not in ordered:
                ordered.append(u)
        return ordered


    def _probe_range_info(
        self,
        target_url: str,
        proxies: Optional[Dict[str, str]],
        connect_timeout: float,
        read_timeout: float,
    ) -> Tuple[int, str]:
        """Перевіряє підтримку HTTP Range (206) і повертає (total_bytes, resolved_final_url)."""
        resp = None
        try:
            resp = (tm_ns() or sys.modules[__name__]).requests.get(
                target_url,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Range": "bytes=0-0",
                    "Accept-Encoding": "identity",
                },
                proxies=proxies,
                stream=True,
                timeout=(connect_timeout, min(10.0, read_timeout)),
            )
            if resp.status_code != 206:
                return 0, target_url
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return 0, target_url
            total = self._parse_content_range_total(resp.headers.get("Content-Range", ""))
            resolved_url = str(getattr(resp, "url", "") or target_url)
            if total >= self._MULTISTREAM_MIN_SIZE_BYTES:
                return total, resolved_url
            return 0, resolved_url
        except Exception:
            return 0, target_url
        finally:
            self._close_response_immediately(resp)


    def _probe_range_total(
        self,
        target_url: str,
        proxies: Optional[Dict[str, str]],
        connect_timeout: float,
        read_timeout: float,
    ) -> int:
        """Перевіряє, чи підтримує сервер HTTP Range (206 Partial Content), і повертає загальний розмір файлу."""
        total, _ = self._probe_range_info(target_url, proxies, connect_timeout, read_timeout)
        return total


    @staticmethod
    def _read_part_progress(dest: Path) -> Tuple[int, int]:
        """Повертає (done_bytes, total_bytes) зі збережених .part.meta / .part без зміни файлів."""
        tmp_dest = dest.with_suffix(dest.suffix + ".part")
        meta_dest = dest.with_suffix(dest.suffix + ".part.meta")
        if meta_dest.exists() and tmp_dest.exists():
            try:
                meta = json.loads(meta_dest.read_text(encoding="utf-8"))
                total = int(meta.get("total", 0) or 0)
                block_size = int(meta.get("block_size", 0) or 0)
                if total > 0 and block_size > 0:
                    num_blocks = (total + block_size - 1) // block_size
                    done_set = {int(i) for i in (meta.get("done") or []) if 0 <= int(i) < num_blocks}
                    done_bytes = sum(min(block_size, total - i * block_size) for i in done_set)
                    return done_bytes, total
            except Exception:
                pass
        if tmp_dest.exists() and not meta_dest.exists():
            try:
                return int(tmp_dest.stat().st_size), 0
            except OSError:
                pass
        return 0, 0


    @staticmethod
    def _normalize_part_file_for_single_stream(tmp_dest: Path, meta_dest: Path) -> None:
        """
        Якщо попередня спроба була багатопотоковою (.part.meta), обрізає .part до неперервного
        початкового префікса завершених блоків, щоб однопотоковий Range міг безпечно докачати файл.
        """
        if not meta_dest.exists():
            return
        try:
            meta = json.loads(meta_dest.read_text(encoding="utf-8"))
            total = int(meta.get("total", 0) or 0)
            block_size = int(meta.get("block_size", 0) or 0)
            done_set = {int(i) for i in (meta.get("done") or [])}
            contig_blocks = 0
            while contig_blocks in done_set:
                contig_blocks += 1
            contig_bytes = min(total, contig_blocks * block_size) if (total > 0 and block_size > 0) else 0
            if tmp_dest.exists():
                if contig_bytes > 0:
                    with open(tmp_dest, "r+b") as f:
                        f.truncate(contig_bytes)
                else:
                    tmp_dest.unlink(missing_ok=True)
        except Exception:
            tmp_dest.unlink(missing_ok=True)
        finally:
            meta_dest.unlink(missing_ok=True)


    def _multistream_download_attempt(
        self,
        target_url: str,
        dest: Path,
        total: int,
        engine_id: str,
        base_pct: int,
        span_pct: int,
        label: str,
        proxies: Optional[Dict[str, str]] = None,
        connect_timeout: float = 8.0,
        read_timeout: float = 30.0,
        abort_if_slow: bool = False,
        cancel_event: Optional[threading.Event] = None,
        resolved_url: str = "",
        proxy_pool: Optional[List[str]] = None,
    ) -> None:
        """
        Багатопотокове скачування файлу у 5 паралельних HTTP Range-потоків із:
        - збереженням завершених блоків на диск (.part + .part.meta) і докачуванням без втрат,
        - прямим CDN-URL без зайвих 302-редиректів на кожен блок,
        - підтримкою Multi-Proxy Swarm (роздача блоків на пул найшвидших проксі з миттєвим
          перемиканням лише проблемного потоку без зупинки інших),
        - watchdog-контролем зависання (0 байт), швидкості (< 300 КБ/с) і миттєвим скасуванням.
        """
        if cancel_event is not None and cancel_event.is_set():
            raise self._DownloadCancelledError("Cancelled")

        use_swarm = bool(proxy_pool)
        tmp_dest = dest.with_suffix(dest.suffix + ".part")
        meta_dest = dest.with_suffix(dest.suffix + ".part.meta")

        # Адаптивний розмір блока: для великих прямих файлів 4–8 МБ, для рою проксі 1 МБ.
        # Якщо тести зменшили _MULTISTREAM_BLOCK_SIZE (< 2 МБ), зберігаємо його точно.
        configured_bs = max(65536, int(self._MULTISTREAM_BLOCK_SIZE))
        default_bs = 2 * 1024 * 1024
        if configured_bs == default_bs:
            if use_swarm:
                block_size = self._PROXY_SWARM_BLOCK_SIZE
            elif total >= 256 * 1024 * 1024 and proxies is None:
                block_size = 8 * 1024 * 1024
            elif total >= 64 * 1024 * 1024 and proxies is None:
                block_size = 4 * 1024 * 1024
            else:
                block_size = configured_bs
        else:
            block_size = configured_bs

        done_blocks: set[int] = set()
        meta_loaded = False
        if meta_dest.exists() and tmp_dest.exists():
            try:
                meta = json.loads(meta_dest.read_text(encoding="utf-8"))
                meta_total = int(meta.get("total", 0) or 0)
                meta_bs = int(meta.get("block_size", 0) or 0)
                if meta_total == total and 65536 <= meta_bs <= 16 * 1024 * 1024:
                    # Зберігаємо попередній block_size, щоб не втратити жодного вже завантаженого блока
                    block_size = meta_bs
                    num_blocks = (total + block_size - 1) // block_size
                    done_blocks = {
                        int(i) for i in (meta.get("done") or []) if 0 <= int(i) < num_blocks
                    }
                    meta_loaded = True
                else:
                    self._normalize_part_file_for_single_stream(tmp_dest, meta_dest)
            except Exception:
                meta_dest.unlink(missing_ok=True)

        num_blocks = (total + block_size - 1) // block_size

        if not meta_loaded and not done_blocks and tmp_dest.exists():
            try:
                existing_sz = tmp_dest.stat().st_size
                if dest.suffix == ".pt" and existing_sz >= 2:
                    with open(tmp_dest, "rb") as chk_f:
                        if chk_f.read(2) != b"PK":
                            tmp_dest.unlink(missing_ok=True)
                            existing_sz = 0
                if 0 < existing_sz <= total:
                    done_blocks = set(range(existing_sz // block_size))
                elif existing_sz > total:
                    tmp_dest.unlink(missing_ok=True)
            except Exception:
                pass

        pending_indices = [i for i in range(num_blocks) if i not in done_blocks]
        if not pending_indices and tmp_dest.exists() and tmp_dest.stat().st_size == total:
            meta_dest.unlink(missing_ok=True)
            tmp_dest.replace(dest)
            return

        if not tmp_dest.exists():
            with open(tmp_dest, "wb") as init_f:
                init_f.truncate(total)
        else:
            with open(tmp_dest, "r+b") as init_f:
                init_f.truncate(total)

        last_meta_save = 0.0
        blocks_since_flush = 0

        def _save_meta_unlocked(force: bool = False) -> None:
            nonlocal last_meta_save
            now_m = time.monotonic()
            if not force and (now_m - last_meta_save) < 0.5:
                return
            last_meta_save = now_m
            try:
                meta_dest.write_text(
                    json.dumps({"total": total, "block_size": block_size, "done": sorted(done_blocks)}),
                    encoding="utf-8",
                )
            except Exception:
                pass

        _save_meta_unlocked(force=True)

        q_blocks: queue.Queue[int] = queue.Queue()
        for b_idx in pending_indices:
            q_blocks.put(b_idx)

        state_lock = threading.Lock()
        file_lock = threading.Lock()
        resp_lock = threading.Lock()
        pool_lock = threading.Lock()
        abort_event = threading.Event()
        active_responses: set[Any] = set()
        first_error: List[Exception] = []

        completed_bytes = sum(min(block_size, total - i * block_size) for i in done_blocks)
        max_reported_bytes = completed_bytes
        in_flight_bytes: Dict[int, int] = {}
        block_attempts: Dict[int, int] = {}
        consecutive_errors = 0
        speed_window: deque[Tuple[float, int]] = deque()
        window_bytes = 0
        session_start = time.monotonic()
        last_byte_ts = session_start
        last_emit = 0.0

        active_url_box: List[str] = [resolved_url or target_url]
        chunk_read_size = 65536 if (use_swarm or proxies is not None) else 131072
        stall_timeout = max(self._STALL_TIMEOUT_SEC, 8.0 if abort_if_slow else 25.0)

        # Стан пулу проксі для Multi-Proxy Swarm
        available_proxies: List[str] = list(proxy_pool or ())
        dead_proxies: set[str] = set()
        slow_proxies: set[str] = set()
        proxy_failures: Dict[str, int] = {}
        proxy_in_use: Dict[str, int] = {}
        proxy_live_speed: Dict[str, float] = {}
        proxy_orig_rank: Dict[str, int] = {p: idx for idx, p in enumerate(available_proxies)}

        def _acquire_swarm_proxy(prev_px: Optional[str] = None, failed_prev: bool = False, slow_prev: bool = False) -> Optional[str]:
            with pool_lock:
                if prev_px:
                    proxy_in_use[prev_px] = max(0, proxy_in_use.get(prev_px, 0) - 1)
                    if failed_prev:
                        proxy_failures[prev_px] = proxy_failures.get(prev_px, 0) + 1
                        if proxy_failures[prev_px] >= 2:
                            dead_proxies.add(prev_px)
                    if slow_prev:
                        slow_proxies.add(prev_px)

                healthy = [p for p in available_proxies if p not in dead_proxies]
                if not healthy:
                    return None
                preferred = [p for p in healthy if p not in slow_proxies] or healthy
                # Якщо є вільні проксі, роздаємо по 1 потоку на проксі, інакше довантажуємо найшвидші
                preferred.sort(
                    key=lambda p: (
                        proxy_in_use.get(p, 0),
                        -proxy_live_speed.get(p, 0.0),
                        proxy_orig_rank.get(p, 999),
                    )
                )
                chosen = preferred[0]
                proxy_in_use[chosen] = proxy_in_use.get(chosen, 0) + 1
                return chosen

        def _release_swarm_proxy(px_url: Optional[str]) -> None:
            if not px_url:
                return
            with pool_lock:
                proxy_in_use[px_url] = max(0, proxy_in_use.get(px_url, 0) - 1)

        def _has_faster_alternative_proxy(px_url: str) -> bool:
            with pool_lock:
                return any(
                    p != px_url and p not in dead_proxies and p not in slow_proxies
                    for p in available_proxies
                )

        def _current_route_label() -> str:
            if not use_swarm:
                return label
            with pool_lock:
                active_n = sum(1 for c in proxy_in_use.values() if c > 0)
            if active_n > 1:
                return tr("tts.dl.proxy_swarm_tag", "{label} [Проксі ×{count}]", label=label, count=active_n)
            return tr("tts.dl.best_proxy_tag", "{label} [Найкращий проксі]", label=label)

        def _compute_speed_locked(now_t: float) -> float:
            nonlocal window_bytes
            cutoff = now_t - self._SLOW_PROXY_WINDOW_SEC
            while speed_window and speed_window[0][0] < cutoff:
                _, old_len = speed_window.popleft()
                window_bytes -= old_len
            elapsed = max(0.05, now_t - session_start)
            if len(speed_window) > 1:
                span = max(0.5, now_t - speed_window[0][0])
                return window_bytes / span
            return window_bytes / elapsed

        def _close_all_active_responses() -> None:
            with resp_lock:
                resps = list(active_responses)
                active_responses.clear()
            for r_obj in resps:
                self._close_response_immediately(r_obj)

        def _trigger_abort(err: Optional[Exception] = None) -> None:
            with state_lock:
                if err is not None and not first_error:
                    first_error.append(err)
            abort_event.set()
            _close_all_active_responses()

        num_workers = max(1, min(int(self._MULTISTREAM_WORKERS), len(pending_indices)))
        file_closed = False
        out_f = open(tmp_dest, "r+b")
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=num_workers)
        futures: List[concurrent.futures.Future] = []

        try:
            def _worker() -> None:
                nonlocal completed_bytes, max_reported_bytes, window_bytes, last_emit, last_byte_ts, consecutive_errors, blocks_since_flush
                sess = self._make_download_session(pool_size=4)
                cur_px_url: Optional[str] = _acquire_swarm_proxy() if use_swarm else None
                try:
                    while not abort_event.is_set():
                        if cancel_event is not None and cancel_event.is_set():
                            abort_event.set()
                            return
                        if use_swarm and not cur_px_url:
                            return
                        try:
                            b_idx = q_blocks.get_nowait()
                        except queue.Empty:
                            return

                        start_b = b_idx * block_size
                        end_b = min(total - 1, start_b + block_size - 1)
                        expected_len = end_b - start_b + 1
                        px_dict = self._format_proxy_dict(cur_px_url) if use_swarm and cur_px_url else proxies
                        req_url = active_url_box[0]
                        buf = bytearray()
                        resp = None
                        block_t0 = time.monotonic()
                        block_slow_switch = False
                        block_failed_proxy = False
                        fatal_err: Optional[Exception] = None

                        try:
                            resp = sess.get(
                                req_url,
                                headers={
                                    "User-Agent": "Mozilla/5.0",
                                    "Range": f"bytes={start_b}-{end_b}",
                                    "Accept-Encoding": "identity",
                                },
                                proxies=px_dict,
                                stream=True,
                                timeout=(connect_timeout, read_timeout),
                            )
                            with resp_lock:
                                if abort_event.is_set():
                                    self._close_response_immediately(resp)
                                    return
                                active_responses.add(resp)

                            if resp.status_code in (401, 403, 404, 410) and req_url != target_url:
                                # Підписаний CDN-URL міг протухнути — повертаємося до основного URL
                                active_url_box[0] = target_url
                                raise IOError(f"CDN URL expired (HTTP {resp.status_code}), refreshing")

                            if resp.status_code != 206:
                                if resp.status_code in (404, 410) and req_url == target_url:
                                    fatal_err = IOError(f"HTTP {resp.status_code}")
                                raise IOError(f"Expected HTTP 206 for Range request, got {resp.status_code}")

                            ctype = (resp.headers.get("Content-Type") or "").lower()
                            if "text/html" in ctype:
                                block_failed_proxy = True
                                raise IOError(tr("tts.err.file_too_small", "Завантажений файл занадто малий (пошкоджена відповідь проксі)"))

                            for chunk in resp.iter_content(chunk_size=chunk_read_size):
                                if cancel_event is not None and cancel_event.is_set():
                                    abort_event.set()
                                    return
                                if abort_event.is_set():
                                    return
                                if not chunk:
                                    continue
                                buf.extend(chunk)
                                chunk_len = len(chunk)
                                now = time.monotonic()

                                with state_lock:
                                    last_byte_ts = now
                                    in_flight_bytes[b_idx] = len(buf)
                                    speed_window.append((now, chunk_len))
                                    window_bytes += chunk_len
                                    cur_speed = _compute_speed_locked(now)
                                    cur_downloaded = min(total, completed_bytes + sum(in_flight_bytes.values()))
                                    if cur_downloaded > max_reported_bytes:
                                        max_reported_bytes = cur_downloaded

                                    if now - last_emit > 0.12:
                                        last_emit = now
                                        route_lbl = _current_route_label()
                                        speed_label = f"{route_lbl} ({self._format_speed_label(cur_speed)})"
                                        shown_bytes = max_reported_bytes
                                        pct = base_pct + int((shown_bytes / total) * span_pct)
                                        mb_done = shown_bytes / (1024 * 1024)
                                        mb_tot = total / (1024 * 1024)
                                        self.download_progress.emit(
                                            engine_id,
                                            min(99, pct),
                                            tr(
                                                "tts.dl.mb_progress",
                                                "{label} ({done:.1f} / {total:.1f} МБ)",
                                                label=speed_label,
                                                done=mb_done,
                                                total=mb_tot,
                                            ),
                                        )

                                # У режимі рою проксі: якщо цей один проксі повзе (< 45 КБ/с), а є інші —
                                # перемикаємо ЛИШЕ цей потік, не чіпаючи решту!
                                if use_swarm and cur_px_url:
                                    b_elapsed = now - block_t0
                                    if b_elapsed >= 5.0 and (len(buf) / b_elapsed) < 45 * 1024 and _has_faster_alternative_proxy(cur_px_url):
                                        block_slow_switch = True
                                        break

                            if abort_event.is_set():
                                return
                            if block_slow_switch:
                                raise IOError("Single swarm proxy too slow, rotating worker")
                            if len(buf) != expected_len:
                                raise IOError(f"Incomplete block {b_idx}: {len(buf)} / {expected_len}")
                            if b_idx == 0 and dest.suffix == ".pt" and bytes(buf[:2]) != b"PK":
                                fatal_err = IOError(tr("tts.err.invalid_pt_archive", "Завантажений файл не є коректним архівом моделі PyTorch (.pt)"))
                                raise fatal_err

                            with file_lock:
                                if file_closed or abort_event.is_set():
                                    return
                                out_f.seek(start_b)
                                out_f.write(buf)
                                blocks_since_flush += 1
                                if blocks_since_flush >= 8:
                                    out_f.flush()
                                    blocks_since_flush = 0
                                done_blocks.add(b_idx)
                                _save_meta_unlocked()

                            block_elapsed = max(0.05, time.monotonic() - block_t0)
                            if use_swarm and cur_px_url:
                                blk_bps = expected_len / block_elapsed
                                with pool_lock:
                                    prev_sp = proxy_live_speed.get(cur_px_url)
                                    proxy_live_speed[cur_px_url] = blk_bps if prev_sp is None else (0.5 * prev_sp + 0.5 * blk_bps)
                                    proxy_failures[cur_px_url] = 0

                            with state_lock:
                                in_flight_bytes.pop(b_idx, None)
                                completed_bytes += expected_len
                                consecutive_errors = 0
                        except Exception as exc:
                            with state_lock:
                                in_flight_bytes.pop(b_idx, None)
                            if abort_event.is_set() or (cancel_event is not None and cancel_event.is_set()):
                                return
                            if fatal_err is not None:
                                _trigger_abort(fatal_err)
                                return

                            with state_lock:
                                attempts_now = block_attempts.get(b_idx, 0) + 1
                                block_attempts[b_idx] = attempts_now
                                if not use_swarm:
                                    consecutive_errors += 1

                            if use_swarm and cur_px_url:
                                failed_px = cur_px_url
                                if not block_slow_switch:
                                    # Помилка мережі / обрив / сміття — позначаємо проксі проблемним
                                    if block_failed_proxy or isinstance(exc, (requests.exceptions.ProxyError, requests.exceptions.ConnectTimeout)):
                                        with pool_lock:
                                            proxy_failures[failed_px] = 2
                                        self._mark_proxy_bad(failed_px, target_url)
                                    cur_px_url = _acquire_swarm_proxy(failed_px, failed_prev=True)
                                    if failed_px in dead_proxies:
                                        self._mark_proxy_bad(failed_px, target_url)
                                else:
                                    cur_px_url = _acquire_swarm_proxy(failed_px, slow_prev=True)

                                if attempts_now <= 4 and cur_px_url is not None:
                                    q_blocks.put(b_idx)
                                elif cur_px_url is None:
                                    with state_lock:
                                        if not first_error:
                                            first_error.append(exc)
                                    # Повертаємо блок у чергу — можливо, інші потоки ще мають живі проксі
                                    if attempts_now <= 4:
                                        q_blocks.put(b_idx)
                                    return
                                else:
                                    _trigger_abort(exc)
                                    return
                            else:
                                # Прямий / одиничний маршрут: допускаємо локальний ретрай окремого блока
                                if attempts_now <= 2 and consecutive_errors <= 5:
                                    q_blocks.put(b_idx)
                                else:
                                    _trigger_abort(exc)
                                    return
                        finally:
                            if resp is not None:
                                with resp_lock:
                                    active_responses.discard(resp)
                                self._close_response_immediately(resp)
                finally:
                    if use_swarm:
                        _release_swarm_proxy(cur_px_url)
                    try:
                        sess.close()
                    except Exception:
                        pass

            futures = [pool.submit(_worker) for _ in range(num_workers)]

            # Watchdog у головному потоці: миттєве скасування, контроль зависання (0 байт) і швидкості (< 300 КБ/с)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _trigger_abort(self._DownloadCancelledError("Cancelled by user"))
                    break
                if all(f.done() for f in futures):
                    break

                now = time.monotonic()
                with state_lock:
                    cur_speed = _compute_speed_locked(now)
                    cur_downloaded = min(total, completed_bytes + sum(in_flight_bytes.values()))
                    elapsed = now - session_start
                    stalled_for = now - last_byte_ts

                if (
                    abort_if_slow
                    and elapsed >= self._SLOW_PROXY_GRACE_SEC
                    and cur_speed < self._MIN_PROXY_SPEED_BPS
                    and cur_downloaded < total
                ):
                    _trigger_abort(
                        self._SlowProxyError(
                            f"Маршрут занадто повільний ({self._format_speed_label(cur_speed)} < 300 KB/s), перемикаємось на інший"
                        )
                    )
                    break

                if stalled_for >= stall_timeout and cur_downloaded < total:
                    _trigger_abort(
                        IOError(f"Завантаження зависло без передачі даних ({int(stalled_for)} с)")
                    )
                    break

                (tm_ns() or sys.modules[__name__]).time.sleep(0.2)
        finally:
            abort_event.set()
            _close_all_active_responses()
            wait_deadline = time.monotonic() + 1.5
            for fut in futures:
                rem = max(0.0, wait_deadline - time.monotonic())
                if rem <= 0.0:
                    break
                try:
                    fut.result(timeout=rem)
                except Exception:
                    pass
            pool.shutdown(wait=False, cancel_futures=True)
            with file_lock:
                try:
                    out_f.flush()
                except Exception:
                    pass
                try:
                    _save_meta_unlocked(force=True)
                except Exception:
                    pass
                file_closed = True
                try:
                    out_f.close()
                except Exception:
                    pass

        if use_swarm:
            alive_after = [p for p in available_proxies if p not in dead_proxies]
            if alive_after:
                self._update_proxy_rankings(target_url, proxy_live_speed, alive_after)

        if cancel_event is not None and cancel_event.is_set():
            raise self._DownloadCancelledError("Cancelled by user")
        if first_error:
            raise first_error[0]
        if len(done_blocks) < num_blocks:
            raise IOError(tr("tts.err.download_interrupted", "Завантаження обірвалося ({done} із {total} байт)", done=completed_bytes, total=total))

        min_bytes = 5_000 if dest.name == "voices.pt" else 100_000
        if dest.suffix in (".pt", ".onnx") and total < min_bytes:
            tmp_dest.unlink(missing_ok=True)
            meta_dest.unlink(missing_ok=True)
            raise IOError(tr("tts.err.file_too_small", "Завантажений файл занадто малий (пошкоджена відповідь проксі)"))
        if dest.suffix == ".pt":
            with open(tmp_dest, "rb") as chk_f:
                magic = chk_f.read(2)
            if magic != b"PK":
                tmp_dest.unlink(missing_ok=True)
                meta_dest.unlink(missing_ok=True)
                raise IOError(tr("tts.err.invalid_pt_archive", "Завантажений файл не є коректним архівом моделі PyTorch (.pt)"))

        meta_dest.unlink(missing_ok=True)
        tmp_dest.replace(dest)


    def _stream_download_attempt(
        self,
        target_url: str,
        dest: Path,
        engine_id: str,
        base_pct: int,
        span_pct: int,
        label: str,
        proxies: Optional[Dict[str, str]] = None,
        connect_timeout: float = 8.0,
        read_timeout: float = 30.0,
        abort_if_slow: bool = False,
        allow_resume: bool = True,
        cancel_event: Optional[threading.Event] = None,
        allow_multistream: bool = True,
        known_total: int = 0,
        known_resolved_url: str = "",
        proxy_pool: Optional[List[str]] = None,
    ) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise self._DownloadCancelledError("Cancelled")
        tmp_dest = dest.with_suffix(dest.suffix + ".part")
        meta_dest = dest.with_suffix(dest.suffix + ".part.meta")

        if allow_resume and allow_multistream and int(self._MULTISTREAM_WORKERS) > 1:
            if known_total >= self._MULTISTREAM_MIN_SIZE_BYTES:
                total_probe = known_total
                resolved_u = known_resolved_url or target_url
            else:
                probe_px = proxies if proxies is not None else (self._format_proxy_dict(proxy_pool[0]) if proxy_pool else None)
                total_probe, resolved_u = self._probe_range_info(target_url, probe_px, connect_timeout, read_timeout)
            if total_probe >= self._MULTISTREAM_MIN_SIZE_BYTES:
                self._multistream_download_attempt(
                    target_url=target_url,
                    dest=dest,
                    total=total_probe,
                    engine_id=engine_id,
                    base_pct=base_pct,
                    span_pct=span_pct,
                    label=label,
                    proxies=proxies,
                    connect_timeout=connect_timeout,
                    read_timeout=read_timeout,
                    abort_if_slow=abort_if_slow,
                    cancel_event=cancel_event,
                    resolved_url=resolved_u,
                    proxy_pool=proxy_pool,
                )
                return

        self._normalize_part_file_for_single_stream(tmp_dest, meta_dest)
        resume_offset = 0
        if allow_resume and tmp_dest.exists():
            try:
                sz = tmp_dest.stat().st_size
                if sz > 0:
                    if dest.suffix == ".pt" and sz >= 2:
                        with open(tmp_dest, "rb") as chk_f:
                            if chk_f.read(2) == b"PK":
                                resume_offset = sz
                            else:
                                tmp_dest.unlink(missing_ok=True)
                    elif dest.suffix != ".pt":
                        resume_offset = sz
            except Exception:
                resume_offset = 0

        headers = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
        if resume_offset > 0:
            headers["Range"] = f"bytes={resume_offset}-"

        active_proxies = proxies if proxies is not None else (self._format_proxy_dict(proxy_pool[0]) if proxy_pool else None)
        with (tm_ns() or sys.modules[__name__]).requests.get(
            target_url,
            headers=headers,
            proxies=active_proxies,
            stream=True,
            timeout=(connect_timeout, read_timeout),
        ) as resp:
            if resp.status_code == 416 and resume_offset > 0:
                tmp_dest.unlink(missing_ok=True)
                resume_offset = 0
                resp.close()
                with (tm_ns() or sys.modules[__name__]).requests.get(
                    target_url,
                    headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"},
                    proxies=active_proxies,
                    stream=True,
                    timeout=(connect_timeout, read_timeout),
                ) as retry_resp:
                    self._consume_download_response(
                        retry_resp, tmp_dest, dest, engine_id, base_pct, span_pct, label, 0, abort_if_slow,
                        cancel_event=cancel_event, is_proxied=bool(active_proxies),
                    )
                tmp_dest.replace(dest)
                return

            self._consume_download_response(
                resp, tmp_dest, dest, engine_id, base_pct, span_pct, label, resume_offset, abort_if_slow,
                cancel_event=cancel_event, is_proxied=bool(active_proxies),
            )

        tmp_dest.replace(dest)


    def _consume_download_response(
        self,
        resp: requests.Response,
        tmp_dest: Path,
        dest: Path,
        engine_id: str,
        base_pct: int,
        span_pct: int,
        label: str,
        resume_offset: int,
        abort_if_slow: bool,
        cancel_event: Optional[threading.Event] = None,
        is_proxied: bool = False,
    ) -> None:
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/html" in ctype:
            raise IOError(tr("tts.err.file_too_small", "Завантажений файл занадто малий (пошкоджена відповідь проксі)"))

        is_partial = resp.status_code == 206 and resume_offset > 0
        accept_ranges = str(resp.headers.get("Accept-Ranges", "") or "").strip().lower()
        server_supports_range = is_partial or accept_ranges == "bytes"
        if is_partial:
            content_range = resp.headers.get("Content-Range", "")
            total = self._parse_content_range_total(content_range)
            if total == 0:
                rem = int(resp.headers.get("Content-Length", 0) or 0)
                total = resume_offset + rem if rem > 0 else 0
            downloaded = resume_offset
            file_mode = "ab"
        else:
            if resume_offset > 0 and is_proxied and server_supports_range:
                # Сервер підтримує Range (Accept-Ranges: bytes), але проксі повернув 200 замість 206:
                # не затираємо вже завантажений .part, а перемикаємося на інший проксі!
                raise IOError("Proxy ignored Range header (HTTP 200 instead of 206); preserving partial file")
            total = int(resp.headers.get("Content-Length", 0) or 0)
            downloaded = 0
            file_mode = "wb"

        session_start = time.monotonic()
        last_emit = 0.0
        speed_window: deque[Tuple[float, int]] = deque()
        window_bytes = 0
        chunk_read_size = 65536 if is_proxied else 131072
        # Якщо сервер НЕ підтримує докачування (наприклад, models.silero.ai повертає 200 без Range),
        # заміна проксі завжди скидає прогрес до 0! Тому для таких серверів:
        # 1) перемикаємо проксі лише якщо він справді дуже повільний (< 100 КБ/с), а не < 300 КБ/с;
        # 2) якщо вже завантажено > 25% або >= 8 МБ і швидкість жива (>= 50 КБ/с), даємо файлу докачатись!
        eff_min_speed = self._MIN_PROXY_SPEED_BPS if server_supports_range else self._MIN_NON_RESUME_PROXY_SPEED_BPS

        with open(tmp_dest, file_mode) as out_f:
            for chunk in resp.iter_content(chunk_size=chunk_read_size):
                if cancel_event is not None and cancel_event.is_set():
                    raise self._DownloadCancelledError("Cancelled by user")
                if not chunk:
                    continue
                out_f.write(chunk)
                chunk_len = len(chunk)
                downloaded += chunk_len
                now = time.monotonic()

                speed_window.append((now, chunk_len))
                window_bytes += chunk_len
                cutoff = now - self._SLOW_PROXY_WINDOW_SEC
                while speed_window and speed_window[0][0] < cutoff:
                    _, old_len = speed_window.popleft()
                    window_bytes -= old_len

                elapsed = max(0.05, now - session_start)
                if len(speed_window) > 1:
                    span = max(0.5, now - speed_window[0][0])
                    cur_speed = window_bytes / span
                else:
                    cur_speed = window_bytes / elapsed

                non_resume_deep_progress = (
                    not server_supports_range
                    and cur_speed >= 50 * 1024
                    and (downloaded >= 8 * 1024 * 1024 or (total > 0 and downloaded >= total * 0.25))
                )
                if (
                    abort_if_slow
                    and not non_resume_deep_progress
                    and elapsed >= self._SLOW_PROXY_GRACE_SEC
                    and cur_speed < eff_min_speed
                    and (total == 0 or downloaded < total)
                ):
                    raise self._SlowProxyError(
                        f"Проксі занадто повільний ({self._format_speed_label(cur_speed)}), перемикаємось на інший"
                    )

                if now - last_emit > 0.12:
                    last_emit = now
                    speed_label = f"{label} ({self._format_speed_label(cur_speed)})"
                    if total > 0:
                        pct = base_pct + int((downloaded / total) * span_pct)
                        mb_done = downloaded / (1024 * 1024)
                        mb_tot = total / (1024 * 1024)
                        self.download_progress.emit(
                            engine_id,
                            min(99, pct),
                            tr("tts.dl.mb_progress", "{label} ({done:.1f} / {total:.1f} МБ)", label=speed_label, done=mb_done, total=mb_tot),
                        )
                    else:
                        self.download_progress.emit(engine_id, base_pct + span_pct // 2, speed_label)

        if total > 0 and downloaded < total:
            raise IOError(tr("tts.err.download_interrupted", "Завантаження обірвалося ({done} із {total} байт)", done=downloaded, total=total))

        min_bytes = 5_000 if dest.name == "voices.pt" else 100_000
        if dest.suffix in (".pt", ".onnx") and downloaded < min_bytes:
            tmp_dest.unlink(missing_ok=True)
            raise IOError(tr("tts.err.file_too_small", "Завантажений файл занадто малий (пошкоджена відповідь проксі)"))
        if dest.suffix == ".pt":
            with open(tmp_dest, "rb") as chk_f:
                magic = chk_f.read(2)
            if magic != b"PK":
                tmp_dest.unlink(missing_ok=True)
                raise IOError(tr("tts.err.invalid_pt_archive", "Завантажений файл не є коректним архівом моделі PyTorch (.pt)"))


    @staticmethod
    def _has_internet_probe() -> bool:
        """Швидка перевірка наявності інтернету без прив'язки до конкретного сайту."""
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("huggingface.co", 443)):
            try:
                with socket.create_connection((host, port), timeout=1.5):
                    return True
            except OSError:
                continue
        return False


    def _wait_for_internet_or_cancel(
        self,
        engine_id: str,
        pct: int,
        dest: Path,
        cancel_event: Optional[threading.Event] = None,
        max_wait_sec: float = 240.0,
    ) -> bool:
        """
        Якщо інтернет тимчасово зник, чекає його відновлення (до 4 хв) із миттєвою реакцією на скасування,
        не псуючи файл .part і не перестрибуючи на повільні дзеркала.
        """
        if self._has_internet_probe():
            return True

        part_path = dest.with_suffix(dest.suffix + ".part")
        deadline = time.monotonic() + max_wait_sec
        last_ui = 0.0
        while time.monotonic() < deadline:
            if not self._running or (cancel_event is not None and cancel_event.is_set()):
                raise self._DownloadCancelledError("Cancelled by user")
            now = time.monotonic()
            if now - last_ui >= 1.5:
                last_ui = now
                mb_done = (part_path.stat().st_size / (1024 * 1024)) if part_path.exists() else 0.0
                self.download_progress.emit(
                    engine_id,
                    max(1, min(99, pct)),
                    tr(
                        "tts.dl.waiting_net",
                        "Втрачено інтернет — очікування відновлення ({done:.1f} МБ збережено)...",
                        done=mb_done,
                    ),
                )
            if self._has_internet_probe():
                for _ in range(2):
                    if not self._running or (cancel_event is not None and cancel_event.is_set()):
                        raise self._DownloadCancelledError("Cancelled by user")
                    (tm_ns() or sys.modules[__name__]).time.sleep(0.5)
                return True
            (tm_ns() or sys.modules[__name__]).time.sleep(0.5)
        return self._has_internet_probe()


    def _download_url_with_progress(
        self,
        url: str,
        dest: Path,
        engine_id: str,
        base_pct: int,
        span_pct: int,
        label: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """
        1) Паралельно тестує офіційний сервер і дзеркала (Auto-Race) та завантажує файл у 5 потоків напряму з CDN.
        2) Якщо прямий доступ заблоковано або надто повільний — пробує власний проксі / локальний SOCKS5.
        3) Якщо і вони недоступні — знаходить пул найшвидших проксі (TCP-пінг + реальний бенчмарк 512 КБ)
           та запускає багатопотокове завантаження через Multi-Proxy Swarm (роздача блоків між найкращими
           проксі одночасно з автоматичною заміною проблемного потоку без зупинки решти).
        """
        if cancel_event is not None and cancel_event.is_set():
            raise self._DownloadCancelledError("Cancelled by user")
        bypass_enabled = bool((tm_ns() or sys.modules[__name__]).config.get("use_download_bypass", True))
        raw_urls = self._build_candidate_urls(url, bypass_enabled)
        raced = len(raw_urls) > 1
        urls_to_try = self._race_candidate_urls(raw_urls, cancel_event=cancel_event) if raced else raw_urls

        # Якщо Auto-Race вже перевірив усі дзеркала і жодне не відповіло — не витрачаємо 18 с на повтор мертвих дзеркал
        if raced:
            now_r = time.monotonic()
            has_fresh_meta = any(
                (now_r - float((self._url_probe_meta.get(u) or {}).get("ts", 0.0))) < 30.0
                for u in urls_to_try
            )
            if has_fresh_meta:
                ok_urls = [
                    u for u in urls_to_try
                    if (self._url_probe_meta.get(u) or {}).get("ok")
                    and (now_r - float((self._url_probe_meta.get(u) or {}).get("ts", 0.0))) < 30.0
                ]
                urls_to_try = ok_urls if ok_urls else [urls_to_try[0]]

        last_exc: Optional[Exception] = None
        # (url, proxies_dict, proxy_pool, label, known_total, known_resolved_url)
        slow_fallback_route: Optional[Tuple[str, Optional[Dict[str, str]], Optional[List[str]], str, int, str]] = None

        part_file = dest.with_suffix(dest.suffix + ".part")
        meta_file = dest.with_suffix(dest.suffix + ".part.meta")
        for candidate_url in urls_to_try:
            is_mirror = candidate_url != url
            tag = tr("tts.dl.mirror_tag", " [Дзеркало]") if is_mirror else ""
            probe_info = self._url_probe_meta.get(candidate_url) or {}
            probe_fresh = (time.monotonic() - float(probe_info.get("ts", 0.0))) < 30.0
            k_total = int(probe_info.get("total", 0) or 0) if (probe_fresh and probe_info.get("ok")) else 0
            k_resolved = str(probe_info.get("resolved_url", "") or "") if (probe_fresh and probe_info.get("ok")) else ""
            same_host_retries = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise self._DownloadCancelledError("Cancelled by user")
                offset_before = (
                    part_file.stat().st_size if (part_file.exists() and not meta_file.exists())
                    else (meta_file.stat().st_mtime_ns if meta_file.exists() else 0)
                )
                try:
                    self._stream_download_attempt(
                        candidate_url,
                        dest,
                        engine_id,
                        base_pct,
                        span_pct,
                        f"{label}{tag}",
                        proxies=None,
                        connect_timeout=4.5 if bypass_enabled else 6.0,
                        read_timeout=22.0,
                        abort_if_slow=True,
                        cancel_event=cancel_event,
                        known_total=k_total,
                        known_resolved_url=k_resolved,
                    )
                    return
                except self._DownloadCancelledError:
                    raise
                except Exception as exc:
                    last_exc = exc
                    if isinstance(exc, self._SlowProxyError) and slow_fallback_route is None:
                        slow_fallback_route = (candidate_url, None, None, f"{label}{tag}", k_total, k_resolved)
                    offset_after = (
                        part_file.stat().st_size if (part_file.exists() and not meta_file.exists())
                        else (meta_file.stat().st_mtime_ns if meta_file.exists() else 0)
                    )
                    made_progress = offset_after != offset_before and offset_after > 0
                    print(
                        f"[TTSManager] Пряме завантаження перервалось ({candidate_url}): {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    if not self._has_internet_probe():
                        if self._wait_for_internet_or_cancel(engine_id, base_pct, dest, cancel_event):
                            same_host_retries = 0
                            continue
                    if made_progress and not isinstance(exc, self._SlowProxyError) and same_host_retries < 3:
                        same_host_retries += 1
                        (tm_ns() or sys.modules[__name__]).time.sleep(1.0)
                        continue
                    break

        if not bypass_enabled:
            if slow_fallback_route is not None and isinstance(last_exc, self._SlowProxyError):
                fb_url, fb_px, fb_pool, fb_lbl, fb_tot, fb_res = slow_fallback_route
                self._stream_download_attempt(
                    fb_url, dest, engine_id, base_pct, span_pct, fb_lbl,
                    proxies=fb_px, proxy_pool=fb_pool, connect_timeout=8.0, read_timeout=35.0,
                    abort_if_slow=False, cancel_event=cancel_event,
                    known_total=fb_tot, known_resolved_url=fb_res,
                )
                return
            if last_exc is not None:
                raise last_exc
            raise RuntimeError(tr("tts.err.file_download_failed", "Не вдалося завантажити файл {name}", name=dest.name))

        # User-configured proxy is a fallback too; do not route healthy direct downloads through it.
        custom_px = str((tm_ns() or sys.modules[__name__]).config.get("custom_proxy_url", "") or "").strip()
        if custom_px:
            px_dict = self._format_proxy_dict(custom_px)
            if px_dict:
                try:
                    self._stream_download_attempt(
                        url, dest, engine_id, base_pct, span_pct,
                        f"{label} [Власний проксі]", proxies=px_dict,
                        connect_timeout=6.0, read_timeout=22.0,
                        abort_if_slow=True, cancel_event=cancel_event,
                    )
                    return
                except self._DownloadCancelledError:
                    raise
                except Exception as exc:
                    last_exc = exc
                    if isinstance(exc, self._SlowProxyError) and slow_fallback_route is None:
                        slow_fallback_route = (url, px_dict, None, f"{label} [Власний проксі]", 0, "")
                    print(f"[TTSManager] Власний проксі ({custom_px}) не зміг завантажити {url}: {exc}", file=sys.stderr, flush=True)

        # Configured SOCKS5 is also a fallback, after the direct route.
        api_proxies = (tm_ns() or sys.modules[__name__]).get_active_api_proxies()
        if api_proxies:
            if cancel_event is not None and cancel_event.is_set():
                raise self._DownloadCancelledError("Cancelled by user")
            try:
                self._stream_download_attempt(
                    url,
                    dest,
                    engine_id,
                    base_pct,
                    span_pct,
                    f"{label} [SOCKS5]",
                    proxies=api_proxies,
                    connect_timeout=6.0,
                    read_timeout=22.0,
                    abort_if_slow=True,
                    cancel_event=cancel_event,
                )
                return
            except self._DownloadCancelledError:
                raise
            except Exception as exc:
                last_exc = exc
                if isinstance(exc, self._SlowProxyError) and slow_fallback_route is None:
                    slow_fallback_route = (url, api_proxies, None, f"{label} [SOCKS5]", 0, "")
                print(
                    f"[TTSManager] Локальний SOCKS5-проксі не зміг завантажити {url}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )

        # 2. Двоетапний пошук пулу найшвидших проксі + Multi-Proxy Swarm (паралельно через топ-проксі)
        def _saved_progress_pct() -> int:
            done_b, tot_b = self._read_part_progress(dest)
            if tot_b > 0 and done_b > 0:
                return min(98, max(3, base_pct + int((done_b / tot_b) * span_pct)))
            return max(3, base_pct + 2)

        self.download_progress.emit(
            engine_id,
            _saved_progress_pct(),
            tr("tts.dl.proxy_bypass", "Прямий доступ заблоковано — автоматична спроба через додатковий сервер ({name})...", name=dest.name),
        )
        print(
            f"[TTSManager] Прямий доступ не вдався, пошук найшвидших проксі для {url}...",
            file=sys.stderr,
            flush=True,
        )

        host_key = urllib.parse.urlparse(url).netloc.lower()
        tried_proxies: set = set()
        carry_alive_proxies: List[str] = []
        has_direct_slow_fallback = (
            slow_fallback_route is not None
            and slow_fallback_route[1] is None
            and slow_fallback_route[2] is None
        )
        max_proxy_rounds = 1 if has_direct_slow_fallback else 3
        for search_round in range(max_proxy_rounds):
            if cancel_event is not None and cancel_event.is_set():
                raise self._DownloadCancelledError("Cancelled by user")
            cur_saved_pct = _saved_progress_pct()
            if search_round == 0:
                working_proxies = self._get_cached_proxies(url, exclude_proxies=tried_proxies)
                if len(working_proxies) < 2:
                    fresh = self._find_working_proxies_for_url(
                        url,
                        max_count=12,
                        exclude_proxies=tried_proxies | set(working_proxies),
                        cancel_event=cancel_event,
                        engine_id=engine_id,
                        progress_pct=cur_saved_pct,
                    )
                    working_proxies = working_proxies + [p for p in fresh if p not in working_proxies]
            else:
                fresh = self._find_working_proxies_for_url(
                    url,
                    max_count=12,
                    exclude_proxies=tried_proxies,
                    cancel_event=cancel_event,
                    engine_id=engine_id,
                    progress_pct=cur_saved_pct,
                )
                # Поєднуємо нові швидкі проксі з живими з попереднього раунду, щоб не втрачати стабільні вузли
                working_proxies = fresh + [p for p in carry_alive_proxies if p not in fresh]

            working_proxies = [p for p in working_proxies if p not in tried_proxies or p in carry_alive_proxies]
            if not working_proxies:
                continue

            with self._proxy_lock:
                host_meta = dict(self._proxy_meta.get(host_key) or {})
            same_url_meta = host_meta.get("url") == url
            known_total = int(host_meta.get("total", 0) or 0) if same_url_meta else 0
            known_resolved = str(host_meta.get("resolved_url", "") or "") if same_url_meta else ""

            # Якщо на диску вже є збережений .part.meta з попередніх раундів — беремо його total,
            # щоб гарантовано продовжити багатопотоково без скидання прогресу!
            _, meta_saved_total = self._read_part_progress(dest)
            if known_total < self._MULTISTREAM_MIN_SIZE_BYTES and meta_saved_total >= self._MULTISTREAM_MIN_SIZE_BYTES:
                known_total = meta_saved_total

            if known_total < self._MULTISTREAM_MIN_SIZE_BYTES and int(self._MULTISTREAM_WORKERS) > 1:
                probe_candidates = working_proxies[:3]
                if len(probe_candidates) == 1:
                    probe_px = self._format_proxy_dict(probe_candidates[0])
                    known_total, known_resolved = self._probe_range_info(url, probe_px, 4.5, 8.0)
                else:
                    def _probe_cached_px(px_u: str) -> Tuple[int, str]:
                        return self._probe_range_info(url, self._format_proxy_dict(px_u), 4.0, 6.0)
                    with concurrent.futures.ThreadPoolExecutor(max_workers=len(probe_candidates)) as p_pool:
                        for tot_c, res_c in p_pool.map(_probe_cached_px, probe_candidates):
                            if tot_c >= self._MULTISTREAM_MIN_SIZE_BYTES:
                                known_total, known_resolved = tot_c, res_c
                                break

            has_more_rounds = (search_round + 1) < max_proxy_rounds

            # Якщо файл >= 2 МБ і сервер підтримує Range — запускаємо Multi-Proxy Swarm одразу по всіх топ-проксі!
            if known_total >= self._MULTISTREAM_MIN_SIZE_BYTES and int(self._MULTISTREAM_WORKERS) > 1:
                try:
                    print(
                        f"[TTSManager] Запуск Multi-Proxy Swarm (раунд {search_round + 1}, {len(working_proxies)} проксі, "
                        f"найкращий: {working_proxies[0]})...",
                        file=sys.stderr,
                        flush=True,
                    )
                    self._stream_download_attempt(
                        url,
                        dest,
                        engine_id,
                        base_pct,
                        span_pct,
                        label,
                        proxies=None,
                        proxy_pool=working_proxies,
                        connect_timeout=5.0,
                        read_timeout=14.0 if (has_more_rounds or slow_fallback_route is not None) else 25.0,
                        abort_if_slow=has_more_rounds or (slow_fallback_route is not None),
                        cancel_event=cancel_event,
                        known_total=known_total,
                        known_resolved_url=known_resolved,
                    )
                    return
                except self._DownloadCancelledError:
                    raise
                except self._SlowProxyError as exc:
                    last_exc = exc
                    alive_from_round = [p for p in self._get_cached_proxies(url) if p in working_proxies] or working_proxies[:4]
                    carry_alive_proxies = alive_from_round[:2]
                    if slow_fallback_route is None and alive_from_round:
                        slow_fallback_route = (url, None, alive_from_round, label, known_total, known_resolved)
                    tried_proxies.update(working_proxies)
                    print(
                        f"[TTSManager] Multi-Proxy Swarm занадто повільний ({exc}), шукаємо швидший пул...",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                except Exception as exc:
                    last_exc = exc
                    if not self._has_internet_probe():
                        if self._wait_for_internet_or_cancel(engine_id, _saved_progress_pct(), dest, cancel_event):
                            continue
                    carry_alive_proxies = [p for p in self._get_cached_proxies(url) if p in working_proxies][:2]
                    tried_proxies.update(working_proxies)
                    print(
                        f"[TTSManager] Multi-Proxy Swarm раунд {search_round + 1} завершився помилкою: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue

            # Для невеликих файлів (< 2 МБ) або серверів без HTTP Range — качаємо через топ-відсортовані проксі
            for idx, px_url in enumerate(working_proxies):
                if cancel_event is not None and cancel_event.is_set():
                    raise self._DownloadCancelledError("Cancelled by user")
                if px_url in tried_proxies:
                    continue
                tried_proxies.add(px_url)
                has_fallback = (idx + 1 < len(working_proxies)) or has_more_rounds or (slow_fallback_route is not None)
                px_dict = self._format_proxy_dict(px_url)
                if not px_dict:
                    continue
                route_tag = (
                    tr("tts.dl.best_proxy_tag", "{label} [Найкращий проксі]", label=label)
                    if idx == 0 and search_round == 0
                    else tr("tts.dl.auto_proxy_tag", "{label} [Авто-проксі #{num}]", label=label, num=idx + 1)
                )
                try:
                    print(
                        f"[TTSManager] Завантаження через найшвидший проксі ({px_url})...",
                        file=sys.stderr,
                        flush=True,
                    )
                    self._stream_download_attempt(
                        url,
                        dest,
                        engine_id,
                        base_pct,
                        span_pct,
                        route_tag,
                        proxies=px_dict,
                        connect_timeout=4.5,
                        read_timeout=14.0 if has_fallback else 28.0,
                        abort_if_slow=has_fallback,
                        allow_multistream=False,
                        cancel_event=cancel_event,
                    )
                    return
                except self._DownloadCancelledError:
                    raise
                except self._SlowProxyError as exc:
                    last_exc = exc
                    if slow_fallback_route is None:
                        slow_fallback_route = (url, px_dict, None, route_tag, 0, "")
                    print(
                        f"[TTSManager] Проксі ({px_url}) повільний ({exc}), пробуємо наступний...",
                        file=sys.stderr,
                        flush=True,
                    )
                except Exception as exc:
                    last_exc = exc
                    if not self._has_internet_probe():
                        if self._wait_for_internet_or_cancel(engine_id, base_pct, dest, cancel_event):
                            tried_proxies.discard(px_url)
                            continue
                    self._mark_proxy_bad(px_url, url)
                    print(
                        f"[TTSManager] Проксі ({px_url}) замінено: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )

        if slow_fallback_route is not None:
            fb_url, fb_px, fb_pool, fb_lbl, fb_tot, fb_res = slow_fallback_route
            self._stream_download_attempt(
                fb_url,
                dest,
                engine_id,
                base_pct,
                span_pct,
                fb_lbl,
                proxies=fb_px,
                proxy_pool=fb_pool,
                connect_timeout=8.0,
                read_timeout=35.0,
                abort_if_slow=False,
                cancel_event=cancel_event,
                known_total=fb_tot,
                known_resolved_url=fb_res,
            )
            return
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(tr("tts.err.file_download_failed", "Не вдалося завантажити файл {name}", name=dest.name))
