"""
core/local_tts_worker.py — Ізольований фоновий процес для важких локальних TTS-рушіїв
(Silero/PyTorch, HolosTTS, TeraTTS, Piper).

Виносить імпорт PyTorch/ONNX Runtime, завантаження `.pt`/`.onnx` моделей, прогрів та
інференс у окремий Python-процес із власним GIL, Global Import Lock та пріоритетом
`BELOW_NORMAL_PRIORITY_CLASS` під час прогріву — завдяки чому GUI Qt не підвисає.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import BASE_DIR, DATA_DIR, ENGINES_DIR, config
from core.lazy_import import lazy_module

np = lazy_module("numpy")

WORKER_ENGINE_IDS = ("silero", "holos", "teratts", "piper")
_READY_PREFIX = "SV_TTS_WORKER_READY "
_MAX_FRAME_BYTES = 256 * 1024 * 1024  # 256 МБ запобіжник


class LocalWorkerCrashError(RuntimeError):
    """Внутрішня помилка IPC або падіння фонового TTS-процесу (придатна для fallback/перезапуску)."""


def _send_frame(sock: socket.socket, header: Dict[str, Any], payload: bytes = b"") -> None:
    meta = json.dumps(header, ensure_ascii=False).encode("utf-8")
    sock.sendall(struct.pack(">I", len(meta)) + meta)
    if payload:
        sock.sendall(payload)


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    if size <= 0:
        return b""
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise LocalWorkerCrashError("TTS worker closed socket unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _recv_frame(sock: socket.socket) -> Tuple[Dict[str, Any], bytes]:
    raw_len = _recv_exact(sock, 4)
    (meta_len,) = struct.unpack(">I", raw_len)
    if meta_len <= 0 or meta_len > 16 * 1024 * 1024:
        raise LocalWorkerCrashError(f"Invalid TTS worker metadata length: {meta_len}")
    meta = json.loads(_recv_exact(sock, meta_len).decode("utf-8"))
    pcm_len = int(meta.get("pcm_len", 0) or 0)
    if pcm_len < 0 or pcm_len > _MAX_FRAME_BYTES:
        raise LocalWorkerCrashError(f"Invalid TTS worker PCM length: {pcm_len}")
    pcm_bytes = _recv_exact(sock, pcm_len) if pcm_len > 0 else b""
    return meta, pcm_bytes


def _set_worker_process_low_priority(low: bool) -> None:
    """Керує пріоритетом процесу та потоку воркера: низький для прогріву, звичайний для синтезу."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel32.SetThreadPriority.restype = wintypes.BOOL
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -1 if low else 0)

        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        below_normal = 0x00004000
        normal = 0x00000020
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), below_normal if low else normal)
    except Exception:
        pass


class _WorkerEngineHost:
    """Мінімальний сумісний хост без PySide6/PortAudio для адаптерів local TTS у воркері."""

    def __init__(self) -> None:
        from core.tts.engines import HolosEngine, PiperEngine, SileroEngine, TeraTTSEngine
        from core.tts.specs import ENGINE_SPECS

        self._engines_dir = ENGINES_DIR
        self._specs = ENGINE_SPECS
        self._model_lock = threading.RLock()
        self._import_lock = threading.RLock()
        self._piper_cache: Dict[str, Any] = {}
        self._silero_cache: Dict[str, Any] = {}
        self._silero_importers: Dict[str, Any] = {}
        self._holos_model: Any = None
        self._holos_stress: Any = None
        self._holos_stanza_stress: Any = None
        self._holos_stanza_started: bool = False
        self._holos_first_inference_logged: bool = False
        self._teratts_model: Any = None
        self._teratts_accent: Any = None
        self._piper_dynamic_cache: Dict[str, Dict[str, Any]] = {}
        self._piper_dynamic_failed_ts: float = 0.0
        self._warmed_models: set = set()
        self._app_language: str = str(config.get("app_language", "uk") or "uk").strip().lower() or "uk"
        self._engines: Dict[str, Any] = {
            "piper": PiperEngine(self),
            "silero": SileroEngine(self),
            "holos": HolosEngine(self),
            "teratts": TeraTTSEngine(self),
        }

    def _current_lang(self) -> str:
        return self._app_language or "uk"

    def set_app_language(self, lang: str) -> None:
        clean = str(lang or "").strip().lower()
        if clean:
            self._app_language = clean
            try:
                config._data["app_language"] = clean
            except Exception:
                pass

    def get_files_for_engine(self, engine_id: str) -> List[Tuple[str, str]]:
        if engine_id == "piper":
            spec_files = self._specs.get("piper", {}).get("files", [])
            lang = self._current_lang()
            filtered = [(fn, url) for fn, url, l_code in spec_files if l_code == lang]
            if filtered:
                return filtered
            _, dyn_files = self._get_dynamic_piper_for_lang(lang)
            return dyn_files
        spec_files = self._specs.get(engine_id, {}).get("files", [])
        if engine_id in ("silero", "holos"):
            lang = self._current_lang()
            filtered = [(fn, url) for fn, url, l_code in spec_files if l_code == lang]
            if filtered:
                return filtered
            if engine_id == "holos":
                return []
            return [(fn, url) for fn, url, l_code in spec_files if l_code == "uk"]
        return [(item[0], item[1]) for item in spec_files]

    def _get_dynamic_piper_for_lang(self, target_lang: str) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
        lang = str(target_lang or "").strip().lower()
        if not lang:
            return [], []
        if lang in self._piper_dynamic_cache:
            entry = self._piper_dynamic_cache[lang]
            return list(entry.get("voices", [])), [tuple(x) for x in entry.get("files", [])]
        cache_file = DATA_DIR / "piper_voices_cache.json"
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    for k, v in cached.items():
                        if isinstance(v, dict):
                            self._piper_dynamic_cache[str(k).lower()] = v
                    if lang in self._piper_dynamic_cache:
                        entry = self._piper_dynamic_cache[lang]
                        return list(entry.get("voices", [])), [tuple(x) for x in entry.get("files", [])]
            except Exception:
                pass
        return [], []

    def _release_silero_cache_locked(self) -> None:
        self._silero_cache.clear()
        self._silero_importers.clear()

    @staticmethod
    def _build_fast_uk_stress():
        from core.tts.engines.holos import HolosEngine

        return HolosEngine.build_fast_uk_stress()

    def handle_command(self, req: Dict[str, Any]) -> Tuple[Dict[str, Any], bytes]:
        cmd = str(req.get("cmd", "") or "").strip().lower()
        if req.get("app_language"):
            self.set_app_language(str(req["app_language"]))

        if cmd == "ping":
            return {"ok": True}, b""

        if cmd == "status":
            loaded = [eid for eid, eng in self._engines.items() if eng.is_loaded()]
            return {"ok": True, "loaded": loaded}, b""

        if cmd == "unload":
            target = str(req.get("engine_id", "all") or "all").strip().lower()
            if target == "all":
                for eng in self._engines.values():
                    try:
                        eng.unload()
                    except Exception:
                        pass
            elif target in self._engines:
                self._engines[target].unload()
            return {"ok": True}, b""

        if cmd == "warmup":
            eid = str(req.get("engine_id", "") or "").strip().lower()
            vid = str(req.get("voice_id", "") or "").strip()
            v_lang = str(req.get("lang", "") or self._current_lang()).strip().lower()
            eng = self._engines.get(eid)
            if eng is None:
                return {"ok": False, "error": f"Unknown engine: {eid}"}, b""
            _set_worker_process_low_priority(True)
            try:
                ok = bool(eng.warmup(vid, lang=v_lang))
                return {"ok": True, "warmed": ok}, b""
            except Exception as exc:
                return {"ok": False, "error": str(exc), "exc_type": type(exc).__name__}, b""
            finally:
                _set_worker_process_low_priority(False)

        if cmd == "synthesize":
            eid = str(req.get("engine_id", "") or "").strip().lower()
            vid = str(req.get("voice_id", "") or "").strip()
            text = str(req.get("text", "") or "")
            speed = float(req.get("speed", 1.0) or 1.0)
            eng = self._engines.get(eid)
            if eng is None:
                return {"ok": False, "error": f"Unknown engine: {eid}"}, b""
            _set_worker_process_low_priority(False)
            try:
                samples, sr = eng.synthesize(text, vid, speed)
                arr = np.ascontiguousarray(np.asarray(samples, dtype=np.float32).reshape(-1))
                pcm_bytes = arr.tobytes()
                return {"ok": True, "sr": int(sr), "pcm_len": len(pcm_bytes)}, pcm_bytes
            except Exception as exc:
                return {"ok": False, "error": str(exc), "exc_type": type(exc).__name__}, b""

        if cmd == "shutdown":
            for eng in self._engines.values():
                try:
                    eng.unload()
                except Exception:
                    pass
            return {"ok": True, "shutdown": True}, b""

        return {"ok": False, "error": f"Unknown command: {cmd}"}, b""


def run_worker_cli() -> int:
    """Точка входу для дочірнього процесу `--tts-worker`."""
    try:
        raw_init = sys.stdin.buffer.readline().decode("utf-8", errors="replace").strip()
        init_cfg = json.loads(raw_init) if raw_init else {}
    except Exception:
        return 2
    token = str(init_cfg.get("token", "") or "").strip()
    if not token:
        return 2

    _set_worker_process_low_priority(True)
    host = _WorkerEngineHost()
    exec_lock = threading.Lock()
    stop_event = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    srv.settimeout(1.0)
    port = int(srv.getsockname()[1])

    parent_pid = int(init_cfg.get("parent_pid", 0) or 0)

    def _parent_watchdog() -> None:
        # Блокуюче читання stdin на Windows гальмує завантаження DLL (numpy/torch) в основному потоці,
        # тому стежимо за батьківським процесом через WaitForSingleObject із таймаутом.
        try:
            if os.name == "nt" and parent_pid > 0:
                import ctypes
                from ctypes import wintypes

                k32 = ctypes.windll.kernel32
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                k32.WaitForSingleObject.restype = wintypes.DWORD
                handle = k32.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE
                if handle:
                    while not stop_event.is_set():
                        if k32.WaitForSingleObject(handle, 1000) == 0:  # WAIT_OBJECT_0: батьків немає
                            stop_event.set()
                            os._exit(0)
                    return
            while not stop_event.is_set():
                time.sleep(2.0)
        except Exception:
            pass

    threading.Thread(target=_parent_watchdog, daemon=True, name="WorkerParentWatchdog").start()

    sys.stdout.write(f"{_READY_PREFIX}{port}\n")
    sys.stdout.flush()

    try:
        while not stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(180.0)
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                req, _ = _recv_frame(conn)
                if not secrets.compare_digest(str(req.get("token", "") or ""), token):
                    _send_frame(conn, {"ok": False, "error": "Unauthorized"})
                    continue
                with exec_lock:
                    resp, payload = host.handle_command(req)
                _send_frame(conn, resp, payload)
                if resp.get("shutdown"):
                    stop_event.set()
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
    finally:
        try:
            srv.close()
        except Exception:
            pass
    return 0


class LocalTTSWorkerClient:
    """Клієнт керування ізольованим subprocess-воркером для Silero / Holos / TeraTTS / Piper."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rpc_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._port: int = 0
        self._token: str = ""
        self._drain_thread: Optional[threading.Thread] = None

    @staticmethod
    def _build_launch_cmd() -> List[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--tts-worker"]
        main_script = BASE_DIR / "main.py"
        return [sys.executable, str(main_script), "--tts-worker"]

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and self._port > 0

    def _start_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None and self._port > 0:
            return
        self._terminate_locked()

        cmd = self._build_launch_cmd()
        token = secrets.token_hex(24)
        extra_kw: Dict[str, Any] = {}
        if os.name == "nt":
            create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            below_normal = 0x00004000
            extra_kw["creationflags"] = create_no_window | below_normal

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            **extra_kw,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            init_line = json.dumps({"token": token, "parent_pid": os.getpid()}) + "\n"
            proc.stdin.write(init_line.encode("utf-8"))
            proc.stdin.flush()

            port = 0
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                line_bytes = proc.stdout.readline()
                if not line_bytes:
                    raise LocalWorkerCrashError("TTS worker exited before becoming ready")
                text = line_bytes.decode("utf-8", errors="replace").strip()
                if text.startswith(_READY_PREFIX):
                    port = int(text[len(_READY_PREFIX):].strip())
                    break
                if text:
                    print(f"[TTSWorker] {text}", flush=True)
            if port <= 0:
                raise LocalWorkerCrashError("Timed out waiting for TTS worker READY handshake")

            def _drain_stdout(pipe_out) -> None:
                try:
                    for raw in iter(pipe_out.readline, b""):
                        msg = raw.decode("utf-8", errors="replace").rstrip()
                        if msg:
                            print(f"[TTSWorker] {msg}", flush=True)
                except Exception:
                    pass

            dt = threading.Thread(target=_drain_stdout, args=(proc.stdout,), daemon=True, name="TTSWorkerLogDrain")
            dt.start()

            self._proc = proc
            self._port = port
            self._token = token
            self._drain_thread = dt
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            raise

    def _terminate_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._port = 0
        self._token = ""
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _request(self, payload: Dict[str, Any], *, timeout: float = 120.0, ensure_started: bool = True) -> Tuple[Dict[str, Any], bytes]:
        with self._rpc_lock:
            with self._lock:
                if ensure_started:
                    self._start_locked()
                elif self._proc is None or self._proc.poll() is not None or self._port <= 0:
                    return {"ok": True}, b""
                port = self._port
                token = self._token

            req = dict(payload)
            req["token"] = token
            sock: Optional[socket.socket] = None
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
                sock.settimeout(timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                _send_frame(sock, req)
                return _recv_frame(sock)
            except LocalWorkerCrashError:
                with self._lock:
                    self._terminate_locked()
                raise
            except (OSError, json.JSONDecodeError, struct.error, ValueError) as exc:
                with self._lock:
                    self._terminate_locked()
                raise LocalWorkerCrashError(f"TTS worker IPC failed: {exc}") from exc
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass

    def warmup(self, engine_id: str, voice_id: str, *, lang: str = "", app_language: str = "") -> bool:
        resp, _ = self._request(
            {
                "cmd": "warmup",
                "engine_id": engine_id,
                "voice_id": voice_id,
                "lang": lang,
                "app_language": app_language,
            },
            timeout=180.0,
        )
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error") or "Worker warmup failed"))
        return bool(resp.get("warmed", True))

    def synthesize(
        self,
        engine_id: str,
        voice_id: str,
        text: str,
        speed: float,
        *,
        app_language: str = "",
        timeout: float = 180.0,
    ) -> Tuple[Any, int]:
        resp, pcm_bytes = self._request(
            {
                "cmd": "synthesize",
                "engine_id": engine_id,
                "voice_id": voice_id,
                "text": text,
                "speed": float(speed),
                "app_language": app_language,
            },
            timeout=timeout,
        )
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error") or "Worker synthesis failed"))
        sr = int(resp.get("sr", 24000) or 24000)
        arr = np.frombuffer(pcm_bytes, dtype=np.float32).copy()
        return arr, sr

    def unload(self, engine_id: str = "all") -> None:
        if not self.is_running():
            return
        try:
            self._request(
                {"cmd": "unload", "engine_id": engine_id},
                timeout=10.0,
                ensure_started=False,
            )
        except Exception:
            with self._lock:
                self._terminate_locked()

    def loaded_engines(self) -> List[str]:
        if not self.is_running():
            return []
        try:
            resp, _ = self._request({"cmd": "status"}, timeout=5.0, ensure_started=False)
            return list(resp.get("loaded") or [])
        except Exception:
            return []

    def shutdown(self) -> None:
        if not self.is_running():
            with self._lock:
                self._terminate_locked()
            return
        try:
            self._request({"cmd": "shutdown"}, timeout=3.0, ensure_started=False)
        except Exception:
            pass
        with self._lock:
            self._terminate_locked()
