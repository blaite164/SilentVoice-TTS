"""Unit and headless Qt tests for offline multilingual screen OCR."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.ocr_engine import (
    OcrEngine,
    OcrLineBox,
    _extract_yaml_character_dict,
    ctc_greedy_decode,
    is_ocr_installed,
    join_ocr_lines,
    qimage_to_bgr_array,
    repair_mixed_script_homoglyphs,
    sort_boxes_reading_order,
)


class OcrPureLogicTests(unittest.TestCase):
    def test_map_logical_rect_to_pixmap_across_scales_including_130_percent(self) -> None:
        from PySide6.QtCore import QRect, QSize
        from ui.ocr_overlay import map_logical_rect_to_pixmap

        # 100% scale: 1920x1080 logical -> 1920x1080 physical
        r100 = map_logical_rect_to_pixmap(QRect(100, 50, 200, 80), QSize(1920, 1080), QSize(1920, 1080))
        self.assertEqual(r100, QRect(100, 50, 200, 80))

        # 130% Windows scale (like 1475x829 logical -> 1920x1080 physical)
        r130 = map_logical_rect_to_pixmap(QRect(100, 100, 300, 100), QSize(1475, 829), QSize(1920, 1080))
        self.assertEqual(r130.x(), int(round(100 * 1920 / 1475)))
        self.assertEqual(r130.y(), int(round(100 * 1080 / 829)))
        self.assertEqual(r130.width(), int(round(400 * 1920 / 1475)) - r130.x())
        self.assertEqual(r130.height(), int(round(200 * 1080 / 829)) - r130.y())

        # Boundary clamping + reverse drag at 150%
        r150 = map_logical_rect_to_pixmap(QRect(1280, 720, -200, -100), QSize(1280, 720), QSize(1920, 1080))
        self.assertEqual(r150.right(), 1919)
        self.assertEqual(r150.bottom(), 1079)
        self.assertEqual(r150.width(), 300)
        self.assertEqual(r150.height(), 150)

    def test_repair_mixed_script_homoglyphs_preserves_multilingual_sentences(self) -> None:
        # Single stray Cyrillic 'е' inside Latin 'Steam' -> repaired
        self.assertEqual(repair_mixed_script_homoglyphs("Оновлення Stеam клієнта"), "Оновлення Steam клієнта")
        # Single stray Latin 'p'/'i' inside Cyrillic 'Пpивiт' -> repaired
        self.assertEqual(repair_mixed_script_homoglyphs("Пpивiт, це тест GPU!"), "Привіт, це тест GPU!")
        # Multiple Latin lookalikes outnumbered only by count, yet Cyrillic has unique letters (й/к/и) -> repaired
        self.assertEqual(repair_mixed_script_homoglyphs("Hacтpoйки GPU"), "Настройки GPU")
        # Pure mixed words in one sentence stay intact
        mixed = "Помилка ConnectionClosed (код 1006) у Windows 11"
        self.assertEqual(repair_mixed_script_homoglyphs(mixed), mixed)

    def test_sort_boxes_reading_order_and_join_lines(self) -> None:
        boxes = [
            OcrLineBox(x1=200, y1=10, x2=340, y2=34, text="world!", conf=0.95),
            OcrLineBox(x1=10, y1=50, x2=180, y2=74, text="Другий рядок", conf=0.94),
            OcrLineBox(x1=15, y1=12, x2=120, y2=35, text="Hello", conf=0.96),
        ]
        rows = sort_boxes_reading_order(boxes)
        self.assertEqual(len(rows), 2)
        self.assertEqual([b.text for b in rows[0]], ["Hello", "world!"])
        self.assertEqual([b.text for b in rows[1]], ["Другий рядок"])
        self.assertEqual(join_ocr_lines(boxes), "Hello world!\nДругий рядок")

    def test_ctc_greedy_decode_and_yaml_dict_parser(self) -> None:
        yml = (
            "PostProcess:\n"
            "  name: CTCLabelDecode\n"
            "  character_dict:\n"
            "  - 'a'\n"
            "  - ''''\n"
            "  - А\n"
            "NextSection:\n"
            "  key: 1\n"
        )
        chars = _extract_yaml_character_dict(yml)
        self.assertEqual(chars, ["a", "'", "А"])

        # Sequence: blank, 'a', 'a', blank, "'", space(class=4), 'А'
        # num_classes = 5 (0=blank, 1='a', 2="'", 3='А', 4=' ')
        logits = np.full((7, 5), -10.0, dtype=np.float32)
        seq = [0, 1, 1, 0, 2, 4, 3]
        for t, c in enumerate(seq):
            logits[t, c] = 8.0
        txt, conf = ctc_greedy_decode(logits, chars)
        self.assertEqual(txt, "a' А")
        self.assertGreater(conf, 0.99)

    def test_auto_mode_prefers_eslav_for_cyrillic_and_latin_for_diacritics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((140, 420, 3), dtype=np.uint8)
            boxes = [(10, 10, 260, 42), (10, 56, 260, 88)]

            def _make_spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            def fake_detailed(crops_in, pack: str):
                if pack == "eslav":
                    s0 = "Hacтpoйки Stеaт"
                    s1 = "Grusse aus Munchen"
                    return [
                        (s0, 0.93, _make_spans(s0), float(len(s0) * 2)),
                        (s1, 0.72, _make_spans(s1), float(len(s1) * 2)),
                    ]
                if pack == "latin":
                    if len(crops_in) == 1 and crops_in[0].shape[1] >= 240:
                        s1 = "Grüße aus München"
                        return [(s1, 0.95, _make_spans(s1), float(len(s1) * 2))]
                    return [("Steam", 0.99, _make_spans("Steam"), 10.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(out_text, "Настройки Steam\nGrüße aus München")

    def test_qimage_to_bgr_handles_odd_width_stride(self) -> None:
        from PySide6.QtGui import QColor, QImage

        img = QImage(33, 19, QImage.Format.Format_RGB32)
        img.fill(QColor(12, 34, 56))
        bgr = qimage_to_bgr_array(img)
        self.assertEqual(bgr.shape, (19, 33, 3))
        self.assertEqual(tuple(int(x) for x in bgr[0, 0]), (56, 34, 12))

    def test_is_ocr_installed_requires_both_base_and_cjk_packs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")
            self.assertFalse(is_ocr_installed(mdir))

            (mdir / "cjk_rec.onnx").write_bytes(b"stub")
            (mdir / "cjk_inference.yml").write_text("character_dict:\n  - a\n", encoding="utf-8")
            self.assertTrue(is_ocr_installed(mdir))

    def test_auto_mode_uses_cjk_only_when_needed_and_skips_it_for_clear_cyrillic_english(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in (
                "ppocrv5_mobile_det.onnx",
                "eslav_rec.onnx",
                "eslav_dict.txt",
                "latin_rec.onnx",
                "latin_dict.txt",
                "cjk_rec.onnx",
                "cjk_inference.yml",
            ):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((160, 420, 3), dtype=np.uint8)
            boxes = [(10, 10, 260, 44), (10, 60, 260, 94)]
            calls: list[str] = []

            def _spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            # Case 1: clear Ukrainian + English -> cjk is never invoked
            def fake_clear(crops_in, pack: str):
                calls.append(pack)
                s0 = "Привіт Steam"
                s1 = "Швидкий тест"
                if pack == "eslav":
                    return [
                        (s0, 0.96, _spans(s0), float(len(s0) * 2)),
                        (s1, 0.95, _spans(s1), float(len(s1) * 2)),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_clear),
            ):
                out_clear, _ms = eng.recognize_bgr(img)
            self.assertEqual(out_clear, "Привіт Steam\nШвидкий тест")
            self.assertNotIn("cjk", calls)

            # Case 2: low-confidence Japanese line triggers cjk automatically
            calls.clear()

            def fake_cjk(crops_in, pack: str):
                calls.append(pack)
                if pack == "eslav":
                    return [
                        ("Привіт", 0.96, _spans("Привіт"), 12.0),
                        ("??", 0.42, _spans("??"), 4.0),
                    ]
                if pack == "latin":
                    return [("?!", 0.40, _spans("?!"), 4.0)]
                if pack == "cjk":
                    return [("日本語テスト", 0.93, _spans("日本語テスト"), 12.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_cjk),
            ):
                out_jp, _ms = eng.recognize_bgr(img)
            self.assertEqual(out_jp, "Привіт\n日本語テスト")
            self.assertIn("cjk", calls)

            # Case 3: mixed CJK + English line where eslav drops CJK chars and only reads 'Hello' with high conf
            calls.clear()
            boxes_mix = [(10, 10, 260, 44)]

            def fake_cjk_mixed(crops_in, pack: str):
                calls.append(pack)
                if pack == "eslav":
                    shifted_spans = [(12 + i * 2, 12 + i * 2 + 2) for i in range(len("Hello"))]
                    return [("Hello", 0.99, shifted_spans, 22.0)]
                if pack == "latin":
                    return [("Hello", 0.99, [(12, 14)], 22.0)]
                if pack == "cjk":
                    return [("中文测试 Hello", 0.91, [(0, 2)], 22.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes_mix),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_cjk_mixed),
            ):
                out_zh_en, _ms = eng.recognize_bgr(img)
            self.assertEqual(out_zh_en, "中文测试 Hello")
            self.assertIn("cjk", calls)


class OcrUiAndHotkeyTests(unittest.TestCase):
    def test_keyboard_hook_parses_ocr_hotkey_and_enabled_flag(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.win_api import KeyboardHookManager

        _app = QApplication.instance() or QApplication([])
        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "ocr_enabled": True,
                "hotkey_ocr_screen": "Ctrl+Alt+O",
            }
        )
        self.assertTrue(mgr._ocr_enabled)
        self.assertIsNotNone(mgr._hk_ocr_screen)
        assert mgr._hk_ocr_screen is not None
        self.assertEqual(mgr._hk_ocr_screen.mods, frozenset({"ctrl", "alt"}))
        self.assertEqual(mgr._hk_ocr_screen.vk, ord("O"))

    def test_fallback_input_window_ocr_mode_copy_speak_theme_and_instant_hide(self) -> None:
        from PySide6.QtGui import QTextCursor
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.overlay_window import FallbackInputWindow

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            normal_win = FallbackInputWindow()
            ocr_win = FallbackInputWindow(ocr_mode=True)
            spoken: list[str] = []
            ocr_win.text_submitted.connect(spoken.append)

            try:
                self.assertIs(ocr_win.copy_btn.parent(), ocr_win.container)
                self.assertFalse(ocr_win.copy_btn.isWindow())
                self.assertFalse(ocr_win.isVisible())
                self.assertTrue(normal_win.copy_btn.isHidden())
                self.assertFalse(ocr_win.copy_btn.isHidden())

                ocr_win.set_ocr_result("Перший рядок\nSecond line", elapsed_ms=142)
                self.assertTrue(ocr_win.send_btn.isEnabled())
                self.assertTrue(ocr_win.copy_btn.isEnabled())

                # Clicking Speak without selection speaks full text and keeps window open/text intact
                ocr_win.send_btn.click()
                self.assertEqual(spoken, ["Перший рядок\nSecond line"])
                self.assertTrue(ocr_win.isVisible())
                self.assertEqual(ocr_win.input_edit.text(), "Перший рядок\nSecond line")

                # Selecting second line speaks & copies only the selection
                cur = ocr_win.input_edit.textCursor()
                cur.setPosition(13)
                cur.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
                ocr_win.input_edit.setTextCursor(cur)

                ocr_win.send_btn.click()
                ocr_win.copy_btn.click()
                self.assertEqual(spoken[-1], "Second line")
                self.assertEqual(QApplication.clipboard().text(), "Second line")

                # Overlay settings from "Текст на екрані" update OCR window theme
                config._data["overlay_bg_color"] = "#223344"
                config._data["overlay_font_size"] = 22
                config._data["overlay_elements_opacity"] = 80
                ocr_win.apply_theme_from_config()
                self.assertEqual(ocr_win._bg_paint_color.name().lower(), "#223344")
                self.assertIn("font-size: 22px;", ocr_win.input_edit.styleSheet())
                self.assertAlmostEqual(ocr_win.copy_btn.graphicsEffect().opacity(), 0.80, places=2)

                # Instant hide for re-capture drops opacity to 0 and hides immediately
                ocr_win.hide_instantly_for_capture()
                self.assertFalse(ocr_win.isVisible())
                self.assertEqual(ocr_win.windowOpacity(), 0.0)
            finally:
                normal_win.close()
                normal_win.deleteLater()
                ocr_win.close()
                ocr_win.deleteLater()
                QApplication.processEvents()
        finally:
            config._data = orig

    def test_input_window_default_size_and_ocr_smart_autosize_does_not_overwrite_config(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from core.config import DEFAULT_CONFIG, config
        from ui.overlay_window import FallbackInputWindow

        _app = QApplication.instance() or QApplication([])
        self.assertEqual(DEFAULT_CONFIG["overlay_input_width"], 560)
        self.assertEqual(DEFAULT_CONFIG["overlay_input_height"], 136)
        self.assertEqual(DEFAULT_CONFIG["ocr_window_width"], 0)
        self.assertEqual(DEFAULT_CONFIG["ocr_window_height"], 0)

        orig = dict(config._data)
        config._data["overlay_input_width"] = 560
        config._data["overlay_input_height"] = 136
        config._data["overlay_draggable"] = False
        config._data["overlay_screen_name"] = ""
        config._data["overlay_x_offset"] = 15
        config._data["overlay_y_offset"] = 85
        config._data["ocr_window_width"] = 0
        config._data["ocr_window_height"] = 0
        config._data["ocr_window_screen_name"] = ""
        config._data["ocr_window_x_offset"] = 0
        config._data["ocr_window_y_offset"] = 140
        config._data["overlay_font_size"] = 18
        try:
            with patch.object(config, "save", return_value=None):
                normal_win = FallbackInputWindow()
                ocr_win = FallbackInputWindow(ocr_mode=True)
                try:
                    self.assertEqual(normal_win.width(), 560)
                    self.assertEqual(normal_win.height(), 136)

                    # OCR window always has dragging enabled regardless of overlay_draggable
                    self.assertFalse(normal_win._is_draggable())
                    self.assertEqual(normal_win.top_lbl.cursor().shape(), Qt.CursorShape.ArrowCursor)
                    self.assertTrue(ocr_win._is_draggable())
                    self.assertEqual(ocr_win.top_lbl.cursor().shape(), Qt.CursorShape.SizeAllCursor)

                    ocr_win.open_for_ocr_loading()
                    self.assertLessEqual(ocr_win.width(), 420)
                    self.assertLessEqual(ocr_win.height(), 116)
                    self.assertEqual(config.get("overlay_input_width"), 560)
                    self.assertEqual(config.get("overlay_input_height"), 136)

                    ocr_win.set_ocr_result("Коротке слово")
                    short_w, short_h = ocr_win.width(), ocr_win.height()
                    self.assertGreaterEqual(short_w, 380)
                    self.assertLessEqual(short_w, 640)
                    self.assertGreaterEqual(short_h, 124)
                    self.assertLess(short_h, 200)

                    long_text = "\n".join(f"Рядок номер {i} із достатньо довгим фрагментом тексту." for i in range(1, 13))
                    ocr_win.set_ocr_result(long_text)
                    long_w, long_h = ocr_win.width(), ocr_win.height()
                    self.assertGreater(long_w, short_w)
                    self.assertGreater(long_h, short_h)
                    self.assertLessEqual(long_w, 640)
                    self.assertLessEqual(long_h, 400)

                    # Closing auto-sized OCR window without manual resize keeps ocr_window_width/height at 0
                    ocr_win.close_and_restore_focus()
                    self.assertEqual(config.get("ocr_window_width"), 0)
                    self.assertEqual(config.get("ocr_window_height"), 0)
                    self.assertEqual(config.get("overlay_input_width"), 560)
                    self.assertEqual(config.get("overlay_input_height"), 136)

                    # Dragging OCR window writes only ocr_window_* offsets and preserves overlay_* offsets
                    ocr_win.move(100, 120)
                    ocr_win._emit_position_from_current_pos()
                    self.assertEqual(config.get("overlay_x_offset"), 15)
                    self.assertEqual(config.get("overlay_y_offset"), 85)
                    self.assertNotEqual(config.get("ocr_window_x_offset"), 15)

                    # Manually resizing OCR window saves to ocr_window_width/height independently
                    ocr_win.resize(510, 230)
                    ocr_win._persist_window_size()
                    self.assertEqual(config.get("ocr_window_width"), 510)
                    self.assertEqual(config.get("ocr_window_height"), 230)
                    self.assertEqual(config.get("overlay_input_width"), 560)
                    self.assertEqual(config.get("overlay_input_height"), 136)

                    ocr_win.open_for_ocr_loading()
                    self.assertEqual((ocr_win.width(), ocr_win.height()), (510, 230))
                    ocr_win.set_ocr_result("Короткий текст")
                    self.assertEqual((ocr_win.width(), ocr_win.height()), (510, 230))
                finally:
                    normal_win.close()
                    normal_win.deleteLater()
                    ocr_win.close()
                    ocr_win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig

    def test_main_window_simplified_ocr_card_and_overlay_window_sync(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            with (
                patch.object(config, "save", return_value=None),
                patch("core.ocr_engine.is_ocr_installed", return_value=True),
                patch("ui.main_window.tts_manager.speak") as mock_speak,
            ):
                win = MainWindow()
                try:
                    self.assertFalse(hasattr(win, "ocr_lang_combo"))
                    self.assertFalse(hasattr(win, "ocr_auto_speak_chk"))
                    self.assertFalse(hasattr(win, "ocr_cjk_btn"))
                    self.assertFalse(win.ocr_capture_now_btn.isHidden())

                    win.ocr_enable_chk.setChecked(True)
                    self.assertTrue(config.get("ocr_enabled"))

                    req_id = win._ocr_request_seq
                    win._on_ocr_recognition_finished(req_id, "Текст із картинки and English", 115, "")
                    self.assertEqual(win.ocr_window.input_edit.text(), "Текст із картинки and English")
                    mock_speak.assert_not_called()

                    # Overlay theme preview syncs both fallback_window and ocr_window even in text_only style
                    config._data["overlay_bg_color"] = "#102030"
                    win._apply_overlay_preview("text_only")
                    self.assertEqual(win.ocr_window._bg_paint_color.name().lower(), "#102030")

                    # Moving OCR window does NOT affect overlay X/Y sliders or fallback_window position
                    prev_x_slider = win.ov_x_slider.value()
                    prev_y_slider = win.ov_y_slider.value()
                    prev_fb_pos = win.fallback_window.pos()
                    win.ocr_window.move(110, 130)
                    win.ocr_window._emit_position_from_current_pos()
                    self.assertEqual(win.ov_x_slider.value(), prev_x_slider)
                    self.assertEqual(win.ov_y_slider.value(), prev_y_slider)
                    self.assertEqual(win.fallback_window.pos(), prev_fb_pos)

                    # Submitting OCR window speaks via Selection Reader TTS
                    win.ocr_window.send_btn.click()
                    mock_speak.assert_called_once()
                    self.assertEqual(mock_speak.call_args.args[0], "Текст із картинки and English")
                    self.assertTrue(mock_speak.call_args.kwargs.get("is_selection_reader"))
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig

    def test_main_window_init_triggers_zero_stray_top_level_show_events(self) -> None:
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication, QWidget
        from core.config import config
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        stray_shows: list[tuple[str, str]] = []

        class _ShowTracer(QObject):
            def eventFilter(self, obj, ev) -> bool:
                if ev.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                    stray_shows.append((type(obj).__name__, str(obj.windowTitle() or "")))
                return False

        tracer = _ShowTracer()
        app.installEventFilter(tracer)
        try:
            config._data["overlay_style"] = "interactive_window"
            config._data["obs_live_typing_enabled"] = True
            config._data["ocr_enabled"] = True
            with patch.object(config, "save", return_value=None):
                win = MainWindow()
                try:
                    self.assertEqual(stray_shows, [])
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            app.removeEventFilter(tracer)
            config._data = orig


if __name__ == "__main__":
    unittest.main()
