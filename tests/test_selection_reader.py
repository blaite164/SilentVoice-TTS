"""Unit and headless Qt tests for selected text & clipboard reader."""

from __future__ import annotations

import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.selection_reader import (
    capture_selected_or_clipboard_text,
    clean_selection_text,
    is_foreground_terminal,
)


class CleanSelectionTextTests(unittest.TestCase):
    def test_strips_urls_and_normalizes_whitespace_and_control_chars(self) -> None:
        raw = "Check\u200b this   link:\x07 https://example.com/a?b=1 and www.test.org/page\nNext line"
        out = clean_selection_text(raw, strip_urls=True)
        self.assertEqual(out, "Check this link: and. Next line")

    def test_keeps_urls_when_strip_urls_disabled(self) -> None:
        raw = "Visit https://example.com/page please"
        out = clean_selection_text(raw, strip_urls=False)
        self.assertEqual(out, "Visit https://example.com/page please")

    def test_joins_multiline_paragraphs_with_natural_punctuation(self) -> None:
        raw = "Заголовок розділу\r\nПерше речення!\nДруге речення?\n  Третій рядок  "
        out = clean_selection_text(raw, strip_urls=True)
        self.assertEqual(out, "Заголовок розділу. Перше речення! Друге речення? Третій рядок")

    def test_smart_max_chars_truncation_and_unlimited_zero(self) -> None:
        raw = "Один два три чотири п'ять шість сім вісім дев'ять десять"
        self.assertEqual(clean_selection_text(raw, max_chars=0), raw)
        trunc = clean_selection_text(raw, max_chars=24)
        self.assertLessEqual(len(trunc), 24)
        self.assertEqual(trunc, "Один два три чотири")


class CaptureSelectionTests(unittest.TestCase):
    def test_uia_selection_skips_clipboard_snapshot_and_copy(self) -> None:
        with (
            patch("core.selection_reader.get_selected_text_uia", return_value="Selected via UIA"),
            patch("core.selection_reader.snapshot_clipboard") as snap_mock,
            patch("core.selection_reader._send_copy_shortcut") as copy_mock,
        ):
            text, source = capture_selected_or_clipboard_text(allow_clipboard_fallback=True)
        self.assertEqual((text, source), ("Selected via UIA", "selection"))
        snap_mock.assert_not_called()
        copy_mock.assert_not_called()

    def test_copy_fallback_restores_clipboard_when_sequence_changes(self) -> None:
        fake_user32 = SimpleNamespace(GetClipboardSequenceNumber=MagicMock(side_effect=[10, 11]))
        snap_data = [(13, b"o\x00l\x00d\x00\x00\x00")]
        with (
            patch("core.selection_reader.get_selected_text_uia", return_value=""),
            patch("core.selection_reader._ensure_win32_protos", return_value=True),
            patch("core.selection_reader._user32", fake_user32),
            patch("core.selection_reader.snapshot_clipboard", return_value=snap_data),
            patch("core.selection_reader.read_clipboard_text", side_effect=["previous clip", "fresh selection"]),
            patch("core.selection_reader.is_foreground_terminal", return_value=False),
            patch("core.selection_reader._send_copy_shortcut") as send_copy_mock,
            patch("core.selection_reader.restore_clipboard", return_value=True) as restore_mock,
        ):
            text, source = capture_selected_or_clipboard_text(allow_clipboard_fallback=True, wait_timeout_sec=0.1)
        self.assertEqual((text, source), ("fresh selection", "selection"))
        send_copy_mock.assert_called_once_with(use_ctrl_insert=False)
        restore_mock.assert_called_once_with(snap_data)

    def test_falls_back_to_clipboard_only_when_allowed(self) -> None:
        fake_user32 = SimpleNamespace(GetClipboardSequenceNumber=MagicMock(return_value=42))
        with (
            patch("core.selection_reader.get_selected_text_uia", return_value=""),
            patch("core.selection_reader._ensure_win32_protos", return_value=True),
            patch("core.selection_reader._user32", fake_user32),
            patch("core.selection_reader.snapshot_clipboard", return_value=[(13, b"x\x00\x00\x00")]),
            patch("core.selection_reader.read_clipboard_text", return_value="copied earlier"),
            patch("core.selection_reader.is_foreground_terminal", return_value=True),
            patch("core.selection_reader._send_copy_shortcut") as send_copy_mock,
            patch("core.selection_reader.restore_clipboard") as restore_mock,
            patch("core.selection_reader.time.sleep"),
        ):
            t1, s1 = capture_selected_or_clipboard_text(allow_clipboard_fallback=True, wait_timeout_sec=0.04)
            t2, s2 = capture_selected_or_clipboard_text(allow_clipboard_fallback=False, wait_timeout_sec=0.04)
        self.assertEqual((t1, s1), ("copied earlier", "clipboard"))
        self.assertEqual((t2, s2), ("", ""))
        self.assertEqual(send_copy_mock.call_count, 2)
        send_copy_mock.assert_called_with(use_ctrl_insert=True)
        restore_mock.assert_not_called()

    def test_terminal_exe_detection(self) -> None:
        for exe in ("windowsterminal.exe", "powershell.exe", "cmd.exe", "pwsh.exe"):
            self.assertTrue(is_foreground_terminal(exe))
        for exe in ("chrome.exe", "notepad.exe", "discord.exe"):
            self.assertFalse(is_foreground_terminal(exe))


class TTSManagerSelectionReaderTests(unittest.TestCase):
    def test_speak_selection_reader_preserves_last_spoken_and_prunes_cleanly(self) -> None:
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._queue = queue.Queue()
        mgr._last_spoken_text = "Original spoken phrase"
        mgr._last_spoken_audio_file = ""
        mgr._last_spoken_skip_spellcheck = False
        mgr._last_spoken_mirror_twitch = True
        mgr._current_is_viewer_chat = False
        mgr._current_is_selection_reader = False
        mgr._pause_selection_requested = False
        mgr.status_changed = MagicMock()
        mgr.history_updated = MagicMock()

        cfg_data = {
            "active_engine": "piper",
            "active_voice": "uk_voice",
            "app_language": "uk",
            "normalize_numbers_enabled": True,
            "split_sentences_enabled": True,
            "word_replacements_enabled": True,
            "word_replacements": [],
            "engine_dsp_settings": {},
            "online_items": [],
            "selection_reader_pause_on_own_speech": True,
            "quick_phrases": [{"title": "Hi", "text": "Selected text", "audio_file": "missing.wav"}],
        }
        with patch("core.tts_manager.config") as cfg_mock:
            cfg_mock.get.side_effect = lambda k, d=None: cfg_data.get(k, d)
            mgr.speak("Regular phrase", save_history=False)
            mgr.speak(
                "Selected text",
                save_history=False,
                skip_spellcheck=True,
                mirror_twitch=False,
                broadcast_obs=False,
                update_last_spoken=False,
                is_selection_reader=True,
            )
            mgr.speak("Chat message", save_history=False, is_viewer_chat=True)
            mgr.speak("Priority own phrase", save_history=False)

        self.assertEqual(mgr._last_spoken_text, "Priority own phrase")
        items = list(mgr._queue.queue)
        self.assertEqual(len(items), 4)
        # Own phrase jumps ahead of selection reader item
        self.assertEqual([q[0] for q in items], ["Regular phrase", "Priority own phrase", "Selected text", "Chat message"])
        sel_item = items[2]
        self.assertFalse(sel_item[0].startswith("__FILE__"))
        self.assertFalse(sel_item[3])  # mirror_twitch
        snap = sel_item[10]
        self.assertFalse(snap["broadcast_obs"])
        self.assertTrue(snap["is_selection_reader"])

        mgr._pause_selection_requested = True
        mgr.stop_selection_tts()
        self.assertFalse(mgr._pause_selection_requested)
        remaining = [q[0] for q in list(mgr._queue.queue)]
        self.assertEqual(remaining, ["Regular phrase", "Priority own phrase", "Chat message"])

    def test_worker_pauses_selection_on_own_speech_and_resumes_tail(self) -> None:
        import threading
        import time
        import numpy as np
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._queue = queue.Queue()
        mgr._running = True
        mgr._cancel_batch = False
        mgr._is_synthesizing = False
        mgr._current_is_viewer_chat = False
        mgr._current_is_selection_reader = False
        mgr._pause_selection_requested = False
        mgr._current_chat_user = ""
        mgr._current_chat_msg_id = ""
        mgr._last_spoken_text = ""
        mgr._last_spoken_audio_file = ""
        mgr._last_spoken_skip_spellcheck = False
        mgr._last_spoken_mirror_twitch = True
        mgr._last_corrected_pair = None
        mgr.status_changed = MagicMock()
        mgr.history_updated = MagicMock()
        mgr.speech_started = MagicMock()
        mgr.speech_finished = MagicMock()
        mgr.phrase_spoken = MagicMock()
        mgr.error_occurred = MagicMock()

        cfg_data = {
            "active_engine": "piper",
            "active_voice": "uk_voice",
            "app_language": "uk",
            "normalize_numbers_enabled": True,
            "split_sentences_enabled": True,
            "word_replacements_enabled": False,
            "word_replacements": [],
            "engine_dsp_settings": {},
            "online_items": [],
            "quick_phrases": [],
            "ai_spellcheck_enabled": False,
            "reaction_omnivoice_enabled": False,
            "selection_reader_pause_on_own_speech": True,
        }

        def fake_synth(chunk_text: str, *_a, **_kw):
            if "First" in chunk_text:
                return np.full(48000, 0.1, dtype=np.float32), 24000, "Piper"
            if "Second" in chunk_text:
                return np.full(48000, 0.2, dtype=np.float32), 24000, "Piper"
            return np.full(12000, 0.5, dtype=np.float32), 24000, "Piper"

        played_log: list[tuple[float, int]] = []
        interrupted = {"done": False}
        all_done = threading.Event()

        def fake_play(samples, sr, **_kw):
            tag = round(float(samples[0]), 2)
            played_log.append((tag, int(len(samples))))
            if tag == 0.1 and not interrupted["done"]:
                interrupted["done"] = True
                time.sleep(0.35)
                mgr.speak("Own interruption!", save_history=False)
            elif tag == 0.2:
                all_done.set()

        with (
            patch("core.tts_manager.config") as cfg_mock,
            patch.object(mgr, "_resolve_qwen3_stream_plan", return_value=None),
            patch.object(mgr, "_synthesize_with_fallback", side_effect=fake_synth),
            patch.object(mgr, "_play_with_synced_obs", side_effect=fake_play),
            patch("core.tts_manager.audio_router") as router_mock,
            patch("core.tts_manager.obs_server"),
        ):
            cfg_mock.get.side_effect = lambda k, d=None: cfg_data.get(k, d)
            cfg_mock.data = cfg_data
            router_mock.stop = MagicMock()

            worker = threading.Thread(target=mgr._worker_loop, daemon=True)
            worker.start()
            mgr.speak(
                "First sentence is definitely long enough here. Second sentence follows right after this.",
                save_history=False,
                skip_spellcheck=True,
                mirror_twitch=False,
                broadcast_obs=False,
                update_last_spoken=False,
                is_selection_reader=True,
            )
            self.assertTrue(all_done.wait(timeout=5.0))
            mgr._running = False
            mgr._queue.put(None)
            worker.join(timeout=2.0)

        # Sequence: First (full 48000 interrupted) -> Own (0.5, 12000) -> First tail (<48000) -> Second (0.2, 48000)
        self.assertEqual([tag for tag, _ in played_log], [0.1, 0.5, 0.1, 0.2])
        self.assertEqual(played_log[0][1], 48000)
        self.assertEqual(played_log[1][1], 12000)
        self.assertGreater(played_log[2][1], 0)
        self.assertLess(played_log[2][1], 48000)
        self.assertEqual(played_log[3][1], 48000)

    def test_stop_current_stops_active_playback_without_clearing_queue(self) -> None:
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._queue = queue.Queue()
        mgr._cancel_batch = False
        mgr._pause_selection_requested = True
        mgr.status_changed = MagicMock()

        mgr._queue.put(("queued_next",))
        mgr._queue.put(("queued_after",))

        with (
            patch.object(mgr, "_cancel_active_synthesis_backends") as cancel_mock,
            patch("core.tts_manager.audio_router") as router_mock,
            patch("core.tts_manager.obs_server") as obs_mock,
        ):
            router_mock.stop = MagicMock()
            obs_mock.broadcast_clear = MagicMock()
            mgr.stop_current()

        self.assertTrue(mgr._cancel_batch)
        self.assertFalse(mgr._pause_selection_requested)
        cancel_mock.assert_called_once()
        router_mock.stop.assert_called_once()
        obs_mock.broadcast_clear.assert_called_once()
        self.assertEqual([x[0] for x in list(mgr._queue.queue)], ["queued_next", "queued_after"])

    def test_stop_current_triple_tap_clears_entire_queue(self) -> None:
        from collections import deque
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._queue = queue.Queue()
        mgr._cancel_batch = False
        mgr._pause_selection_requested = False
        mgr._stop_tap_times = deque(maxlen=4)
        mgr.status_changed = MagicMock()

        with (
            patch.object(mgr, "_cancel_active_synthesis_backends"),
            patch("core.tts_manager.audio_router") as router_mock,
            patch("core.tts_manager.obs_server"),
            patch("core.tts_manager.time.monotonic") as mono_mock,
        ):
            router_mock.stop = MagicMock()

            # Slow taps (> 0.9 s apart) never clear the queue even on 3rd tap
            mgr._queue.put(("keep_a",))
            mgr._queue.put(("keep_b",))
            mono_mock.side_effect = [10.0, 11.2, 12.4]
            mgr.stop_current()
            mgr.stop_current()
            mgr.stop_current()
            self.assertEqual(mgr._queue.qsize(), 2)

            # 3 quick taps within 0.9 s -> 1st & 2nd keep queue, 3rd clears everything
            mono_mock.side_effect = [20.0, 20.2, 20.4]
            mgr.stop_current()
            self.assertEqual(mgr._queue.qsize(), 2)
            mgr.stop_current()
            self.assertEqual(mgr._queue.qsize(), 2)
            mgr.stop_current()
            self.assertEqual(mgr._queue.qsize(), 0)
            last_status = str(mgr.status_changed.emit.call_args[0][0])
            self.assertTrue("очищ" in last_status.lower() or "clear" in last_status.lower())

    def test_worker_skips_resume_audio_and_requeues_when_paused_before_playback(self) -> None:
        from collections import deque
        import numpy as np
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._queue = queue.Queue()
        mgr._running = True
        mgr._cancel_batch = False
        mgr._is_synthesizing = False
        mgr._current_is_viewer_chat = False
        mgr._current_is_selection_reader = False
        mgr._pause_selection_requested = False
        mgr._stop_tap_times = deque(maxlen=4)
        mgr._stop_tap_lock = threading.Lock()
        mgr._current_chat_user = ""
        mgr._current_chat_msg_id = ""
        mgr._last_spoken_text = ""
        mgr._last_spoken_audio_file = ""
        mgr._last_spoken_skip_spellcheck = False
        mgr._last_spoken_mirror_twitch = True
        mgr._last_corrected_pair = None
        mgr.status_changed = MagicMock()
        mgr.history_updated = MagicMock()
        mgr.speech_started = MagicMock()
        mgr.speech_finished = MagicMock()
        mgr.phrase_spoken = MagicMock()
        mgr.error_occurred = MagicMock()

        cfg_data = {
            "active_engine": "piper",
            "active_voice": "uk_voice",
            "app_language": "uk",
            "normalize_numbers_enabled": True,
            "split_sentences_enabled": True,
            "word_replacements_enabled": False,
            "word_replacements": [],
            "engine_dsp_settings": {},
            "online_items": [],
            "quick_phrases": [],
            "ai_spellcheck_enabled": False,
            "reaction_omnivoice_enabled": False,
            "selection_reader_pause_on_own_speech": True,
        }

        injected = {"done": False}
        played_tags: list[float] = []
        all_done = threading.Event()

        def fake_cfg_get(key, default=None):
            if key == "ai_spellcheck_enabled" and not injected["done"] and mgr._current_is_selection_reader:
                injected["done"] = True
                mgr.speak("Own interruption before resume!", save_history=False)
            return cfg_data.get(key, default)

        def fake_synth(chunk_text: str, *_a, **_kw):
            if "Own interruption" in chunk_text:
                return np.full(12000, 0.5, dtype=np.float32), 24000, "Piper"
            return np.full(12000, 0.2, dtype=np.float32), 24000, "Piper"

        def fake_play(samples, sr, **_kw):
            tag = round(float(samples[0]), 2)
            played_tags.append(tag)
            if tag == 0.2:
                all_done.set()

        resume_samples = np.full(12000, 0.3, dtype=np.float32)
        resume_snap = {
            "engine": "piper",
            "voice": "uk_voice",
            "app_language": "uk",
            "split_sentences_enabled": True,
            "normalize_numbers_enabled": True,
            "word_replacements_enabled": False,
            "word_replacements": [],
            "dsp": None,
            "online_item": None,
            "broadcast_obs": False,
            "is_selection_reader": True,
            "resume_audio": (resume_samples, 24000),
            "resume_chunks": ["Second remaining chunk here."],
        }
        resume_payload = (
            "Second remaining chunk here.",
            False,
            True,
            False,
            False,
            "",
            "",
            None,
            "",
            "",
            resume_snap,
        )

        with (
            patch("core.tts_manager.config") as cfg_mock,
            patch.object(mgr, "_resolve_qwen3_stream_plan", return_value=None),
            patch.object(mgr, "_synthesize_with_fallback", side_effect=fake_synth),
            patch.object(mgr, "_play_with_synced_obs", side_effect=fake_play),
            patch("core.tts_manager.audio_router") as router_mock,
            patch("core.tts_manager.obs_server"),
        ):
            cfg_mock.get.side_effect = fake_cfg_get
            cfg_mock.data = cfg_data
            router_mock.stop = MagicMock()

            worker = threading.Thread(target=mgr._worker_loop, daemon=True)
            worker.start()
            mgr._queue.put(resume_payload)
            self.assertTrue(all_done.wait(timeout=5.0))
            mgr._running = False
            mgr._queue.put(None)
            worker.join(timeout=2.0)

        self.assertEqual(played_tags, [0.5, 0.3, 0.2])


class KeyboardHookSelectionReaderTests(unittest.TestCase):
    def test_update_from_config_parses_read_selection_hotkey(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.win_api import KeyboardHookManager

        _app = QApplication.instance() or QApplication([])
        mgr = KeyboardHookManager()
        with patch.object(mgr, "_sync_game_guard"):
            mgr.update_from_config({
                "selection_reader_enabled": True,
                "hotkey_read_selection": "Ctrl+Alt+R",
            })
        self.assertTrue(mgr._selection_reader_enabled)
        self.assertIsNotNone(mgr._hk_read_selection)
        assert mgr._hk_read_selection is not None
        self.assertEqual(mgr._hk_read_selection.mods, frozenset({"ctrl", "alt"}))
        self.assertEqual(mgr._hk_read_selection.vk, ord("R"))


class SelectionReaderUITests(unittest.TestCase):
    def test_scrollable_tab_widget_styles_scroll_buttons(self) -> None:
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.main_window import MAIN_STYLESHEET, ScrollableTabWidget

        _app = QApplication.instance() or QApplication([])
        tw = ScrollableTabWidget()
        tw.setStyleSheet(MAIN_STYLESHEET)
        pages = [QWidget() for _ in range(6)]
        for i, pg in enumerate(pages):
            tw.addTab(pg, f"Long Tab Title {i}")
        tw.resize(360, 200)
        tw.show()
        _app.processEvents()

        # Verify active tab (#635BFF) and inactive tab (#2A3045) actually render styled backgrounds
        img = tw.grab().toImage()
        btn0 = tw._tab_buttons[0]
        btn1 = tw._tab_buttons[1]
        p0 = btn0.mapTo(tw, QPoint(4, 4))
        p1 = btn1.mapTo(tw, QPoint(4, 4))
        c0 = img.pixelColor(p0)
        c1 = img.pixelColor(p1)
        self.assertEqual((c0.red(), c0.green(), c0.blue()), (0x63, 0x5B, 0xFF))
        self.assertEqual((c1.red(), c1.green(), c1.blue()), (0x2A, 0x30, 0x45))

        # At the start: left arrow is hidden, right arrow is visible strictly outside tab strip
        self.assertTrue(tw._scroll_left_btn.isHidden())
        self.assertFalse(tw._scroll_right_btn.isHidden())
        self.assertGreaterEqual(tw._scroll_right_btn.x(), tw._tab_scroll.geometry().right())

        # Clicking right shows left arrow strictly on the left without overlapping tabs
        tw._scroll_right_btn.click()
        _app.processEvents()
        self.assertFalse(tw._scroll_left_btn.isHidden())
        self.assertLessEqual(tw._scroll_left_btn.geometry().right(), tw._tab_scroll.x())

        # Clicking right until the end hides right arrow while keeping left arrow visible
        for _ in range(10):
            if tw._scroll_right_btn.isHidden():
                break
            tw._scroll_right_btn.click()
            _app.processEvents()
        self.assertTrue(tw._scroll_right_btn.isHidden())
        self.assertFalse(tw._scroll_left_btn.isHidden())

        # Switching tabs & painting works cleanly
        tw.setCurrentWidget(pages[3])
        self.assertEqual(tw.currentIndex(), 3)
        pix = tw.grab()
        self.assertFalse(pix.isNull())

        # Wide window fits all tabs -> both arrows hidden
        tw.resize(1600, 200)
        _app.processEvents()
        self.assertTrue(tw._scroll_left_btn.isHidden())
        self.assertTrue(tw._scroll_right_btn.isHidden())

        # Tight exact-fit boundary: content fits by just 4px (smaller than 1 arrow button)
        # Even after being scrolled while narrow, resizing to content_w + 4 must hide BOTH arrows.
        tw.resize(360, 200)
        _app.processEvents()
        tw._scroll_right_btn.click()
        _app.processEvents()
        content_w = tw._tabs_total_width()
        tw.resize(content_w + 4, 200)
        _app.processEvents()
        self.assertTrue(tw._scroll_left_btn.isHidden())
        self.assertTrue(tw._scroll_right_btn.isHidden())
        self.assertEqual(tw._tab_scroll.horizontalScrollBar().value(), 0)

        # Genuine tiny overflow (content_w - 8): right arrow actually scrolls instead of just vanishing
        tw.resize(content_w - 8, 200)
        _app.processEvents()
        self.assertTrue(tw._scroll_left_btn.isHidden())
        self.assertFalse(tw._scroll_right_btn.isHidden())
        tw._scroll_right_btn.click()
        _app.processEvents()
        self.assertGreater(tw._tab_scroll.horizontalScrollBar().value(), 0)
        self.assertTrue(tw._scroll_right_btn.isHidden())
        self.assertFalse(tw._scroll_left_btn.isHidden())
        tw._scroll_left_btn.click()
        _app.processEvents()
        self.assertEqual(tw._tab_scroll.horizontalScrollBar().value(), 0)
        self.assertTrue(tw._scroll_left_btn.isHidden())
        self.assertFalse(tw._scroll_right_btn.isHidden())

    def test_selection_reader_tab_builds_and_updates_config(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        win._selection_hotkey_widgets = []

        state = {
            "selection_reader_enabled": False,
            "hotkey_read_selection": "Ctrl+Shift+X",
            "selection_reader_clipboard_fallback": True,
            "selection_reader_pause_on_own_speech": True,
            "selection_reader_tts_engine": "",
            "selection_reader_tts_voice": "",
            "selection_reader_strip_urls": True,
            "active_engine": "piper",
            "active_voice": "uk_1",
            "hotkey_stop_tts": "Ctrl+Shift+S",
        }
        fake_engines = [
            {"id": "edge", "title": "Edge TTS", "voices": [{"id": "e1", "name": "Polina", "gender": "female"}]},
            {"id": "piper", "title": "Piper", "voices": [{"id": "uk_1", "name": "Dmytro", "gender": "male"}]},
        ]
        win.keyboard_hook = SimpleNamespace(update_from_config=MagicMock())

        with (
            patch("ui.main_window.config") as cfg_mock,
            patch("ui.main_window.tts_manager") as tm_mock,
        ):
            cfg_mock.get.side_effect = lambda k, d=None: state.get(k, d)
            cfg_mock.update.side_effect = lambda upd: state.update(upd)
            cfg_mock.data = state
            tm_mock.get_available_active_engines.return_value = fake_engines
            tm_mock.get_voices_for_engine.side_effect = lambda eng_id, **_kw: next(
                (e["voices"] for e in fake_engines if e["id"] == eng_id), []
            )

            page = win._build_tts_tab_selection_reader()
            self.assertIsNotNone(page)
            # Removed bloated widgets must not exist
            for removed_attr in (
                "selection_reader_speed_slider",
                "selection_reader_vol_slider",
                "selection_reader_max_chars_spin",
                "selection_reader_save_hist_chk",
                "selection_reader_interrupt_chk",
            ):
                self.assertFalse(hasattr(win, removed_attr))

            # Pre-populated directly with active engine/voice (no "Same as active" dummy entry)
            self.assertEqual(win.selection_reader_engine_combo.itemData(0), "edge")
            self.assertEqual(win.selection_reader_engine_combo.itemData(1), "piper")
            self.assertEqual(win.selection_reader_engine_combo.currentData(), "piper")
            self.assertEqual(win.selection_reader_voice_combo.currentData(), "uk_1")
            self.assertFalse(win.selection_reader_voice_combo.isHidden())

            win.selection_reader_enable_chk.setChecked(True)
            win.selection_reader_pause_on_own_chk.setChecked(False)
            win.selection_reader_strip_urls_chk.setChecked(False)

            self.assertTrue(state["selection_reader_enabled"])
            self.assertFalse(state["selection_reader_pause_on_own_speech"])
            self.assertFalse(state["selection_reader_strip_urls"])

            win.selection_reader_engine_combo.setCurrentIndex(0)
            self.assertEqual(state["selection_reader_tts_engine"], "edge")
            self.assertEqual(state["selection_reader_tts_voice"], "e1")

            win._append_selection_reader_feed("selection", "Привіт, світе!")
            self.assertEqual(win.selection_reader_feed.count(), 1)
            win.selection_reader_feed.clear()
            self.assertEqual(win.selection_reader_feed.count(), 0)

    def test_scrollable_tab_widget_drag_pan_and_normal_click(self) -> None:
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.main_window import MAIN_STYLESHEET, ScrollableTabWidget

        _app = QApplication.instance() or QApplication([])
        tw = ScrollableTabWidget()
        tw.setStyleSheet(MAIN_STYLESHEET)
        for i in range(6):
            tw.addTab(QWidget(), f"Long Tab Title {i}")
        tw.resize(360, 200)
        tw.show()
        _app.processEvents()

        btn1 = tw._tab_buttons[1]
        self.assertEqual(tw.currentIndex(), 0)
        self.assertEqual(tw._tab_scroll.horizontalScrollBar().value(), 0)

        # Dragging >= 6 px pans tabs and suppresses tab switch on release
        p_local = QPointF(15.0, 15.0)
        p_global_start = QPointF(btn1.mapToGlobal(p_local.toPoint()))
        p_global_drag = QPointF(p_global_start.x() - 120.0, p_global_start.y())

        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                p_local,
                p_global_start,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(p_local.x() - 120.0, p_local.y()),
                p_global_drag,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(p_local.x() - 120.0, p_local.y()),
                p_global_drag,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        _app.processEvents()

        self.assertGreater(tw._tab_scroll.horizontalScrollBar().value(), 80)
        self.assertFalse(tw._scroll_left_btn.isHidden())
        self.assertEqual(tw.currentIndex(), 0)

        # Normal click without drag (< 6 px) still switches tabs
        p_global_click = QPointF(btn1.mapToGlobal(p_local.toPoint()))
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                p_local,
                p_global_click,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                p_local,
                p_global_click,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        _app.processEvents()
        self.assertEqual(tw.currentIndex(), 1)

    def test_scrollable_tab_widget_resets_cursor_when_drag_aborted(self) -> None:
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.main_window import MAIN_STYLESHEET, ScrollableTabWidget

        _app = QApplication.instance() or QApplication([])
        tw = ScrollableTabWidget()
        tw.setStyleSheet(MAIN_STYLESHEET)
        for i in range(6):
            tw.addTab(QWidget(), f"Long Tab Title {i}")
        tw.resize(360, 200)
        tw.show()
        _app.processEvents()

        btn1 = tw._tab_buttons[1]
        p_local = QPointF(15.0, 15.0)
        p_global_start = QPointF(btn1.mapToGlobal(p_local.toPoint()))
        p_global_drag = QPointF(p_global_start.x() - 40.0, p_global_start.y())

        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                p_local,
                p_global_start,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(p_local.x() - 40.0, p_local.y()),
                p_global_drag,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        self.assertTrue(tw._drag_active)
        self.assertEqual(btn1.cursor().shape(), Qt.CursorShape.ClosedHandCursor)

        # MouseMove without LeftButton held (e.g., released outside window) must reset cursor & state
        QApplication.sendEvent(
            btn1,
            QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(p_local.x() - 45.0, p_local.y()),
                QPointF(p_global_start.x() - 45.0, p_global_start.y()),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        _app.processEvents()
        self.assertFalse(tw._drag_armed)
        self.assertFalse(tw._drag_active)
        self.assertEqual(btn1.cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_smart_warmup_includes_selection_reader_and_ocr_model(self) -> None:
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        cfg_data = {
            "active_engine": "piper",
            "active_voice": "piper_uk_lada",
            "fallback_engine": "",
            "fallback_voice": "",
            "twitch_read_viewers": False,
            "selection_reader_enabled": False,
            "ocr_enabled": True,
            "selection_reader_tts_engine": "silero",
            "selection_reader_tts_voice": "silero_ru_kseniya",
        }

        def _fake_resolve(eng: str, voice: str):
            return (eng, voice or "v", f"{eng}:{voice}") if eng else None

        def _fake_online_resolve(eng: str, voice: str):
            return (eng, voice or "v", "edge") if eng.startswith("online:") else None

        with (
            patch("core.tts_manager.config.get", side_effect=lambda k, d=None: cfg_data.get(k, d)),
            patch("core.ocr_engine.is_ocr_installed", return_value=True),
            patch.object(mgr, "_resolve_local_target_for", side_effect=_fake_resolve),
            patch.object(mgr, "_resolve_online_target_for", side_effect=_fake_online_resolve),
        ):
            local_tgts = mgr._resolve_local_warmup_targets()
            self.assertEqual(
                local_tgts,
                [
                    ("piper", "piper_uk_lada", "piper:piper_uk_lada", "primary"),
                    ("silero", "silero_ru_kseniya", "silero:silero_ru_kseniya", "selection_reader"),
                ],
            )

            # Перевіряємо також варіант, коли читання використовує окремий онлайн-рушій, відмінний від основного й запасного
            cfg_data["selection_reader_enabled"] = True
            cfg_data["ocr_enabled"] = False
            cfg_data["selection_reader_tts_engine"] = "online:edge"
            cfg_data["selection_reader_tts_voice"] = "ru-RU-SvetlanaNeural"
            online_tgts = mgr._resolve_online_warmup_targets()
            self.assertEqual(
                online_tgts,
                [("online:edge", "ru-RU-SvetlanaNeural", "edge", "selection_reader")],
            )


if __name__ == "__main__":
    unittest.main()
