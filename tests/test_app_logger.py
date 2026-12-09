import datetime
import io
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.app_logger import (
    MAX_LOG_FILES,
    TimestampedLogStream,
    UIWatchdog,
    build_crash_report_zip,
    build_diagnostics_zip,
    build_github_issue_url,
    clear_pending_freeze,
    consume_pending_crash_report,
    create_session_log_path,
    format_all_threads_dump,
    mark_session_clean_exit,
    mark_session_started,
    open_session_log_streams,
    prune_old_logs,
    record_pending_crash,
    rotate_crash_log_if_needed,
    sanitize_log_text,
)


class _StrictAsciiStream:
    encoding = "ascii"

    def __init__(self) -> None:
        self.chunks: list[str] = []

    def write(self, text: str) -> int:
        text.encode("ascii")
        self.chunks.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


class AppLoggerTests(unittest.TestCase):
    def test_creates_unique_per_launch_log_and_keeps_max_five(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            # Нецільовий файл не повинен видалятися
            unrelated = logs_dir / "notes.txt"
            unrelated.write_text("keep", encoding="utf-8")

            base_dt = datetime.datetime(2026, 11, 23, 20, 0, 0)
            created: list[Path] = []
            for idx in range(7):
                dt = base_dt + datetime.timedelta(seconds=idx)
                p = create_session_log_path(logs_dir, now=dt, max_files=MAX_LOG_FILES)
                p.write_text(f"run {idx}\n", encoding="utf-8")
                ts = dt.timestamp()
                os.utime(p, (ts, ts))
                created.append(p)

            remaining = sorted(p.name for p in logs_dir.glob("app_*.log"))
            self.assertEqual(len(remaining), MAX_LOG_FILES)
            self.assertEqual(remaining, [p.name for p in created[-MAX_LOG_FILES:]])
            self.assertTrue(unrelated.exists())

    def test_same_second_launch_does_not_overwrite_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            dt = datetime.datetime(2026, 11, 23, 20, 15, 30)
            first = create_session_log_path(logs_dir, now=dt, max_files=5)
            first.write_text("first\n", encoding="utf-8")

            second = create_session_log_path(logs_dir, now=dt, max_files=5)
            second.write_text("second\n", encoding="utf-8")

            self.assertNotEqual(first, second)
            self.assertEqual(first.read_text(encoding="utf-8"), "first\n")
            self.assertEqual(second.read_text(encoding="utf-8"), "second\n")

    def test_timestamped_stream_formats_lines_and_handles_partial_writes(self) -> None:
        buf = io.StringIO()
        stream = TimestampedLogStream(buf)
        stream.write("Hello ")
        stream.write("world\nSecond line\n\nThird")
        stream.write("\n")
        stream.flush()

        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 4)
        ts_pattern = r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
        self.assertRegex(lines[0], ts_pattern + r"Hello world$")
        self.assertRegex(lines[1], ts_pattern + r"Second line$")
        self.assertEqual(lines[2], "")
        self.assertRegex(lines[3], ts_pattern + r"Third$")

    def test_console_encoding_error_does_not_break_file_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            ascii_console = _StrictAsciiStream()
            log_path, raw_file, out_stream, err_stream = open_session_log_streams(
                logs_dir,
                orig_stdout=ascii_console,  # type: ignore[arg-type]
                orig_stderr=None,
                max_files=5,
            )
            try:
                out_stream.write("[SilentVoice] Запуск програми...\n")
                err_stream.write("[Qt] Тестове попередження\n")
                out_stream.flush()
                err_stream.flush()
            finally:
                raw_file.close()

            content = log_path.read_text(encoding="utf-8")
            self.assertIn("[SilentVoice] Запуск програми...", content)
            self.assertIn("[Qt] Тестове попередження", content)
            self.assertEqual(len(ascii_console.chunks), 1)
            self.assertRegex(
                ascii_console.chunks[0],
                r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[SilentVoice\] ",
            )

    def test_prune_old_logs_explicit_keep_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            for idx in range(4):
                p = logs_dir / f"app_2026-11-23_20-00-0{idx}.log"
                p.write_text("x", encoding="utf-8")
                ts = 1_700_000_000 + idx
                os.utime(p, (ts, ts))
            removed = prune_old_logs(logs_dir, keep_count=2)
            self.assertEqual(len(removed), 2)
            self.assertEqual(len(list(logs_dir.glob("app_*.log"))), 2)

    def test_format_all_threads_dump_includes_main_thread(self) -> None:
        dump = format_all_threads_dump()
        self.assertIn("MainThread", dump)
        self.assertIn("test_format_all_threads_dump_includes_main_thread", dump)

    def test_ui_watchdog_detects_freeze_and_recovery(self) -> None:
        freeze_events: list[tuple[float, str]] = []
        recover_events: list[float] = []
        got_freeze = threading.Event()
        got_recover = threading.Event()

        def _on_freeze(stalled: float, dump: str) -> None:
            freeze_events.append((stalled, dump))
            got_freeze.set()

        def _on_recover(stalled: float) -> None:
            recover_events.append(stalled)
            got_recover.set()

        wd = UIWatchdog(
            on_freeze=_on_freeze,
            on_recover=_on_recover,
            timeout_sec=0.08,
            check_interval_sec=0.02,
            repeat_dump_sec=5.0,
        )
        wd.start()
        try:
            self.assertTrue(got_freeze.wait(timeout=1.5), "Watchdog did not detect freeze")
            self.assertEqual(len(freeze_events), 1)
            self.assertGreaterEqual(freeze_events[0][0], 0.08)
            self.assertIn("MainThread", freeze_events[0][1])

            wd.heartbeat()
            self.assertTrue(got_recover.wait(timeout=0.5), "Watchdog did not report recovery")
            self.assertEqual(len(recover_events), 1)
        finally:
            wd.stop()

    def test_rotate_crash_log_if_needed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crash_path = Path(tmp) / "crash.log"
            crash_path.write_text("x" * 200, encoding="utf-8")
            rotated = rotate_crash_log_if_needed(crash_path, max_bytes=100)
            self.assertTrue(rotated)
            self.assertFalse(crash_path.exists())
            backup = Path(tmp) / "crash.log.old"
            self.assertTrue(backup.exists())
            self.assertEqual(len(backup.read_text(encoding="utf-8")), 200)

    def test_sanitize_log_text_masks_usernames_and_tokens(self) -> None:
        raw = r"Error at C:\Users\AliceSmith\AppData\Local\SilentVoice and Bearer sk-1234567890abcdef"
        cleaned = sanitize_log_text(raw)
        self.assertNotIn("AliceSmith", cleaned)
        self.assertIn(r"C:\Users\<USER>", cleaned)
        self.assertNotIn("sk-1234567890abcdef", cleaned)
        self.assertIn("Bearer <REDACTED>", cleaned)

    def test_pending_crash_lifecycle_and_recovered_freeze_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            logs_dir = data_dir / "logs"
            crash_log = data_dir / "crash.log"

            # 1. Тимчасове зависання, яке відновилося — не повинно показувати діалог
            record_pending_crash(data_dir, "freeze", "UI freeze (12.1s)", "app_1.log")
            clear_pending_freeze(data_dir)
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

            # 2. Справжній краш — повертається один раз і одразу очищується
            record_pending_crash(data_dir, "crash", "RuntimeError: boom", "app_2.log")
            first = consume_pending_crash_report(data_dir, crash_log, logs_dir)
            self.assertIsNotNone(first)
            assert first is not None
            self.assertEqual(first["kind"], "crash")
            self.assertEqual(first["session_log"], "app_2.log")
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

            # 3. Нативний краш (crash.log виріс, але clean_exit=False)
            crash_log.write_text("old\n", encoding="utf-8")
            mark_session_started(data_dir, "app_3.log", crash_log)
            crash_log.write_text("old\nFatal Python error: Segmentation fault\n", encoding="utf-8")
            native = consume_pending_crash_report(data_dir, crash_log, logs_dir)
            self.assertIsNotNone(native)
            assert native is not None
            self.assertEqual(native["kind"], "native_crash")
            self.assertIn("Segmentation fault", native["summary"])

            # 3b. Нефатальний Windows COM first-chance виняток 0x8001010d — НЕ повинен викликати діалог крашу
            mark_session_started(data_dir, "app_3b.log", crash_log)
            with open(crash_log, "a", encoding="utf-8") as fh:
                fh.write("Windows fatal exception: code 0x8001010d\n\nCurrent thread 0x1:\n  File main.py\n")
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

            # 3c. Справжній NTSTATUS краш 0xc0000409 / access violation у потоці з Python-фреймом — повинен показати діалог
            mark_session_started(data_dir, "app_3c.log", crash_log)
            with open(crash_log, "a", encoding="utf-8") as fh:
                fh.write("Windows fatal exception: access violation\n\nCurrent thread 0x1 (most recent call first):\n  File main.py, line 10\n")
            av = consume_pending_crash_report(data_dir, crash_log, logs_dir)
            self.assertIsNotNone(av)
            assert av is not None
            self.assertIn("access violation", av["summary"])

            # 3d. Сторонній нативний потік Windows без Python-фрейму (<no Python frame>, напр. драйвер/оверлей VEH) — НЕ повинен лякати діалогом
            mark_session_started(data_dir, "app_3d.log", crash_log)
            with open(crash_log, "a", encoding="utf-8") as fh:
                fh.write(
                    "Windows fatal exception: access violation\n\n"
                    "Current thread 0x6830 (most recent call first):\n"
                    "  <no Python frame>\n\n"
                    "Thread 0x2030 (most recent call first):\n"
                    '  File "main.py", line 648 in main\n'
                )
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

            # 3e. Тимчасовий [UI FREEZE] з подальшим [UI RECOVERED] у crash.log навіть при clean_exit=False (напр. після taskkill) — НЕ є крашем
            mark_session_started(data_dir, "app_3e.log", crash_log)
            with open(crash_log, "a", encoding="utf-8") as fh:
                fh.write(
                    "[2026-11-30 03:45:52] [UI FREEZE] Головний потік не відповідає вже 12.3 с:\n"
                    "[2026-11-30 03:46:08] [UI RECOVERED] Головний потік відновив роботу після 28.2 с.\n"
                )
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

            # 4. Коректне завершення — не показує діалог
            mark_session_started(data_dir, "app_4.log", crash_log)
            mark_session_clean_exit(data_dir)
            self.assertIsNone(consume_pending_crash_report(data_dir, crash_log, logs_dir))

    def test_build_crash_report_zip_excludes_config_and_sanitizes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            logs_dir = data_dir / "logs"
            logs_dir.mkdir()
            crash_log = data_dir / "crash.log"
            (data_dir / "config.json").write_text('{"api_key": "SECRET"}', encoding="utf-8")
            crash_log.write_text(r"Traceback at C:\Users\Tester\main.py", encoding="utf-8")
            (logs_dir / "app_test.log").write_text(r"[2026-11-23 20:00:00] C:\Users\Tester\ok", encoding="utf-8")

            report_info = {
                "kind": "freeze",
                "summary": "UI freeze (15.0s)",
                "session_log": "app_test.log",
                "timestamp": "2026-11-23 20:00:15",
            }
            zp = build_crash_report_zip(data_dir, crash_log, logs_dir, report_info, app_version="1.0.1")
            self.assertTrue(zp.exists())

            with zipfile.ZipFile(zp, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("system_info.txt", names)
                self.assertIn("crash.log", names)
                self.assertIn("app_test.log", names)
                self.assertNotIn("config.json", names)
                self.assertNotIn("Tester", zf.read("crash.log").decode("utf-8"))
                self.assertNotIn("Tester", zf.read("app_test.log").decode("utf-8"))

            url = build_github_issue_url(
                "https://github.com/blaite164/SilentVoice-TTS",
                report_info,
                app_version="1.0.1",
                zip_name=zp.name,
            )
            self.assertTrue(url.startswith("https://github.com/blaite164/SilentVoice-TTS/issues/new?"))
            self.assertIn("Freeze", url)
            self.assertIn(zp.name, url)

    def test_run_in_background_handles_destroyed_parent_safely(self) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent, QObject
        from PySide6.QtWidgets import QApplication
        from shiboken6 import isValid
        from ui.dialogs import _ACTIVE_BG_BRIDGES, run_in_background

        app = QApplication.instance() or QApplication([])
        assert app is not None

        # 1) Normal delivery when parent stays alive
        parent_ok = QObject()
        received: list[tuple[object, str]] = []
        done_ev = threading.Event()

        def on_ok(val: object, err: str) -> None:
            received.append((val, err))
            done_ev.set()

        run_in_background(parent_ok, lambda: "hello", on_done=on_ok)
        deadline = time.monotonic() + 3.0
        while not done_ev.is_set() and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        self.assertEqual(received, [("hello", "")])

        # 2) Parent destroyed before background task finishes — must NOT crash or deliver
        parent_dead = QObject()
        gate = threading.Event()
        worker_done = threading.Event()
        delivered_after_destroy: list[tuple[object, str]] = []

        def slow_task() -> str:
            gate.wait(timeout=2.0)
            worker_done.set()
            return "too_late"

        run_in_background(
            parent_dead,
            slow_task,
            on_done=lambda v, e: delivered_after_destroy.append((v, e)),
        )
        parent_dead.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()
        self.assertFalse(isValid(parent_dead))

        gate.set()
        self.assertTrue(worker_done.wait(timeout=2.0))
        time.sleep(0.05)
        QCoreApplication.processEvents()
        self.assertEqual(delivered_after_destroy, [])
        self.assertEqual(len(_ACTIVE_BG_BRIDGES), 0)

    def test_console_excepthook_ignores_keyboard_interrupt(self) -> None:
        from unittest.mock import patch
        import main as app_main

        with (
            patch.object(app_main, "record_pending_crash") as mock_record,
            patch.object(app_main, "mark_session_clean_exit") as mock_clean,
            patch.object(app_main.sys, "__excepthook__") as mock_orig,
        ):
            app_main._console_excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
            mock_record.assert_not_called()
            mock_clean.assert_called_once()
            mock_orig.assert_called_once()

    def test_build_diagnostics_zip_collects_logs_and_masks_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            logs_dir = data_dir / "logs"
            logs_dir.mkdir()
            crash_log = data_dir / "crash.log"
            (data_dir / "config.json").write_text('{"api_key": "SECRET"}', encoding="utf-8")
            crash_log.write_text(r"Freeze at C:\Users\Tester\app", encoding="utf-8")
            (logs_dir / "app_2026-12-03_01-00-00.log").write_text(
                r"[2026-12-03 01:00:00] Bearer secret-token-123456 C:\Users\Tester\log",
                encoding="utf-8",
            )
            out_zip = data_dir / "custom_diag.zip"
            res = build_diagnostics_zip(
                data_dir,
                crash_log,
                logs_dir,
                app_version="1.1.1",
                output_path=out_zip,
            )
            self.assertEqual(res, out_zip)
            self.assertTrue(out_zip.is_file())
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("system_info.txt", names)
                self.assertIn("crash.log", names)
                self.assertIn("logs/app_2026-12-03_01-00-00.log", names)
                self.assertNotIn("config.json", names)
                log_body = zf.read("logs/app_2026-12-03_01-00-00.log").decode("utf-8")
                self.assertNotIn("Tester", log_body)
                self.assertNotIn("secret-token-123456", log_body)

    def test_compute_centered_explorer_rect_handles_dpi_and_monitors(self) -> None:
        from ui.dialogs import compute_centered_explorer_rect

        cases = [
            # 100% 1080p
            (0, 0, 1920, 1040, 96, 880, 560),
            # 130% ~125 DPI on 1080p
            (0, 0, 1920, 1040, 125, 1100, 700),
            # 200% 4K
            (0, 0, 3840, 2080, 192, 1760, 1120),
            # Small laptop display
            (0, 0, 1366, 728, 96, 600, 400),
            # Negative multi-monitor coordinates at 130% DPI
            (-1920, 0, 0, 1040, 125, 1100, 700),
        ]
        for left, top, right, bottom, dpi, min_expected_w, min_expected_h in cases:
            x, y, w, h = compute_centered_explorer_rect(left, top, right, bottom, dpi=dpi)
            work_w = right - left
            work_h = bottom - top
            self.assertGreaterEqual(w, min_expected_w)
            self.assertGreaterEqual(h, min_expected_h)
            self.assertGreaterEqual(x, left)
            self.assertGreaterEqual(y, top)
            self.assertLessEqual(x + w, right)
            self.assertLessEqual(y + h, bottom)
            # Centered within +/-1 px rounding
            self.assertAlmostEqual(x + w / 2.0, left + work_w / 2.0, delta=1.5)
            self.assertAlmostEqual(y + h / 2.0, top + work_h / 2.0, delta=1.5)

    def test_format_explorer_args_and_fallback_when_shellexecute_fails(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from PySide6.QtCore import QUrl
        from ui.dialogs import open_in_explorer
        from ui.dialogs.common import _format_explorer_args

        p_file = Path(r"C:\Users\Test User\SilentVoice_crash_test.zip")
        p_dir = Path(r"C:\Users\Test User\logs")
        self.assertEqual(_format_explorer_args(p_file, select_file=True), f'/select,"{os.path.normpath(str(p_file))}"')
        self.assertEqual(_format_explorer_args(p_dir, select_file=False), f'"{os.path.normpath(str(p_dir))}"')

        fake_desk = MagicMock()
        fake_desk.openUrl.return_value = True
        fake_user32 = MagicMock()
        fake_user32.MonitorFromPoint.return_value = 0
        fake_user32.GetMonitorInfoW.return_value = 0
        fake_user32.EnumWindows.return_value = 1
        fake_shell32 = MagicMock()
        fake_shell32.ShellExecuteW.return_value = 2  # <= 32 triggers QDesktopServices fallback
        fake_windll = SimpleNamespace(user32=fake_user32, shell32=fake_shell32)

        with (
            patch("ui.dialogs.QDesktopServices", fake_desk),
            patch("ctypes.windll", fake_windll, create=True),
        ):
            ok = open_in_explorer(p_file, select_file=True)

        self.assertTrue(ok)
        fake_desk.openUrl.assert_called_once_with(QUrl.fromLocalFile(str(p_file.parent)))

    def test_post_ui_background_tasks_wait_for_deferred_ui_and_run_once(self) -> None:
        from unittest.mock import MagicMock, patch
        import ui.main_window.window as mw_mod

        def _make_dummy_win():
            win = mw_mod.MainWindow.__new__(mw_mod.MainWindow)
            win._post_show_tasks_scheduled = False
            win._post_ui_bg_tasks_scheduled = False
            win._quit_in_progress = False
            win._lang_net_retry_timer = MagicMock()
            win._ollama_install_check_timer = MagicMock()
            win._deferred_tts_tabs = {1: (MagicMock(), "_build_tab")}
            win._deferred_pages = {1: (MagicMock(), "_build_page")}
            win._apply_window_capture_protection = MagicMock()
            win._apply_native_win_icon = MagicMock()
            win._connect_twitch_chat_bridge = MagicMock()
            win._start_socks5_probe = MagicMock()
            win._check_post_update_notice = MagicMock()
            win._auto_connect_silero_bot = MagicMock()
            win._auto_sync_all_online_providers = MagicMock()
            win._auto_sync_all_ai_providers = MagicMock()
            win._ensure_ollama_server = MagicMock()
            win._start_saved_local_llm_servers = MagicMock()
            win._auto_check_for_updates_on_startup = MagicMock()
            win._ensure_tts_tab_built = MagicMock(
                side_effect=lambda idx, sync_selectors=False: win._deferred_tts_tabs.pop(idx, None)
            )
            win._ensure_page_built = MagicMock(side_effect=lambda idx: win._deferred_pages.pop(idx, None))
            win._sync_tts_page_selectors = MagicMock()
            win._populate_api_add_combos = MagicMock()
            win._refresh_status_banners = MagicMock()

            bg_calls: list[str] = []
            orig_bg = mw_mod.MainWindow._schedule_post_ui_background_tasks

            def _tracked_bg():
                if not getattr(win, "_post_ui_bg_tasks_scheduled", False) and not getattr(win, "_quit_in_progress", False):
                    bg_calls.append("bg")
                orig_bg(win)

            win._schedule_post_ui_background_tasks = _tracked_bg
            win._step_deferred_ui_build = mw_mod.MainWindow._step_deferred_ui_build.__get__(win, mw_mod.MainWindow)
            win._ensure_all_deferred_ui_built = mw_mod.MainWindow._ensure_all_deferred_ui_built.__get__(win, mw_mod.MainWindow)
            win._schedule_post_show_tasks = mw_mod.MainWindow._schedule_post_show_tasks.__get__(win, mw_mod.MainWindow)
            return win, bg_calls, orig_bg

        # Case 1: Normal deferred UI completion triggers background tasks once; 2500ms fallback is a no-op
        win, bg_calls, orig_bg = _make_dummy_win()
        scheduled_timers: list[tuple[int, object]] = []

        def _capture_timer(ms: int, cb) -> None:
            scheduled_timers.append((ms, cb))

        with (
            patch.object(mw_mod.QApplication, "platformName", return_value="windows"),
            patch.object(mw_mod.QTimer, "singleShot", side_effect=_capture_timer),
            patch.object(mw_mod, "obs_server") as mock_obs,
            patch.object(mw_mod, "tts_manager"),
        ):
            win._schedule_post_show_tasks()
            # Background tasks must NOT run while deferred tabs/pages remain unbuilt
            self.assertEqual(bg_calls, [])
            mock_obs.start.assert_not_called()

            step_timers = [cb for ms, cb in scheduled_timers if ms == 25 and cb == win._step_deferred_ui_build]
            fallback_timers = [cb for ms, cb in scheduled_timers if ms == 2500 and cb == win._schedule_post_ui_background_tasks]
            self.assertEqual(len(step_timers), 1)
            self.assertEqual(len(fallback_timers), 1)

            # Step 1 builds deferred tab, still has deferred page -> still no bg tasks
            step_timers[0]()
            self.assertEqual(bg_calls, [])
            next_step = [cb for ms, cb in scheduled_timers if ms == 5 and cb == win._step_deferred_ui_build]
            self.assertEqual(len(next_step), 1)

            # Step 2 builds final deferred page -> now triggers background tasks once
            next_step[0]()
            self.assertEqual(bg_calls, ["bg"])
            self.assertEqual(win._ollama_install_check_timer.start.call_count, 1)

            # Firing 2500ms safety fallback afterwards or calling _ensure_all_deferred_ui_built is a no-op
            fallback_timers[0]()
            win._ensure_all_deferred_ui_built()
            orig_bg(win)
            self.assertEqual(bg_calls, ["bg"])
            self.assertEqual(win._ollama_install_check_timer.start.call_count, 1)

        # Case 2: If deferred UI build never finishes, the 2500ms safety fallback still starts background tasks once
        win2, bg_calls2, _ = _make_dummy_win()
        scheduled_timers2: list[tuple[int, object]] = []

        with (
            patch.object(mw_mod.QApplication, "platformName", return_value="windows"),
            patch.object(mw_mod.QTimer, "singleShot", side_effect=lambda ms, cb: scheduled_timers2.append((ms, cb))),
            patch.object(mw_mod, "obs_server"),
            patch.object(mw_mod, "tts_manager"),
        ):
            win2._schedule_post_show_tasks()
            fallback2 = [cb for ms, cb in scheduled_timers2 if ms == 2500 and cb == win2._schedule_post_ui_background_tasks]
            self.assertEqual(len(fallback2), 1)
            self.assertEqual(bg_calls2, [])

            fallback2[0]()
            self.assertEqual(bg_calls2, ["bg"])
            self.assertEqual(win2._ollama_install_check_timer.start.call_count, 1)


if __name__ == "__main__":
    unittest.main()
