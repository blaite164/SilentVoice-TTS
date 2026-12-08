"""core/tts/proxy_pool.py — Пошук, TCP-фільтрація та ранжування проксі для завантаження моделей."""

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


class ProxyPoolMixin:
    class _SlowProxyError(IOError):
        """Виняток при занадто повільному або завислому маршруті/проксі (< 300 КБ/с), щоб переключитися на швидший."""


    _PROXY_CACHE_TTL_SEC = 600.0

    _MIN_PROXY_SPEED_BPS = 300 * 1024

    _MIN_NON_RESUME_PROXY_SPEED_BPS = 100 * 1024

    _SLOW_PROXY_GRACE_SEC = 7.0

    _SLOW_PROXY_WINDOW_SEC = 6.0

    _STALL_TIMEOUT_SEC = 10.0

    _MULTISTREAM_MIN_SIZE_BYTES = 2 * 1024 * 1024

    _MULTISTREAM_BLOCK_SIZE = 2 * 1024 * 1024

    _PROXY_SWARM_BLOCK_SIZE = 512 * 1024

    _MULTISTREAM_WORKERS = 5

    @staticmethod
    def _format_proxy_dict(proxy_str: str) -> Optional[Dict[str, str]]:
        p = str(proxy_str).strip()
        if not p:
            return None
        if "://" not in p:
            p = f"http://{p}"
        return {"http": p, "https": p}


    @staticmethod
    def _format_speed_label(speed_bps: float) -> str:
        if speed_bps >= 1024 * 1024:
            return f"{speed_bps / (1024 * 1024):.1f} MB/s"
        if speed_bps >= 1024:
            return f"{int(speed_bps / 1024)} KB/s"
        return f"{int(max(0.0, speed_bps))} B/s"


    @staticmethod
    def _close_response_immediately(resp: Any) -> None:
        """Миттєво закриває HTTP-відповідь і її сокет, щоб розблокувати iter_content() без очікування таймауту."""
        if resp is None:
            return
        try:
            raw = getattr(resp, "raw", None)
            if raw is not None:
                fp = getattr(raw, "_fp", None)
                if fp is not None:
                    sock = getattr(fp, "fp", None)
                    raw_sock = getattr(sock, "raw", None)
                    inner_sock = getattr(raw_sock, "_sock", None) if raw_sock is not None else None
                    if inner_sock is not None:
                        try:
                            inner_sock.close()
                        except Exception:
                            pass
                    try:
                        fp.close()
                    except Exception:
                        pass
                try:
                    raw.close()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            resp.close()
        except Exception:
            pass


    @staticmethod
    def _make_download_session(pool_size: int = 8) -> requests.Session:
        sess = (tm_ns() or sys.modules[__name__]).requests.Session()
        try:
            from requests.adapters import HTTPAdapter
            adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size, max_retries=0)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
        except Exception:
            pass
        return sess


    def _mark_proxy_bad(self, proxy_url: str, target_url: str) -> None:
        host = urllib.parse.urlparse(target_url).netloc.lower()
        now = time.monotonic()
        with self._proxy_lock:
            self._bad_proxies[proxy_url] = now
            cached = self._proxy_cache.get(host)
            if cached:
                ts, items = cached
                self._proxy_cache[host] = (ts, [p for p in items if p != proxy_url])


    def _get_cached_proxies(self, target_url: str, exclude_proxies: Optional[set] = None) -> List[str]:
        host = urllib.parse.urlparse(target_url).netloc.lower()
        now = time.monotonic()
        excluded = exclude_proxies or set()
        with self._proxy_lock:
            self._bad_proxies = {
                k: v for k, v in self._bad_proxies.items() if now - v < self._PROXY_CACHE_TTL_SEC
            }
            cached = self._proxy_cache.get(host)
            if not cached:
                return []
            ts, items = cached
            if now - ts > self._PROXY_CACHE_TTL_SEC:
                self._proxy_cache.pop(host, None)
                self._proxy_meta.pop(host, None)
                return []
            return [p for p in items if p not in excluded and p not in self._bad_proxies]


    def _update_proxy_rankings(self, target_url: str, speed_map: Dict[str, float], alive_order: List[str]) -> None:
        """Оновлює кеш проксі для хоста на основі реально виміряної швидкості під час завантаження."""
        host = urllib.parse.urlparse(target_url).netloc.lower()
        if not host or not alive_order:
            return
        with self._proxy_lock:
            bad_set = set(self._bad_proxies.keys())
            alive = [p for p in alive_order if p not in bad_set]
            if not alive:
                return
            meta = self._proxy_meta.setdefault(host, {})
            prev_speeds: Dict[str, float] = dict(meta.get("speeds") or {})
            prev_speeds.update(speed_map)
            meta["speeds"] = prev_speeds
            alive.sort(key=lambda p: prev_speeds.get(p, 0.0), reverse=True)
            self._proxy_cache[host] = (time.monotonic(), alive)


    def _tcp_prefilter_proxies(
        self,
        candidates: List[str],
        cancel_event: Optional[threading.Event] = None,
        max_alive: int = 110,
        connect_timeout: float = 1.1,
        deadline_sec: float = 2.5,
    ) -> List[str]:
        """
        Швидкий паралельний TCP-пінг проксі-серверів (~1.5–2.5 с для 350+ IP):
        миттєво відсіює мертві адреси ще до TLS/HTTP-перевірки та сортує живі за мінімальним пінгом.
        """
        if not candidates:
            return []
        alive: List[Tuple[float, str]] = []
        lock = threading.Lock()
        stop_event = threading.Event()
        deadline = time.monotonic() + deadline_sec

        def _ping(px_url: str) -> None:
            if stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > deadline:
                return
            try:
                parsed = urllib.parse.urlparse(px_url)
                host = parsed.hostname
                port = parsed.port
                if not host or not port:
                    return
                t0 = time.monotonic()
                with socket.create_connection((host, port), timeout=connect_timeout):
                    rtt = time.monotonic() - t0
                with lock:
                    alive.append((rtt, px_url))
                    if len(alive) >= max_alive:
                        stop_event.set()
            except Exception:
                pass

        workers = min(120, max(1, len(candidates)))
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            futures = [pool.submit(_ping, px) for px in candidates]
            try:
                for fut in concurrent.futures.as_completed(futures, timeout=deadline_sec + 0.5):
                    try:
                        fut.result(timeout=0.02)
                    except Exception:
                        pass
                    if stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > deadline:
                        stop_event.set()
                        break
            except concurrent.futures.TimeoutError:
                stop_event.set()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        with lock:
            alive.sort(key=lambda item: item[0])
            return [px for _, px in alive]


    def _find_working_proxies_for_url(
        self,
        target_url: str,
        max_count: int = 12,
        exclude_proxies: Optional[set] = None,
        cancel_event: Optional[threading.Event] = None,
        engine_id: str = "",
        progress_pct: int = 3,
    ) -> List[str]:
        """
        Двоетапний пошук найшвидших проксі:
        1) Паралельно завантажує списки HTTPS/SOCKS5/HTTP проксі й відсіює мертві швидким TCP-пінгом (~2 с).
        2) Паралельно бенчмаркає реальну швидкість на фрагменті до 512 КБ (Range 206), враховуючи
           загальний час (TTFB + передача), і повертає відсортований список від найшвидшого до повільнішого.
        """
        excluded = set(exclude_proxies or ())
        now = time.monotonic()
        with self._proxy_lock:
            bad_set = {
                k for k, v in self._bad_proxies.items() if now - v < self._PROXY_CACHE_TTL_SEC
            }
        excluded.update(bad_set)

        proxy_sources: List[Tuple[str, str]] = [
            ("http", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/https/data.txt"),
            ("socks5h", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt"),
            ("socks5h", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt"),
            ("http", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=4000&country=all&ssl=yes&anonymity=all"),
            ("socks5h", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=socks5&timeout=4000&country=all"),
            ("http", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"),
            ("socks5h", "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/socks5.txt"),
            ("http", "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/http.txt"),
        ]

        def _fetch_source(item: Tuple[str, str]) -> List[str]:
            if cancel_event is not None and cancel_event.is_set():
                return []
            scheme, src = item
            out: List[str] = []
            try:
                r = (tm_ns() or sys.modules[__name__]).requests.get(src, timeout=3.5)
                if r.status_code == 200:
                    for line in r.text.splitlines():
                        raw = line.strip()
                        if not raw or ":" not in raw:
                            continue
                        if "://" in raw:
                            px = raw
                            if px.startswith("socks5://"):
                                px = "socks5h://" + px[len("socks5://"):]
                            elif px.startswith("https://"):
                                px = "http://" + px[len("https://"):]
                        else:
                            px = f"{scheme}://{raw}"
                        if px not in excluded:
                            out.append(px)
                    random.shuffle(out)
            except Exception:
                pass
            return out[:80]

        per_source_lists: List[List[str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(proxy_sources)) as src_pool:
            for res in src_pool.map(_fetch_source, proxy_sources):
                if res:
                    per_source_lists.append(res)

        if cancel_event is not None and cancel_event.is_set():
            return []

        raw_candidates: List[str] = []
        seen = set(excluded)
        idx = 0
        while len(raw_candidates) < 380:
            added_any = False
            for lst in per_source_lists:
                if idx < len(lst):
                    px = lst[idx]
                    if px not in seen:
                        seen.add(px)
                        raw_candidates.append(px)
                        if len(raw_candidates) >= 380:
                            break
                    added_any = True
            if not added_any:
                break
            idx += 1

        if not raw_candidates:
            return []

        # Етап 1: миттєвий TCP-пінг відсіює мертві IP і виводить найближчі проксі на початок
        tcp_alive = self._tcp_prefilter_proxies(
            raw_candidates,
            cancel_event=cancel_event,
            max_alive=110,
            connect_timeout=1.1,
            deadline_sec=2.5,
        )
        candidates = tcp_alive[:90] if tcp_alive else raw_candidates[:120]
        if not candidates or (cancel_event is not None and cancel_event.is_set()):
            return []

        # Етап 2: реальний бенчмарк пропускної здатності до 512 КБ (Range 206)
        # Елемент: (rank_score, score_bps, ttfb, supports_range, total_size, resolved_url, px_url)
        results: List[Tuple[float, float, float, bool, int, str, str]] = []
        lock = threading.Lock()
        stop_event = threading.Event()
        active_probe_resps: set[Any] = set()
        resp_lock = threading.Lock()
        is_pt = urllib.parse.urlparse(target_url).path.lower().endswith(".pt")
        is_zip = urllib.parse.urlparse(target_url).path.lower().endswith(".zip")
        probe_bytes = 524288  # 512 КБ для чесного виміру реальної швидкості без ілюзії буфера
        probe_start = time.monotonic()
        probe_deadline = probe_start + 9.0
        checked_count = 0
        last_ui_emit = 0.0
        total_to_check = len(candidates)

        def _maybe_emit_search_ui(force: bool = False) -> None:
            nonlocal last_ui_emit
            if not engine_id:
                return
            now_t = time.monotonic()
            if not force and (now_t - last_ui_emit) < 0.35:
                return
            last_ui_emit = now_t
            found_n = len(results)
            best_bps = max((item[1] for item in results), default=0.0)
            best_str = self._format_speed_label(best_bps) if best_bps > 0 else "..."
            self.download_progress.emit(
                engine_id,
                max(2, min(98, progress_pct)),
                tr(
                    "tts.dl.proxy_benchmark",
                    "Пошук найшвидших проксі: перевірено {checked}/{total}, робочих {found} ({best})...",
                    checked=checked_count,
                    total=total_to_check,
                    found=found_n,
                    best=best_str,
                ),
            )

        def _probe(px_url: str) -> None:
            nonlocal checked_count
            if stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > probe_deadline:
                return
            t0 = time.monotonic()
            resp = None
            try:
                resp = (tm_ns() or sys.modules[__name__]).requests.get(
                    target_url,
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Range": f"bytes=0-{probe_bytes - 1}",
                        "Accept-Encoding": "identity",
                    },
                    proxies={"http": px_url, "https": px_url},
                    stream=True,
                    timeout=(3.0, 3.5),
                )
                with resp_lock:
                    active_probe_resps.add(resp)
                if resp.status_code not in (200, 206):
                    return
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    return

                supports_range = resp.status_code == 206
                total_sz = (
                    self._parse_content_range_total(resp.headers.get("Content-Range", ""))
                    if supports_range
                    else int(resp.headers.get("Content-Length", 0) or 0)
                )
                resolved_u = str(getattr(resp, "url", "") or target_url)
                t_headers = time.monotonic()
                ttfb = max(0.01, t_headers - t0)

                sample = bytearray()
                t_first_chunk: Optional[float] = None
                first_chunk_len = 0
                body_deadline = min(probe_deadline, t_headers + 3.2)

                for chunk in resp.iter_content(chunk_size=32768):
                    if stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()):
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
                    if len(sample) >= probe_bytes or time.monotonic() >= body_deadline:
                        break

                min_sample = min(32768, total_sz) if total_sz > 0 else 32768
                if len(sample) < max(512, min_sample):
                    return
                if (is_pt or is_zip) and bytes(sample[:2]) != b"PK":
                    return

                t_end = time.monotonic()
                total_elapsed = max(0.05, t_end - t0)
                effective_bps = len(sample) / total_elapsed
                bytes_after_first = len(sample) - first_chunk_len
                if t_first_chunk is not None and bytes_after_first >= 65536 and (t_end - t_first_chunk) >= 0.12:
                    sustained_bps = bytes_after_first / (t_end - t_first_chunk)
                    score_bps = 0.6 * sustained_bps + 0.4 * effective_bps
                else:
                    score_bps = effective_bps

                rank_score = score_bps * (1.15 if supports_range else 0.85)

                with lock:
                    results.append((rank_score, score_bps, ttfb, supports_range, total_sz, resolved_u, px_url))
                    fast_count = sum(1 for item in results if item[1] >= 300 * 1024 and item[3])
                    decent_count = sum(1 for item in results if item[1] >= 150 * 1024 and item[3])
                    elapsed_all = time.monotonic() - probe_start
                    if fast_count >= 5:
                        stop_event.set()
                    elif elapsed_all >= 3.0 and len(results) >= max(max_count, 8) and decent_count >= 5:
                        stop_event.set()
            except Exception:
                pass
            finally:
                with lock:
                    checked_count += 1
                    _maybe_emit_search_ui()
                if resp is not None:
                    with resp_lock:
                        active_probe_resps.discard(resp)
                    self._close_response_immediately(resp)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(45, len(candidates)))
        try:
            futures = [pool.submit(_probe, px) for px in candidates]
            done_deadline = probe_deadline + 0.5
            try:
                for fut in concurrent.futures.as_completed(futures, timeout=10.0):
                    try:
                        fut.result(timeout=0.05)
                    except Exception:
                        pass
                    if stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > done_deadline:
                        stop_event.set()
                        break
            except concurrent.futures.TimeoutError:
                stop_event.set()
        finally:
            stop_event.set()
            with resp_lock:
                to_close = list(active_probe_resps)
                active_probe_resps.clear()
            for r_obj in to_close:
                self._close_response_immediately(r_obj)
            pool.shutdown(wait=False, cancel_futures=True)

        with lock:
            results.sort(key=lambda item: (item[0], -item[2]), reverse=True)
            top_items = results[:max_count]
            ranked = [item[6] for item in top_items]

        if ranked:
            host = urllib.parse.urlparse(target_url).netloc.lower()
            speeds_map = {item[6]: item[1] for item in top_items}
            range_items = [item for item in top_items if item[3] and item[4] > 0]
            known_total = range_items[0][4] if range_items else 0
            known_resolved = range_items[0][5] if range_items else ""
            with self._proxy_lock:
                self._proxy_cache[host] = (time.monotonic(), list(ranked))
                self._proxy_meta[host] = {
                    "ts": time.monotonic(),
                    "url": target_url,
                    "total": known_total,
                    "supports_range": bool(range_items),
                    "resolved_url": known_resolved,
                    "speeds": speeds_map,
                }
            top_speed = self._format_speed_label(top_items[0][1])
            print(
                f"[TTSManager] Відібрано {len(ranked)} найшвидших проксі для {host} "
                f"(найкращий: {top_items[0][6]} ~ {top_speed}, Range206={bool(range_items)})",
                file=sys.stderr,
                flush=True,
            )
        return ranked
