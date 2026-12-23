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
    _OCR_FILE_SHA256,
    _align_refined_latin_replacement,
    _download_ocr_file_direct,
    _extract_refined_latin_word,
    _extract_refined_path_token,
    _extract_yaml_character_dict,
    _find_merged_paren_replacements,
    _find_zero_to_o_replacements,
    _is_paren_glyph_mask,
    _load_dict_chars,
    _min_area_rect_from_mask,
    _warp_quad_bgr,
    compute_file_sha256,
    ctc_greedy_decode,
    install_ocr_models,
    is_ocr_extra_installed,
    is_ocr_installed,
    is_ocr_pack_installed,
    is_predominantly_latin_with_stray_cyrillic,
    join_ocr_lines,
    normalize_ellipsis_artifacts,
    qimage_to_bgr_array,
    repair_mixed_script_homoglyphs,
    repair_standalone_cyrillic_connectors,
    reverse_visual_rtl_to_logical,
    sort_boxes_reading_order,
    verify_ocr_file_sha256,
    verify_ocr_models_integrity,
    _DetectedBox,
    _LATIN_CHAR_RE,
    _LATIN_DIACRITIC_RE,
    _find_cyrillic_i_replacements,
    _find_hotkey_case_replacements,
    _is_repeating_geometric_noise,
    _is_visual_row_icon,
    _looks_like_latinized_cyrillic,
    _try_clean_enclosing_frame,
    _try_unwarp_arc_crop,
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

    def test_refine_mixed_latin_words_does_not_duplicate_adjacent_parens_and_preserves_real_double_parens(self) -> None:
        self.assertEqual(_extract_refined_latin_word("(http", "httр"), "http")
        self.assertEqual(_extract_refined_latin_word("((Steam))", "Stеaт"), "Steam")
        self.assertEqual(_extract_refined_latin_word("а (Steam)", "Stеaт"), "Steam")
        self.assertEqual(_extract_refined_latin_word("«Server»:", "Sеrvег"), "Server")

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((140, 620, 3), dtype=np.uint8)
            boxes = [(10, 10, 560, 42), (10, 56, 560, 88)]

            def _make_spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            latin_calls = 0

            def fake_detailed(crops_in, pack: str):
                nonlocal latin_calls
                if pack == "eslav":
                    s0 = "Видаляти посилання (httр / www) перед озвученням"
                    s1 = "Помилка (Stеaт) і ((Sеrvег))"
                    return [
                        (s0, 0.98, _make_spans(s0), float(len(s0) * 2)),
                        (s1, 0.96, _make_spans(s1), float(len(s1) * 2)),
                    ]
                if pack == "latin":
                    latin_calls += 1
                    # Імітуємо, що latin захопила сусідні дужки через pad_px
                    return [
                        ("(Steam", 0.99, _make_spans("(Steam"), 12.0),
                        ("((Server))", 0.99, _make_spans("((Server))"), 20.0),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(latin_calls, 1)
            self.assertEqual(
                out_text,
                "Видаляти посилання (http / www) перед озвученням\nПомилка (Steam) і ((Server))",
            )

    def test_find_merged_paren_replacements_restores_real_double_parens_and_ignores_single(self) -> None:
        # Допоміжна функція малювання реалістичної кривої '(' або ')' на темному фоні
        def _draw_paren(buf: np.ndarray, x_left: int, y0: int, y1: int, kind: str) -> None:
            h = y1 - y0
            for dy in range(h):
                t = (dy / max(1, h - 1)) * 2.0 - 1.0  # -1..+1
                curve = int(round(4.0 * (t * t)))
                dx = curve if kind == "(" else (4 - curve)
                for thick in (0, 1):
                    px = x_left + dx + thick
                    if 0 <= px < buf.shape[1]:
                        buf[y0 + dy, px, :] = 240

        # 1) Дві реальні дужки '((' + літера 'h' з правого боку, яку CTC злив в одну '(' (span len=4)
        crop2 = np.full((34, 90, 3), 24, dtype=np.uint8)
        _draw_paren(crop2, 10, 4, 30, "(")
        _draw_paren(crop2, 19, 4, 30, "(")
        crop2[4:30, 31:34, :] = 240  # вертикальна ніжка 'h' праворуч
        crop2[13:30, 34:41, :] = 240  # права частина 'h'
        # txt="(h", де '(' отримала широкий span (3, 7), а 'h' — (8, 12) у 30-кроковій шкалі (3 px/крок)
        reps2 = _find_merged_paren_replacements(crop2, "(h", [(3, 7), (10, 14)], 30.0)
        self.assertEqual(reps2, [(0, 1, "((")])

        # 2) Одинарна дужка '(' перед вертикальною ніжкою 'h' — навіть при span=3 не подвоюється
        crop1 = np.full((34, 90, 3), 24, dtype=np.uint8)
        _draw_paren(crop1, 10, 4, 30, "(")
        crop1[4:30, 22:25, :] = 240
        crop1[13:30, 25:32, :] = 240
        reps1 = _find_merged_paren_replacements(crop1, "(h", [(3, 6), (7, 11)], 30.0)
        self.assertEqual(reps1, [])

        # 3) Перевірка геометрії дуги _is_paren_glyph_mask для '(', ')' і прямої палички
        mask_l = crop2[4:30, 10:16, 0] > 100
        self.assertTrue(_is_paren_glyph_mask(mask_l, "("))
        self.assertFalse(_is_paren_glyph_mask(mask_l, ")"))
        straight_bar = np.ones((24, 5), dtype=bool)
        self.assertFalse(_is_paren_glyph_mask(straight_bar, "("))
        self.assertFalse(_is_paren_glyph_mask(straight_bar, ")"))

    def test_find_zero_to_o_replacements_distinguishes_circular_o_from_narrow_and_slashed_zero(self) -> None:
        def _draw_ring(w: int, h: int, *, slashed: bool = False) -> np.ndarray:
            buf = np.full((34, 160, 3), 24, dtype=np.uint8)
            x0, y0 = 110, 5
            yc, xc = y0 + (h - 1) / 2.0, x0 + (w - 1) / 2.0
            rx, ry = w / 2.0, h / 2.0
            for y in range(y0, y0 + h):
                for x in range(x0, x0 + w):
                    d = ((x - xc) / rx) ** 2 + ((y - yc) / ry) ** 2
                    if 0.30 <= d <= 1.05:
                        buf[y, x, :] = 240
            if slashed:
                cy = y0 + h // 2
                cx = x0 + w // 2
                buf[cy - 2 : cy + 3, cx - 2 : cx + 3, :] = 240
            return buf

        def _make_spans(s: str):
            return [(i * 3, i * 3 + 2) for i in range(len(s))]

        # 1) Кругле кільце 24x24 на позиції '0' у "Ctrl+Shift+0" -> відновлюється в латинську 'O'
        txt_hk = "Ctrl+Shift+0"
        spans_hk = [(i * 3, i * 3 + 2) for i in range(len(txt_hk))]
        # Останній символ '0' біля x=122..145 при ширині 160 і seq_len=40 (4 px/крок -> ts=30, te=34, cx=128)
        spans_hk[-1] = (29, 32)
        crop_o = _draw_ring(24, 24)
        self.assertEqual(_find_zero_to_o_replacements(crop_o, txt_hk, spans_hk, 40.0), [(11, 12, "O")])

        # 2) Вузький овал 15x24 -> лишається нулем '0'
        crop_narrow0 = _draw_ring(15, 24)
        self.assertEqual(_find_zero_to_o_replacements(crop_narrow0, txt_hk, spans_hk, 40.0), [])

        # 3) Перекреслений / крапковий нуль 20x22 із заповненим центром -> лишається '0'
        crop_slash0 = _draw_ring(20, 22, slashed=True)
        self.assertEqual(_find_zero_to_o_replacements(crop_slash0, txt_hk, spans_hk, 40.0), [])

        # 4) Навіть кругле кільце у числовому контексті не перетворюється на 'O'
        for num_txt, ts_idx in (("v1.0", 3), ("100%", 2), ("x = 0", 4)):
            sp = _make_spans(num_txt)
            sp[ts_idx] = (29, 32)
            self.assertEqual(_find_zero_to_o_replacements(crop_o, num_txt, sp, 40.0), [])

    def test_ocr_sha256_verification_and_download_rejection(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            sample_bytes = b"valid-onnx-payload"
            good_sha = hashlib.sha256(sample_bytes).hexdigest()

            target = mdir / "sample.onnx"
            target.write_bytes(sample_bytes)
            self.assertEqual(compute_file_sha256(target), good_sha)
            self.assertTrue(verify_ocr_file_sha256(target, good_sha))
            self.assertFalse(verify_ocr_file_sha256(target, "0" * 64))
            self.assertFalse(verify_ocr_file_sha256(mdir / "missing.onnx", good_sha))

            ok_all, bad = verify_ocr_models_integrity(mdir)
            self.assertFalse(ok_all)
            self.assertEqual(len(bad), len(_OCR_FILE_SHA256))

            class _FakeResp:
                def __init__(self, payload: bytes) -> None:
                    self._payload = payload
                    self.status_code = 200
                    self.headers = {"Content-Length": str(len(payload))}

                def iter_content(self, chunk_size: int = 65536):
                    _ = chunk_size
                    yield self._payload

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            # 1) Direct download rejects HTML error / mismatched SHA-256 and cleans .part
            bad_dest = mdir / "bad.onnx"
            with (
                patch("core.tts_manager.get_active_api_proxies", return_value=None),
                patch("core.ocr_engine.time.sleep"),
                patch("requests.get", return_value=_FakeResp(b"<html>error</html>")),
            ):
                ok_dl = _download_ocr_file_direct(
                    "https://huggingface.co/test/model.onnx",
                    bad_dest,
                    100,
                    0,
                    50,
                    "Test",
                    expected_sha256=good_sha,
                )
            self.assertFalse(ok_dl)
            self.assertFalse(bad_dest.exists())
            self.assertFalse((mdir / "bad.onnx.part").exists())

            # 2) Direct download accepts matching SHA-256
            good_dest = mdir / "good.onnx"
            with (
                patch("core.tts_manager.get_active_api_proxies", return_value=None),
                patch("requests.get", return_value=_FakeResp(sample_bytes)),
            ):
                ok_good = _download_ocr_file_direct(
                    "https://example.com/model.onnx",
                    good_dest,
                    len(sample_bytes),
                    0,
                    50,
                    "Test",
                    expected_sha256=good_sha,
                )
            self.assertTrue(ok_good)
            self.assertTrue(good_dest.is_file())
            self.assertEqual(good_dest.read_bytes(), sample_bytes)

            # 3) install_ocr_models deletes mismatched fallback download and raises
            inst_dir = mdir / "install_test"

            def _fake_fallback_dl(*, dest: Path, **_kw):
                dest.write_bytes(b"corrupted-fallback-bytes")

            with (
                patch("core.ocr_engine._download_ocr_file_direct", return_value=False),
                patch("core.tts_manager.tts_manager._download_url_with_progress", side_effect=_fake_fallback_dl),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    install_ocr_models(pack="base", models_dir=inst_dir)
            self.assertIn("checksum mismatch", str(ctx.exception))
            self.assertFalse((inst_dir / "ppocrv5_mobile_det.onnx").exists())

    def test_min_area_rect_and_qtransform_warp_deskews_tilted_and_vertical_regions(self) -> None:
        from PySide6.QtWidgets import QApplication

        _app = QApplication.instance() or QApplication([])

        # 1) Нахилена маска під кутом ~ -15°
        mask_tilt = np.zeros((100, 220), dtype=bool)
        for t in range(-75, 76):
            cx = int(round(110 + t * np.cos(np.radians(-15.0))))
            cy = int(round(50 + t * np.sin(np.radians(-15.0))))
            mask_tilt[max(0, cy - 6) : min(100, cy + 7), max(0, cx - 1) : min(220, cx + 2)] = True
        rect_t = _min_area_rect_from_mask(mask_tilt, 0, 0, 1.0, 1.0)
        self.assertIsNotNone(rect_t)
        assert rect_t is not None
        u, v, u_min, u_max, v_min, v_max, ang = rect_t
        self.assertAlmostEqual(ang, -15.0, delta=3.0)
        self.assertGreater(u_max - u_min, 120.0)
        self.assertLess(v_max - v_min, 24.0)

        # Вирівнюємо нахилену смугу кольору RGB=(20, 40, 220) -> BGR=(220, 40, 20) на світлому фоні (245, 245, 245)
        canvas = np.full((100, 220, 3), 245, dtype=np.uint8)
        canvas[mask_tilt] = np.array([220, 40, 20], dtype=np.uint8)
        pad_v = 8.0
        pad_u = 8.0
        corners = np.array(
            [
                (u_min - pad_u) * u + (v_min - pad_v) * v,
                (u_max + pad_u) * u + (v_min - pad_v) * v,
                (u_max + pad_u) * u + (v_max + pad_v) * v,
                (u_min - pad_u) * u + (v_max + pad_v) * v,
            ],
            dtype=np.float64,
        )
        dst_w = int(round((u_max - u_min) + 2 * pad_u))
        dst_h = int(round((v_max - v_min) + 2 * pad_v))
        warped = _warp_quad_bgr(canvas, corners, dst_w, dst_h, bg_bgr=(245, 245, 245))
        self.assertEqual(warped.shape, (dst_h, dst_w, 3))
        # По центру висоти вирівняного кропу смуга тепер горизонтальна: крайні верх/низ світлі, центр зафарбований
        self.assertGreater(float(warped[0, :, 2].mean()), 230.0)
        self.assertLess(float(warped[dst_h // 2, dst_w // 4 : (3 * dst_w) // 4, 2].mean()), 50.0)

        # 2) Вертикальна маска (~90°)
        mask_vert = np.zeros((160, 60), dtype=bool)
        mask_vert[15:145, 24:36] = True
        rect_v = _min_area_rect_from_mask(mask_vert, 0, 0, 1.0, 1.0)
        self.assertIsNotNone(rect_v)
        assert rect_v is not None
        self.assertAlmostEqual(abs(rect_v[6]), 90.0, delta=2.0)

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

    def test_repair_mixed_script_homoglyphs_fixes_alnum_tokens_without_touching_pure_scripts(self) -> None:
        # Кирилична 'с' всередині hex-хешу замінюється на латинську 'c'
        self.assertEqual(repair_mixed_script_homoglyphs("закомічено af617с7"), "закомічено af617c7")
        # Чисті кириличні або латинські слова з цифрами не змінюються
        for untouched in ("500грн", "225-річчю", "1080p", "Windows 11"):
            self.assertEqual(repair_mixed_script_homoglyphs(untouched), untouched)

    def test_glued_cyrillic_affixes_and_path_refinement_in_mixed_lines(self) -> None:
        self.assertEqual(_align_refined_latin_replacement("вmаіn", "main"), "в main")
        self.assertEqual(_align_refined_latin_replacement("наоrigin", "origin"), "на origin")
        self.assertEqual(_align_refined_latin_replacement("mainта", "main"), "main та")
        self.assertEqual(_align_refined_latin_replacement("Stеaт", "Steam"), "Steam")
        self.assertEqual(_extract_refined_path_token("C: \\Mia\\123\\Git,", "С:[Мiа\\123]Git"), "C:\\Mia\\123\\Git")

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((160, 960, 3), dtype=np.uint8)
            boxes = [(10, 10, 920, 46), (10, 56, 920, 92), (10, 102, 920, 138)]

            def _spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            latin_subcrop_count = 0

            def fake_detailed(crops_in, pack: str):
                nonlocal latin_subcrop_count
                if pack == "eslav":
                    s0 = "ізапушено вmаіn наоrigin і mainта Stеaт"
                    s1 = "Синхронізовано в С:[Мiа\\123]Git, тест"
                    s2 = "Шлях C:\\Документи\\file.txt готовий"
                    return [
                        (s0, 0.90, _spans(s0), float(len(s0) * 2)),
                        (s1, 0.89, _spans(s1), float(len(s1) * 2)),
                        (s2, 0.92, _spans(s2), float(len(s2) * 2)),
                    ]
                if pack == "latin":
                    latin_subcrop_count += len(crops_in)
                    # Усі 3 рядки містять унікальну кирилицю, тому викликається лише уточнення фрагментів
                    return [
                        ("в main", 0.96, _spans("в main"), 12.0),
                        ("на origin", 0.96, _spans("на origin"), 18.0),
                        ("main", 0.95, _spans("main"), 8.0),
                        ("Steam", 0.98, _spans("Steam"), 10.0),
                        ("C: \\Mia\\123\\Git,", 0.97, _spans("C: \\Mia\\123\\Git,"), 28.0),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(latin_subcrop_count, 5)
            self.assertEqual(
                out_text,
                "ізапушено в main на origin і main та Steam\n"
                "Синхронізовано в C:\\Mia\\123\\Git, тест\n"
                "Шлях C:\\Документи\\file.txt готовий",
            )

    def test_auto_mode_keeps_eslav_spaces_when_plain_latin_merges_words(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((140, 520, 3), dtype=np.uint8)
            boxes = [(10, 10, 480, 44), (10, 56, 480, 90)]

            def _spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            def fake_detailed(crops_in, pack: str):
                if pack == "eslav":
                    s0 = "(GitLab) ta github (GitHub)."
                    s1 = "Grusse aus Munchen"
                    return [
                        (s0, 0.96, _spans(s0), float(len(s0) * 2)),
                        (s1, 0.85, _spans(s1), float(len(s1) * 2)),
                    ]
                if pack == "latin":
                    s0_lat = "(GitLab) tagithub(GitHub)."
                    s1_lat = "Grüße aus München"
                    return [
                        (s0_lat, 0.97, _spans(s0_lat), float(len(s0_lat) * 2)),
                        (s1_lat, 0.95, _spans(s1_lat), float(len(s1_lat) * 2)),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(out_text, "(GitLab) ta github (GitHub).\nGrüße aus München")

    def test_sort_boxes_reading_order_respects_line_h_and_horizontal_overlap(self) -> None:
        # 3 похилі накладені по X рядки з високим bbox, але меншою фактичною висотою рядка line_h
        tilted_boxes = [
            OcrLineBox(x1=241, y1=33, x2=692, y2=153, text="Науково-популярне видання", conf=0.94, line_h=38),
            OcrLineBox(x1=335, y1=96, x2=589, y2=183, text="Кривий Ріг", conf=0.80, line_h=47),
            OcrLineBox(x1=77, y1=98, x2=870, y2=278, text="Присвячується 225-річчю міста", conf=0.95, line_h=46),
        ]
        rows = sort_boxes_reading_order(tilted_boxes)
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            join_ocr_lines(tilted_boxes),
            "Науково-популярне видання\nКривий Ріг\nПрисвячується 225-річчю міста",
        )

        # Сусідні по горизонталі бокси без перекриття все ще об'єднуються в один рядок
        same_line = [
            OcrLineBox(x1=200, y1=10, x2=360, y2=42, text="github", conf=0.96, line_h=32),
            OcrLineBox(x1=10, y1=12, x2=185, y2=43, text="GitLab та", conf=0.95, line_h=31),
        ]
        self.assertEqual(len(sort_boxes_reading_order(same_line)), 1)
        self.assertEqual(join_ocr_lines(same_line), "GitLab та github")

    def test_filters_tiny_low_confidence_noise_boxes_while_keeping_bullets_and_solo_boxes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((220, 420, 3), dtype=np.uint8)
            boxes = [
                (10, 10, 30, 28),    # високонадійний маркер '•'
                (38, 10, 320, 44),   # надійний заголовок
                (10, 70, 58, 86),    # шум 5 символів із conf < 0.42
                (10, 100, 30, 117),  # дрібний шум <=3 символів із conf < 0.66
            ]

            def _spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            def fake_detailed(crops_in, pack: str):
                if pack == "eslav":
                    return [
                        ("•", 0.74, _spans("•"), 2.0),
                        ("ЕЛЕКТРОМАШПРОМСЕРВИС", 0.99, _spans("ЕЛЕКТРОМАШПРОМСЕРВИС"), 40.0),
                        ("дi4mн", 0.23, _spans("дi4mн"), 10.0),
                        ("Dew", 0.51, _spans("Dew"), 6.0),
                    ]
                if pack == "latin":
                    return [
                        ("•", 0.995, _spans("•"), 2.0),
                        ("Jo", 0.64, _spans("Jo"), 4.0),
                        ("Bin-", 0.53, _spans("Bin-"), 8.0),
                        ("Jo", 0.64, _spans("Jo"), 4.0),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_filtered, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(out_filtered, "• ЕЛЕКТРОМАШПРОМСЕРВИС")

            # Коли надійних боксів немає, єдиний низькодовірний бокс не відкидається
            def fake_solo(crops_in, pack: str):
                if pack == "eslav":
                    return [("Jo", 0.55, _spans("Jo"), 4.0)]
                return [("Jo", 0.60, _spans("Jo"), 4.0)]

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=[(10, 10, 32, 26)]),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_solo),
            ):
                out_solo, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(out_solo, "Jo")

    def test_paragraph_and_heading_separation_in_join_ocr_lines(self) -> None:
        # 1) Заголовок (line_h=44) -> звичайний текст (line_h=22), далі порожній проміжок 28 px -> 2-й абзац,
        # а також неперетинна права колонка
        boxes = [
            OcrLineBox(x1=20, y1=10, x2=320, y2=54, text="Заголовок розділу", conf=0.98, line_h=44),
            OcrLineBox(x1=20, y1=62, x2=380, y2=84, text="Перший рядок першого абзацу.", conf=0.96, line_h=22),
            OcrLineBox(x1=20, y1=90, x2=360, y2=112, text="Другий рядок першого абзацу.", conf=0.96, line_h=22),
            OcrLineBox(x1=20, y1=142, x2=370, y2=164, text="Початок другого абзацу.", conf=0.96, line_h=22),
            OcrLineBox(x1=520, y1=180, x2=740, y2=202, text="Окрема колонка праворуч", conf=0.95, line_h=22),
        ]
        self.assertEqual(
            join_ocr_lines(boxes),
            "Заголовок розділу\n\n"
            "Перший рядок першого абзацу.\n"
            "Другий рядок першого абзацу.\n\n"
            "Початок другого абзацу.\n\n"
            "Окрема колонка праворуч",
        )
        self.assertEqual(
            join_ocr_lines(boxes, separate_paragraphs=False),
            "Заголовок розділу\n"
            "Перший рядок першого абзацу.\n"
            "Другий рядок першого абзацу.\n"
            "Початок другого абзацу.\n"
            "Окрема колонка праворуч",
        )

    def test_vertical_japanese_tategaki_reading_order_and_paragraphs(self) -> None:
        # Вертикальні стовпці читаються справа наліво; останній короткий рядок + відступ починають новий абзац
        v_boxes = [
            # Лівий стовпець (останній, x=40..70)
            OcrLineBox(x1=40, y1=42, x2=70, y2=320, text="新しい段落です。", conf=0.95, line_h=28),
            # Середній короткий стовпець (кінець 1-го абзацу, x=110..140, нижній край 200 << typical_bottom 320)
            OcrLineBox(x1=110, y1=20, x2=140, y2=200, text="終わりの文。", conf=0.95, line_h=28),
            # Правий стовпець (початок 1-го абзацу, x=180..210) розбитий по вертикалі на 2 частини
            OcrLineBox(x1=180, y1=20, x2=210, y2=150, text="最初の列", conf=0.96, line_h=28),
            OcrLineBox(x1=180, y1=158, x2=210, y2=320, text="の続き", conf=0.96, line_h=28),
        ]
        cols = sort_boxes_reading_order(v_boxes)
        self.assertEqual(len(cols), 3)
        self.assertEqual([b.text for b in cols[0]], ["最初の列", "の続き"])
        self.assertEqual([b.text for b in cols[1]], ["終わりの文。"])
        self.assertEqual([b.text for b in cols[2]], ["新しい段落です。"])
        # Склеювання всередині CJK без зайвих пробілів + перенесення абзацу
        self.assertEqual(join_ocr_lines(v_boxes), "最初の列の続き\n終わりの文。\n\n新しい段落です。")

    def test_standalone_cyrillic_connectors_and_stray_cyrillic_in_latin(self) -> None:
        self.assertEqual(
            repair_standalone_cyrillic_connectors("Помилка Steam 1006 y файлі"),
            "Помилка Steam 1006 у файлі",
        )
        self.assertEqual(
            repair_standalone_cyrillic_connectors("Код 007 i слово"),
            "Код 007 і слово",
        )
        # Математичні вирази та сусідні унікально латинські слова не змінюються
        for keep in ("Значення x + y = 5", "Індекс i = 0", "Тест my y test"):
            self.assertEqual(repair_standalone_cyrillic_connectors(keep), keep)

        self.assertTrue(is_predominantly_latin_with_stray_cyrillic("Ctrl + Alt + т"))
        self.assertFalse(is_predominantly_latin_with_stray_cyrillic("Привіт Ctrl"))

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((160, 420, 3), dtype=np.uint8)
            boxes = [
                (10, 10, 260, 42),   # Ctrl + Alt + т -> latin
                (10, 56, 36, 82),    # кругла квадратна іконка © (26x26) -> фільтрується
                (10, 96, 36, 122),   # кругла квадратна іконка, де eslav повернув "", а latin "O" -> фільтрується
            ]

            def _spans(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            def fake_detailed(crops_in, pack: str):
                _ = crops_in
                if pack == "eslav":
                    return [
                        ("Ctrl + Alt + т", 0.97, _spans("Ctrl + Alt + т"), 28.0),
                        ("©", 0.94, _spans("©"), 2.0),
                        ("", 0.0, [], 2.0),
                    ]
                if pack == "latin":
                    return [
                        ("Ctrl + Alt + T", 0.95, _spans("Ctrl + Alt + T"), 28.0),
                        ("©", 0.95, _spans("©"), 2.0),
                        ("O", 0.92, _spans("O"), 2.0),
                    ]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_txt, _ms = eng.recognize_bgr(img, lang_mode="auto")
            self.assertEqual(out_txt, "Ctrl + Alt + T")

    def test_cjk_fallback_keeps_cyrillic_and_aspect_ratio_splits_batches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in (
                "ppocrv5_mobile_det.onnx",
                "eslav_rec.onnx",
                "eslav_dict.txt",
                "latin_rec.onnx",
                "latin_inference.yml",
                "cjk_rec.onnx",
                "cjk_inference.yml",
            ):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((100, 420, 3), dtype=np.uint8)
            boxes = [(10, 10, 340, 44)]

            def fake_detailed(crops_in, pack: str):
                _ = crops_in
                if pack == "eslav":
                    return [("Жоржина", 0.62, [(0, 2)] * 7, 14.0)]
                if pack == "cjk":
                    # Не-CJK галюцинація з вищим conf не повинна перебивати українське слово при conf >= 0.55
                    return [("Tops", 0.91, [(0, 2)] * 4, 8.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_cyr, _ms = eng.recognize_bgr(img, lang_mode="auto")
            self.assertEqual(out_cyr, "Жоржина")

            # Обмеження розкиду пропорцій у _recognize_crops_detailed: вузький (w=48) і широкий (w=400) -> 2 окремі батчі
            batch_sizes: list[int] = []

            class _FakeInp:
                name = "x"
                shape = [1, 3, 48, 320]

            class _FakeSess:
                def get_inputs(self):
                    return [_FakeInp()]

                def run(self, _out, feed):
                    arr = feed["x"]
                    batch_sizes.append(int(arr.shape[0]))
                    logits = np.full((arr.shape[0], 4, 4), -10.0, dtype=np.float32)
                    logits[:, :, 0] = 5.0
                    logits[:, 1, 1] = 8.0
                    return [logits]

            narrow_crop = np.zeros((32, 48, 3), dtype=np.uint8)
            wide_crop = np.zeros((32, 400, 3), dtype=np.uint8)
            with patch.object(eng, "_get_recognizer", return_value=(_FakeSess(), ["A", "B"])):
                res = eng._recognize_crops_detailed([narrow_crop, wide_crop], "latin")
            self.assertEqual(len(res), 2)
            self.assertEqual(batch_sizes, [1, 1])

    def test_rtl_arabic_normalization_lazy_extra_scripts_and_yml_dict_sync(self) -> None:
        # 1) RTL-нормалізація перевертає візуальний порядок справа наліво, але зберігає числа/латиницю вперед
        self.assertEqual(reverse_visual_rtl_to_logical("2026 ابحرم"), "مرحبا 2026")
        self.assertEqual(reverse_visual_rtl_to_logical("Звичайний текст"), "Звичайний текст")

        # 2) Офіційний YAML-словник переважає застарілий txt (міграція monkt 502 -> official latin 860)
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            dict_txt = mdir / "latin_dict.txt"
            yml = mdir / "latin_inference.yml"
            dict_txt.write_text("old1\nold2\n", encoding="utf-8")
            yml.write_text("PostProcess:\n  character_dict:\n  - a\n  - ż\n  - ź\n", encoding="utf-8")
            chars = _load_dict_chars(dict_txt, yml_fallback=yml)
            self.assertEqual(chars, ["a", "ż", "ź"])
            self.assertEqual(dict_txt.read_text(encoding="utf-8").splitlines(), ["a", "ż", "ź"])

            # 3) Лінивий виклик додаткових скриптів (arabic / korean / greek)
            for fname in (
                "ppocrv5_mobile_det.onnx",
                "eslav_rec.onnx",
                "eslav_dict.txt",
                "latin_rec.onnx",
                "latin_inference.yml",
                "arabic_rec.onnx",
                "arabic_inference.yml",
                "korean_rec.onnx",
                "korean_inference.yml",
                "devanagari_rec.onnx",
                "devanagari_inference.yml",
                "thai_rec.onnx",
                "thai_inference.yml",
                "greek_rec.onnx",
                "greek_inference.yml",
            ):
                (mdir / fname).write_bytes(b"stub")

            self.assertTrue(is_ocr_pack_installed("latin", mdir))
            self.assertTrue(is_ocr_extra_installed(mdir))

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((180, 420, 3), dtype=np.uint8)
            boxes = [(10, 10, 260, 44), (10, 56, 260, 90), (10, 102, 260, 136)]

            def _sp(s: str):
                return [(i * 2, i * 2 + 2) for i in range(len(s))]

            called_packs: list[str] = []

            def fake_multi(crops_in, pack: str):
                called_packs.append(pack)
                if pack == "eslav":
                    return [
                        ("Привіт світе", 0.97, _sp("Привіт світе"), 24.0),
                        ("123", 0.35, _sp("123"), 6.0),
                        ("?", 0.30, _sp("?"), 2.0),
                    ]
                if pack == "latin":
                    return [
                        ("123", 0.35, _sp("123"), 6.0),
                        ("?", 0.30, _sp("?"), 2.0),
                    ]
                if pack == "arabic":
                    # Рядок 0 = arabic, Рядок 1 = не-arabic
                    return [
                        ("2026 ابحرم", 0.92, _sp("2026 ابحرم"), 18.0),
                        ("?", 0.20, _sp("?"), 2.0),
                    ]
                if pack == "korean":
                    return [("안녕하세요", 0.94, _sp("안녕하세요"), 10.0)]
                return [("", 0.0, [], 1.0)] * len(crops_in)

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_multi),
            ):
                out_multi, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(out_multi, "Привіт світе\nمرحبا 2026\n안녕하세요")
            # У devanagari/thai/greek уже не залишилось невирішених рядків після arabic + korean
            self.assertNotIn("devanagari", called_packs)
            self.assertNotIn("thai", called_packs)
            self.assertNotIn("greek", called_packs)

    def test_ellipsis_rtl_brackets_extended_latin_and_latinized_cyrillic_helpers(self) -> None:
        self.assertEqual(normalize_ellipsis_artifacts("област.…"), "област...")
        self.assertEqual(normalize_ellipsis_artifacts("област…."), "област...")
        self.assertEqual(normalize_ellipsis_artifacts("запис...."), "запис...")
        self.assertEqual(normalize_ellipsis_artifacts("запис.."), "запис...")
        self.assertEqual(normalize_ellipsis_artifacts("大丈夫…"), "大丈夫…")

        # Дзеркалення парних дужок при RTL-нормалізації
        self.assertEqual(reverse_visual_rtl_to_logical("(2026 ابحرم)"), "(مرحبا 2026)")

        # Розширена латинська діакритика (\u1E00-\u1EFF, напр. в'єтнамська)
        self.assertTrue(_LATIN_CHAR_RE.search("Tiếng"))
        self.assertTrue(_LATIN_DIACRITIC_RE.search("ệ"))

        # Виявлення спотвореної латинизованої кирилиці без хибних спрацьовувань на звичайні слова
        self.assertTrue(_looks_like_latinized_cyrillic("icnancbкa"))
        self.assertTrue(_looks_like_latinized_cyrillic("pymyncbka"))
        self.assertTrue(_looks_like_latinized_cyrillic("φpaHyy3bka"))
        self.assertFalse(_looks_like_latinized_cyrillic("book"))
        self.assertFalse(_looks_like_latinized_cyrillic("feedback"))

    def test_hotkey_case_vertical_flip_guard_and_visual_row_icon_filter(self) -> None:
        # Малюємо чіткі піксельні гліфи напряму в numpy (у headless Qt offscreen QFont малює tofu-блоки)
        def _draw_hotkey_sample(text: str, key_y0: int, key_y1: int) -> tuple[np.ndarray, list[tuple[int, int]], float]:
            cw = max(120, len(text) * 12 + 20)
            buf = np.full((26, cw, 3), 28, dtype=np.uint8)
            spans: list[tuple[int, int]] = []
            for idx, ch_t in enumerate(text):
                x0 = 10 + idx * 12
                spans.append((idx * 2 + 1, idx * 2 + 3))
                if ch_t == " ":
                    continue
                if ch_t == "+":
                    buf[11:13, x0 + 1 : x0 + 9] = 240
                    buf[8:16, x0 + 4 : x0 + 6] = 240
                elif idx == len(text) - 1:
                    buf[key_y0 : key_y1 + 1, x0 + 1 : x0 + 9] = 240
                elif "A" <= ch_t <= "Z":
                    buf[4:18, x0 + 1 : x0 + 9] = 240  # cap_y0=4, cap_y1=17, cap_h=14
                else:
                    buf[8:18, x0 + 1 : x0 + 9] = 240
            return buf, spans, float(len(text) * 2 + 2)

        # 1) Велика літера 'S' (y=4..17, cap_h=14), яку OCR помилково прочитав як малу 's' -> відновлюється в 'S'
        crop_upper, sp_upper, seq_upper = _draw_hotkey_sample("Ctrl + Shift + Win + s", 4, 17)
        self.assertEqual(
            _find_hotkey_case_replacements(crop_upper, "Ctrl + Shift + Win + s", sp_upper, seq_upper),
            [(21, 22, "S")],
        )

        # 2) Справжня мала 'p' з нижнім виносом (y=8..21) і справжня мала 's' (y=8..17) лишаються малими
        crop_p, sp_p, seq_p = _draw_hotkey_sample("Ctrl + p", 8, 21)
        self.assertEqual(_find_hotkey_case_replacements(crop_p, "Ctrl + p", sp_p, seq_p), [])
        crop_s, sp_s, seq_s = _draw_hotkey_sample("Ctrl + s", 8, 17)
        self.assertEqual(_find_hotkey_case_replacements(crop_s, "Ctrl + s", sp_s, seq_s), [])

        # Візуальний фільтр: кругле кільце, помилково прочитане як 'T', відсіюється, а '1' зберігається
        ring_crop = np.full((26, 26, 3), 24, dtype=np.uint8)
        for y in range(4, 22):
            for x in range(4, 22):
                d = ((x - 12.5) / 8.5) ** 2 + ((y - 12.5) / 8.5) ** 2
                if 0.35 <= d <= 1.0:
                    ring_crop[y, x] = (230, 140, 20)
        one_crop = np.full((26, 16, 3), 24, dtype=np.uint8)
        one_crop[5:21, 7:10] = (235, 235, 235)
        text_crop = np.full((26, 140, 3), 24, dtype=np.uint8)
        text_crop[6:20, 4:136] = (235, 235, 235)

        self.assertTrue(
            _is_visual_row_icon(
                [(10, 10, 36, 36), (50, 10, 190, 36)],
                [ring_crop, text_crop],
                ["T", "Valid row label"],
                [0.82, 0.96],
                0,
                True,
                22.0,
            )
        )
        self.assertFalse(
            _is_visual_row_icon(
                [(10, 10, 26, 36), (40, 10, 180, 36)],
                [one_crop, text_crop],
                ["1", "First list item"],
                [0.86, 0.96],
                0,
                True,
                22.0,
            )
        )

        # Захист _try_flipped_rotated від перевертання довгої вертикальної CJK-смуги через одиничний '+'
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt", "cjk_rec.onnx", "cjk_inference.yml"):
                (mdir / fname).write_bytes(b"stub")
            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((420, 100, 3), dtype=np.uint8)
            strip_crop = np.zeros((32, 300, 3), dtype=np.uint8)
            strip_crop[:, :12, 0] = 255  # маркер орієнтації
            vbox = _DetectedBox((20, 20, 52, 320), crop=strip_crop, angle_deg=90.0, is_rotated=True, layout_box=(20, 20, 52, 320), layout_h=32)

            seen_first_col_flipped = []

            def fake_det_flip(crops_in, pack: str):
                if pack == "eslav":
                    if int(crops_in[0][0, 0, 0]) == 255:
                        return [("", 0.0, [], 4.0)]
                    return [("+", 0.91, [(0, 2)], 4.0)]
                if pack == "cjk":
                    seen_first_col_flipped.append(int(crops_in[0][0, 0, 0]) == 255)
                    return [("羅華其土衆生", 0.98, [(i, i + 1) for i in range(6)], 12.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=[vbox]),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_det_flip),
            ):
                out_vert, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertTrue(seen_first_col_flipped[0])
            self.assertEqual(out_vert, "羅華其土衆生")

    def test_cyrillic_i_repair_distinguishes_dotted_stem_from_two_stem_i(self) -> None:
        # 1) Один вузький штрих із крапкою вгорі ("и" помилково) -> "і"
        crop_dot_i = np.full((34, 80, 3), 255, dtype=np.uint8)
        crop_dot_i[11:30, 14:17, :] = 20  # високий сусідній гліф для опорної висоти
        crop_dot_i[11:14, 38:41, :] = 20  # крапка над "і"
        crop_dot_i[17:30, 38:41, :] = 20  # вузький одиночний штрих "і"
        reps1 = _find_cyrillic_i_replacements(
            crop_dot_i,
            "ти",
            [(14, 20), (37, 42)],
            80.0,
        )
        self.assertEqual(reps1, [(1, 2, "і")])

        # 2) Два виразні штрихи без крапки ("і" помилково) -> "и"
        crop_two_stem = np.full((34, 80, 3), 255, dtype=np.uint8)
        crop_two_stem[11:30, 14:17, :] = 20
        crop_two_stem[13:30, 34:37, :] = 20   # лівий штрих "и"
        crop_two_stem[13:30, 48:51, :] = 20   # правий штрих "и" (ширина 17 px ~ h)
        crop_two_stem[24:28, 37:48, :] = 20   # нижня діагональ/перетинка
        reps2 = _find_cyrillic_i_replacements(
            crop_two_stem,
            "ті",
            [(14, 20), (33, 52)],
            80.0,
        )
        self.assertEqual(reps2, [(1, 2, "и")])

    def test_clean_enclosing_frame_and_tall_band_re_recognition(self) -> None:
        # 1) Візуально замкнута рамка навколо світлого тексту -> рамка обрізається
        framed = np.full((36, 140, 3), 245, dtype=np.uint8)
        framed[0:2, :, :] = (200, 90, 30)
        framed[-2:, :, :] = (200, 90, 30)
        framed[:, 0:2, :] = (200, 90, 30)
        framed[:, -2:, :] = (200, 90, 30)
        framed[12:24, 20:110, :] = 25
        cleaned = _try_clean_enclosing_frame(framed)
        self.assertIsNotNone(cleaned)
        assert cleaned is not None
        self.assertEqual(cleaned.shape[0], (36 - 4) + 6)
        self.assertEqual(cleaned.shape[1], (140 - 4) + 8)

        # Звичайний кроп без рамки -> None
        plain = np.full((36, 140, 3), 245, dtype=np.uint8)
        plain[12:24, 20:110, :] = 25
        self.assertIsNone(_try_clean_enclosing_frame(plain))

        # 2) Довгий низьковпевнений кроп витягує текстову смугу; інтеграція із рамкою у recognize_bgr
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "eslav_rec.onnx", "eslav_dict.txt"):
                (mdir / fname).write_bytes(b"stub")
            eng = OcrEngine(models_dir=mdir)

            img = np.full((220, 560, 3), 245, dtype=np.uint8)
            img[10:12, 10:210, :] = (210, 80, 20)
            img[82:84, 10:210, :] = (210, 80, 20)
            img[10:84, 10:12, :] = (210, 80, 20)
            img[10:84, 208:210, :] = (210, 80, 20)
            # Смуга висококонтрастного тексту в нижній частині високого кропу
            for x in range(28, 180, 8):
                img[42:58, x : x + 4, :] = 20

            call_idx = {"n": 0}

            def fake_det_bands(crops_in, pack: str):
                _ = pack
                call_idx["n"] += 1
                if call_idx["n"] == 1:
                    return [("?", 0.45, [(0, 2)], 6.0)]
                if crops_in[0].shape[0] < 60:
                    return [("текст поруч", 0.94, [(i * 2, i * 2 + 2) for i in range(11)], 24.0)]
                return [("?", 0.45, [(0, 2)], 6.0)]

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=[(26, 26, 226, 100)]),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_det_bands),
            ):
                out_txt, _ms = eng.recognize_bgr(img, lang_mode="auto")
            self.assertEqual(out_txt, "текст поруч")

    def test_arc_unwarp_extracts_horizontal_crop_from_curved_banner(self) -> None:
        img = np.full((320, 420, 3), 20, dtype=np.uint8)
        cx, cy, r_mid = 210.0, 230.0, 110.0
        thetas = np.linspace(-2.5, -0.65, 240)
        rs = np.linspace(r_mid - 9.0, r_mid + 9.0, 7)
        pts_list = []
        for th in thetas:
            for r in rs:
                px = int(round(cx + r * np.cos(th)))
                py = int(round(cy + r * np.sin(th)))
                img[py, px, :] = (240, 240, 240)
                pts_list.append([float(px), float(py)])
        unwarped = _try_unwarp_arc_crop(img, np.asarray(pts_list, dtype=np.float64))
        self.assertIsNotNone(unwarped)
        assert unwarped is not None
        crop, glyph_h = unwarped
        self.assertGreater(crop.shape[1], crop.shape[0] * 2)
        self.assertGreater(glyph_h, 10.0)

    def test_repeating_geometric_noise_rule_d_and_script_guards(self) -> None:
        # 1) Спіраль блокнота на повернутому боксі фільтрується
        self.assertTrue(_is_repeating_geometric_noise("CCCCCCCCCCC", 0.89, True, True))
        self.assertTrue(_is_repeating_geometric_noise("ecceceecee", 0.72, True, True))
        self.assertFalse(_is_repeating_geometric_noise("NOTEBOOK", 0.99, True, True))
        self.assertFalse(_is_repeating_geometric_noise("111111", 0.70, True, True))
        self.assertFalse(_is_repeating_geometric_noise("CCCCCCCCCCC", 0.89, False, True))

        # 2) Rule D: ізольована квадратна іконка '*' / '×' без тексту поруч у тому самому рядку
        boxes_iso = [
            _DetectedBox((10, 10, 240, 36), layout_box=(10, 10, 240, 36)),
            _DetectedBox((60, 70, 84, 94), layout_box=(60, 70, 84, 94)),
        ]
        crops_iso = [np.zeros((26, 230, 3), dtype=np.uint8), np.full((24, 24, 3), 240, dtype=np.uint8)]
        crops_iso[1][6:18, 6:18, :] = 30
        self.assertTrue(
            _is_visual_row_icon(
                boxes_iso,
                crops_iso,
                ["Заголовок", "×"],
                [0.95, 0.82],
                1,
                True,
                26.0,
            )
        )

        # Із текстом поруч у тому самому рядку — зберігається
        boxes_row = [
            _DetectedBox((100, 70, 260, 94), layout_box=(100, 70, 260, 94)),
            _DetectedBox((60, 70, 84, 94), layout_box=(60, 70, 84, 94)),
        ]
        self.assertFalse(
            _is_visual_row_icon(
                boxes_row,
                crops_iso,
                ["Закрити", "*"],
                [0.95, 0.90],
                1,
                True,
                26.0,
            )
        )

        # 3) 40% скрипт-захист і захист домінуючої кирилиці у Step B
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in (
                "ppocrv5_mobile_det.onnx",
                "eslav_rec.onnx",
                "eslav_dict.txt",
                "latin_rec.onnx",
                "latin_dict.txt",
                "thai_rec.onnx",
                "thai_inference.yml",
            ):
                (mdir / fname).write_bytes(b"stub")
            eng = OcrEngine(models_dir=mdir)
            best_details = [("Hello", 0.72, [], 10.0)]
            best_texts = ["Hello"]
            best_confs = [0.72]
            best_packs = ["eslav"]
            crop_stub = np.zeros((24, 120, 3), dtype=np.uint8)
            with patch.object(eng, "_recognize_crops_detailed", return_value=[("Heloก", 0.92, [], 10.0)]):
                eng._run_script_pack_on_indices(
                    "thai",
                    [crop_stub],
                    [0],
                    best_details,
                    best_texts,
                    best_confs,
                    best_packs,
                )
            # Лише 1 тайський символ із 5 (< 40%) не перезаписує рядок із conf >= 0.70 і len >= 5
            self.assertEqual(best_texts[0], "Hello")
            self.assertEqual(best_packs[0], "eslav")

            # Захист домінуючої кирилиці у Step B (_collect_mixed_and_gap_replacements)
            mixed_crop = np.full((28, 220, 3), 255, dtype=np.uint8)
            tok_txt = "Слоzо тест"
            tok_spans = [(i * 2, i * 2 + 2) for i in range(len(tok_txt))]
            had_gap = [False]

            def fake_step_b(crops_in, pack: str):
                if pack == "eslav":
                    return [("Слово", 0.80, [(0, 2)] * 5, 10.0)] * len(crops_in)
                if pack == "latin":
                    return [("Clozo", 0.95, [(0, 2)] * 5, 10.0)] * len(crops_in)
                return []

            with patch.object(eng, "_recognize_crops_detailed", side_effect=fake_step_b):
                reps_map = eng._collect_mixed_and_gap_replacements(
                    [mixed_crop],
                    [_DetectedBox((0, 0, 220, 28))],
                    ["eslav"],
                    [(tok_txt, 0.82, tok_spans, 22.0)],
                    has_latin=True,
                    has_cjk=False,
                    had_recovered_gap=had_gap,
                )
            self.assertEqual(reps_map.get(0, []), [])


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
        from core.config import DEFAULT_CONFIG, config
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

                # Independent OCR window appearance settings update OCR window theme without affecting overlay
                config._data["ocr_window_bg_color"] = "#223344"
                config._data["ocr_window_font_size"] = 22
                config._data["ocr_window_elements_opacity"] = 80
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
        from core.config import DEFAULT_CONFIG, config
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
                    self.assertFalse(hasattr(win, "ocr_cjk_btn"))
                    self.assertTrue(hasattr(win, "ocr_auto_speak_chk"))
                    self.assertTrue(hasattr(win, "ocr_auto_speak_show_win_chk"))
                    self.assertTrue(hasattr(win, "ocr_appearance_btn"))
                    self.assertFalse(win.ocr_capture_now_btn.isHidden())
                    self.assertFalse(win.ocr_appearance_btn.isHidden())

                    win.ocr_enable_chk.setChecked(True)
                    self.assertTrue(config.get("ocr_enabled"))

                    req_id = win._ocr_request_seq
                    win._on_ocr_recognition_finished(req_id, "Текст із картинки and English", 115, "")
                    self.assertEqual(win.ocr_window.input_edit.text(), "Текст із картинки and English")
                    mock_speak.assert_not_called()

                    # Overlay theme preview does NOT affect ocr_window (OCR has independent appearance)
                    config._data["overlay_bg_color"] = "#102030"
                    config._data["ocr_window_bg_color"] = "#13151F"
                    win._apply_overlay_preview("text_only")
                    self.assertEqual(win.ocr_window._bg_paint_color.name().lower(), "#13151f")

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
        from core.config import DEFAULT_CONFIG, config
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

    def test_hint_and_guide_dialogs_are_non_modal_and_do_not_block_main_window(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from ui.dialogs import (
            ApiGuideDialog,
            HelpButton,
            InfoPopupDialog,
            VoiceCloneGuideDialog,
            close_registered_non_modal_dialogs,
            open_non_modal_dialog,
        )
        from ui.main_window import MainWindow
        from core.config import DEFAULT_CONFIG, config

        app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            with patch.object(config, "save", return_value=None):
                win = MainWindow()
                try:
                    help_btn = HelpButton("Тест підказки", "Пояснення", win)
                    help_btn.show_help()
                    app.processEvents()

                    registry = getattr(win, "_sv_non_modal_dialogs", {})
                    self.assertIn(("help_button", id(help_btn)), registry)
                    info_dlg = registry[("help_button", id(help_btn))]
                    self.assertIsInstance(info_dlg, InfoPopupDialog)
                    self.assertFalse(info_dlg.isModal())
                    self.assertEqual(info_dlg.windowModality(), Qt.WindowModality.NonModal)
                    self.assertTrue(info_dlg.isVisible())
                    self.assertIsNone(app.activeModalWidget())

                    # Clicking the same HelpButton reuses the open popup without duplicating it
                    help_btn.show_help()
                    app.processEvents()
                    self.assertIs(registry[("help_button", id(help_btn))], info_dlg)

                    # ApiGuideDialog & VoiceCloneGuideDialog open non-modally and reuse per key
                    guide_dlg = open_non_modal_dialog(
                        win,
                        ("api_guide", "elevenlabs"),
                        lambda: ApiGuideDialog("elevenlabs", win),
                    )
                    clone_dlg = open_non_modal_dialog(
                        win,
                        ("clone_guide", "omnivoice"),
                        lambda: VoiceCloneGuideDialog(win, engine_id="omnivoice", engine_title="OmniVoice"),
                    )
                    app.processEvents()
                    self.assertFalse(guide_dlg.isModal())
                    self.assertEqual(guide_dlg.windowModality(), Qt.WindowModality.NonModal)
                    self.assertTrue(guide_dlg.isVisible())
                    self.assertFalse(clone_dlg.isModal())
                    self.assertEqual(clone_dlg.windowModality(), Qt.WindowModality.NonModal)
                    self.assertTrue(clone_dlg.isVisible())
                    self.assertIsNone(app.activeModalWidget())

                    guide_again = open_non_modal_dialog(
                        win,
                        ("api_guide", "elevenlabs"),
                        lambda: ApiGuideDialog("elevenlabs", win),
                    )
                    self.assertIs(guide_again, guide_dlg)

                    close_registered_non_modal_dialogs(win)
                    app.processEvents()
                    self.assertEqual(getattr(win, "_sv_non_modal_dialogs", {}), {})
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig

    def test_hint_and_guide_texts_are_selectable_and_copyable(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QLabel
        from core.config import DEFAULT_CONFIG, config
        from ui.dialogs import (
            ApiGuideDialog,
            ErrorPopupDialog,
            InfoPopupDialog,
            LocalModelDownloadNoticeDialog,
            Qwen3QuantChoiceDialog,
            VoiceCloneGuideDialog,
        )
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])

        info_dlg = InfoPopupDialog("Тест", "Скопіюй це слово із підказки")
        api_dlg = ApiGuideDialog("elevenlabs")
        clone_dlg = VoiceCloneGuideDialog(engine_id="omnivoice", engine_title="OmniVoice")
        err_dlg = ErrorPopupDialog("Download timed out from huggingface.co")
        notice_dlg = LocalModelDownloadNoticeDialog("OmniVoice")
        quant_dlg = Qwen3QuantChoiceDialog(8.0)

        try:
            for dlg in (info_dlg, api_dlg, clone_dlg, err_dlg, notice_dlg, quant_dlg):
                labels = [lbl for lbl in dlg.findChildren(QLabel) if lbl.text().strip()]
                self.assertTrue(labels, msg=f"Expected labels in {type(dlg).__name__}")
                for lbl in labels:
                    self.assertTrue(
                        bool(lbl.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse),
                        msg=f"Label not selectable in {type(dlg).__name__}: {lbl.text()[:40]!r}",
                    )

            info_dlg.show()
            app.processEvents()
            body_lbl = info_dlg._body_label
            QTest.mouseClick(body_lbl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(16, 16))
            QTest.keyClick(body_lbl, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(body_lbl, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            app.processEvents()
            self.assertTrue(body_lbl.hasSelectedText())
            self.assertEqual(body_lbl.selectedText(), "Скопіюй це слово із підказки")
            self.assertEqual(app.clipboard().text(), "Скопіюй це слово із підказки")
        finally:
            for dlg in (info_dlg, api_dlg, clone_dlg, err_dlg, notice_dlg, quant_dlg):
                dlg.close()
                dlg.deleteLater()
            app.processEvents()

        orig = dict(config._data)
        try:
            with patch.object(config, "save", return_value=None):
                win = MainWindow()
                try:
                    for hint_lbl in (
                        win.selection_hk_disabled_hint,
                        win.ocr_hk_disabled_hint,
                        win.chat_hk_disabled_hint,
                        win.obs_custom_hint_lbl,
                        win.selection_reader_audio_note,
                        win.ai_status_banner,
                    ):
                        self.assertTrue(
                            bool(hint_lbl.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
                        )
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    app.processEvents()
        finally:
            config._data = orig

    def test_ocr_overlay_and_result_window_work_over_modal_dialogs_and_popups(self) -> None:
        from PySide6.QtCore import QEvent, QPoint, QRect, QTimer, Qt
        from PySide6.QtGui import QMouseEvent, QPixmap
        from PySide6.QtWidgets import QApplication, QDialog, QMenu, QWidget
        from ui.ocr_overlay import ScreenOcrCoordinator
        from ui.overlay_window import FallbackInputWindow

        app = QApplication.instance() or QApplication([])

        class _FakeScreen:
            def __init__(self, geom: QRect) -> None:
                self._geom = geom

            def geometry(self) -> QRect:
                return QRect(self._geom)

            def grabWindow(self, _wid: int) -> QPixmap:
                pm = QPixmap(self._geom.size())
                pm.fill(Qt.GlobalColor.darkBlue)
                return pm

        scr1 = _FakeScreen(QRect(0, 0, 400, 300))
        scr2 = _FakeScreen(QRect(400, 0, 400, 300))

        host = QWidget()
        host.resize(300, 200)
        host.show()

        modal_dlg = QDialog(host)
        modal_dlg.resize(200, 140)
        coord = ScreenOcrCoordinator()
        ocr_win = FallbackInputWindow(ocr_mode=True)
        captured: list[QRect] = []
        cancelled_calls: list[bool] = []
        coord.region_captured.connect(lambda _img, g: captured.append(g))
        coord.cancelled.connect(lambda: cancelled_calls.append(True))

        menu = QMenu(modal_dlg)
        menu.addAction("Menu item")

        checks: dict[str, object] = {}

        def _drive_capture() -> None:
            menu.popup(modal_dlg.mapToGlobal(QPoint(20, 20)))
            app.processEvents()
            checks["popup_before"] = app.activePopupWidget() is menu

            with (
                patch("ui.ocr_overlay.QGuiApplication.screens", return_value=[scr1, scr2]),
                patch("ui.ocr_overlay.QCursor.pos", return_value=QPoint(100, 100)),
            ):
                ok = coord.start_capture()
                checks["started"] = ok
                app.processEvents()

            checks["popup_after"] = app.activePopupWidget()
            checks["overlay_count"] = len(coord._overlays)
            root_ov = [ov for ov in coord._overlays if ov.parent() is None][0]
            child_ov = [ov for ov in coord._overlays if ov.parent() is not None][0]
            checks["root_is_app_modal"] = root_ov.windowModality() == Qt.WindowModality.ApplicationModal
            checks["child_parent_is_root"] = child_ov.parent() is root_ov
            checks["active_modal_is_root"] = app.activeModalWidget() is root_ov

            # Simulate drag-selection on child monitor overlay
            app.sendEvent(
                child_ov,
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    QPoint(20, 20),
                    QPoint(420, 20),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            app.sendEvent(
                child_ov,
                QMouseEvent(
                    QEvent.Type.MouseMove,
                    QPoint(140, 100),
                    QPoint(540, 100),
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            app.sendEvent(
                child_ov,
                QMouseEvent(
                    QEvent.Type.MouseButtonRelease,
                    QPoint(140, 100),
                    QPoint(540, 100),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            app.processEvents()
            checks["overlays_cleared_after_capture"] = not coord.is_active
            checks["modal_restored_after_capture"] = app.activeModalWidget() is modal_dlg

            # OCR result window promotes itself to ApplicationModal when modal_dlg is underneath, then restores NonModal
            ocr_win.open_for_ocr_loading()
            app.processEvents()
            checks["ocr_win_modal_over_dialog"] = ocr_win.windowModality() == Qt.WindowModality.ApplicationModal
            checks["ocr_win_is_active_modal"] = app.activeModalWidget() is ocr_win
            ocr_win.set_ocr_result("Розпізнаний текст", elapsed_ms=25)
            app.processEvents()
            checks["ocr_win_text"] = ocr_win.input_edit.text()

            ocr_win.close_and_restore_focus()
            app.processEvents()
            checks["ocr_win_reset_nonmodal"] = ocr_win.windowModality() == Qt.WindowModality.NonModal
            checks["modal_restored_after_ocr_win"] = app.activeModalWidget() is modal_dlg

            # Start capture again and verify unexpected close emits cancelled and frees state
            with (
                patch("ui.ocr_overlay.QGuiApplication.screens", return_value=[scr1]),
                patch("ui.ocr_overlay.QCursor.pos", return_value=QPoint(50, 50)),
            ):
                coord.start_capture()
            app.processEvents()
            coord._overlays[-1].close()
            app.processEvents()
            checks["cancelled_count"] = len(cancelled_calls)
            checks["is_active_after_close"] = coord.is_active

            modal_dlg.accept()

        QTimer.singleShot(25, _drive_capture)
        modal_dlg.exec()

        try:
            self.assertTrue(checks["popup_before"])
            self.assertTrue(checks["started"])
            self.assertIsNone(checks["popup_after"])
            self.assertEqual(checks["overlay_count"], 2)
            self.assertTrue(checks["root_is_app_modal"])
            self.assertTrue(checks["child_parent_is_root"])
            self.assertTrue(checks["active_modal_is_root"])
            self.assertEqual(captured, [QRect(400, 0, 400, 300)])
            self.assertTrue(checks["overlays_cleared_after_capture"])
            self.assertTrue(checks["modal_restored_after_capture"])
            self.assertTrue(checks["ocr_win_modal_over_dialog"])
            self.assertTrue(checks["ocr_win_is_active_modal"])
            self.assertEqual(checks["ocr_win_text"], "Розпізнаний текст")
            self.assertTrue(checks["ocr_win_reset_nonmodal"])
            self.assertTrue(checks["modal_restored_after_ocr_win"])
            self.assertEqual(checks["cancelled_count"], 1)
            self.assertFalse(checks["is_active_after_close"])

            # Without modal dialog underneath, OCR result window remains NonModal
            ocr_win.open_for_ocr_loading()
            app.processEvents()
            self.assertEqual(ocr_win.windowModality(), Qt.WindowModality.NonModal)
            ocr_win.hide_instantly_for_capture()
        finally:
            coord.cancel_active()
            ocr_win.close()
            ocr_win.deleteLater()
            modal_dlg.close()
            modal_dlg.deleteLater()
            host.close()
            host.deleteLater()
            QApplication.processEvents()

    def test_ocr_hotkey_works_when_interactive_popup_window_is_open(self) -> None:
        import ctypes
        from PySide6.QtWidgets import QApplication
        from core.win_api import KBDLLHOOKSTRUCT, KeyboardHookManager, WM_KEYDOWN

        _app = QApplication.instance() or QApplication([])
        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "ocr_enabled": True,
                "hotkey_ocr_screen": "Ctrl+Shift+O",
                "overlay_style": "interactive_window",
                "input_mode": "window",
            }
        )
        mgr._is_typing = True

        fired: list[bool] = []
        mgr.ocr_screen_triggered.connect(lambda: fired.append(True))

        kb = KBDLLHOOKSTRUCT()
        kb.vkCode = ord("O")
        kb.scanCode = 0
        kb.flags = 0

        with (
            patch.object(mgr, "_get_pressed_modifiers", return_value={"ctrl", "shift"}),
            patch("core.win_api._send_modifier_mask_key", MagicMock()),
        ):
            ret = mgr._low_level_keyboard_proc(0, WM_KEYDOWN, ctypes.addressof(kb))

        self.assertEqual(ret, 1)
        self.assertEqual(fired, [True])

    def test_ocr_card_install_gating_and_auto_speak_modes(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from core.config import DEFAULT_CONFIG, config
        from ui.dialogs import DIALOG_STYLESHEET
        from ui.main_window import MainWindow
        from ui.main_window.styles import MAIN_STYLESHEET

        self.assertIn("QCheckBox:disabled", MAIN_STYLESHEET)
        self.assertIn("QCheckBox:disabled", DIALOG_STYLESHEET)

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            config._data["ocr_enabled"] = True
            config._data["ocr_auto_speak"] = False
            config._data["ocr_auto_speak_show_window"] = True

            # 1) When OCR is NOT installed: enable checkbox is disabled & unchecked, all secondary controls hidden
            with (
                patch.object(config, "save", return_value=None),
                patch("core.ocr_engine.is_ocr_installed", return_value=False),
            ):
                win = MainWindow()
                try:
                    self.assertFalse(win.ocr_enable_chk.isEnabled())
                    self.assertEqual(win.ocr_enable_chk.cursor().shape(), Qt.CursorShape.ArrowCursor)
                    self.assertFalse(win.ocr_enable_chk.isChecked())
                    self.assertFalse(config.get("ocr_enabled"))
                    self.assertTrue(win.ocr_auto_speak_chk.isHidden())
                    self.assertTrue(win.ocr_auto_speak_show_win_wrap.isHidden())
                    self.assertTrue(win.ocr_appearance_btn.isHidden())
                    self.assertTrue(win.ocr_capture_now_btn.isHidden())
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()

            # 2) When OCR IS installed: enable checkbox enabled; sub-checkbox follows auto_speak; auto-speak modes work
            with (
                patch.object(config, "save", return_value=None),
                patch("core.ocr_engine.is_ocr_installed", return_value=True),
                patch("ui.main_window.tts_manager.speak") as mock_speak,
                patch("threading.Thread") as mock_thread,
            ):
                win = MainWindow()
                try:
                    self.assertTrue(win.ocr_enable_chk.isEnabled())
                    self.assertEqual(win.ocr_enable_chk.cursor().shape(), Qt.CursorShape.PointingHandCursor)
                    self.assertFalse(win.ocr_auto_speak_chk.isHidden())
                    self.assertFalse(win.ocr_appearance_btn.isHidden())
                    self.assertFalse(win.ocr_capture_now_btn.isHidden())
                    # auto_speak=False -> sub-checkbox hidden
                    self.assertTrue(win.ocr_auto_speak_show_win_wrap.isHidden())

                    # Enable auto_speak -> sub-checkbox appears
                    win.ocr_auto_speak_chk.setChecked(True)
                    self.assertTrue(config.get("ocr_auto_speak"))
                    self.assertFalse(win.ocr_auto_speak_show_win_wrap.isHidden())

                    # Mode A: auto_speak=True, show_window=True -> opens window AND auto-speaks
                    win.ocr_auto_speak_show_win_chk.setChecked(True)
                    self.assertTrue(config.get("ocr_auto_speak_show_window"))
                    win._ocr_request_seq += 1
                    req_a = win._ocr_request_seq
                    win._on_ocr_region_captured(QImage(20, 20, QImage.Format.Format_RGB32), None)
                    self.assertTrue(win.ocr_window.isVisible())
                    win._on_ocr_recognition_finished(req_a, "Авто озвучення", 90, "")
                    self.assertEqual(win.ocr_window.input_edit.text(), "Авто озвучення")
                    mock_speak.assert_called_once()
                    self.assertEqual(mock_speak.call_args.args[0], "Авто озвучення")
                    self.assertTrue(mock_speak.call_args.kwargs.get("is_selection_reader"))

                    # Mode B: auto_speak=True, show_window=False -> does NOT open window, still auto-speaks
                    mock_speak.reset_mock()
                    win.ocr_window.hide_instantly_for_capture()
                    win.ocr_auto_speak_show_win_chk.setChecked(False)
                    self.assertFalse(config.get("ocr_auto_speak_show_window"))
                    win._ocr_request_seq += 1
                    req_b = win._ocr_request_seq
                    win._on_ocr_region_captured(QImage(20, 20, QImage.Format.Format_RGB32), None)
                    self.assertFalse(win.ocr_window.isVisible())
                    win._on_ocr_recognition_finished(req_b, "Без вікна", 75, "")
                    self.assertFalse(win.ocr_window.isVisible())
                    mock_speak.assert_called_once()
                    self.assertEqual(mock_speak.call_args.args[0], "Без вікна")
                    self.assertTrue(mock_speak.call_args.kwargs.get("is_selection_reader"))

                    # Uncheck auto_speak -> sub-checkbox hides again
                    win.ocr_auto_speak_chk.setChecked(False)
                    self.assertTrue(win.ocr_auto_speak_show_win_wrap.isHidden())
                    _ = mock_thread
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig

    def test_ocr_appearance_dialog_controls_and_decoupling(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
        from core.config import DEFAULT_CONFIG, config
        from ui.dialogs import OcrAppearanceDialog
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            config._data["overlay_font_size"] = 18
            config._data["overlay_bg_color"] = "#13151F"
            config._data["ocr_window_font_size"] = 18
            config._data["ocr_window_bg_color"] = "#13151F"
            with (
                patch.object(config, "save", return_value=None),
                patch("core.ocr_engine.is_ocr_installed", return_value=True),
            ):
                win = MainWindow()
                try:
                    win._open_ocr_appearance_dialog()
                    QApplication.processEvents()

                    reg = getattr(win, "_sv_non_modal_dialogs", {})
                    self.assertIn("ocr_appearance", reg)
                    dlg = reg["ocr_appearance"]
                    self.assertIsInstance(dlg, OcrAppearanceDialog)
                    self.assertFalse(dlg.isModal())
                    self.assertEqual(dlg.windowModality(), Qt.WindowModality.NonModal)

                    # Has only OCR-relevant controls (no draggable chk, style combo, outline, shadow, max_width, move_btn)
                    self.assertFalse(hasattr(dlg, "chk_draggable"))
                    self.assertFalse(hasattr(dlg, "ov_style_combo"))
                    self.assertFalse(hasattr(dlg, "ov_outline_slider"))
                    self.assertFalse(hasattr(dlg, "ov_shadow_slider"))
                    self.assertFalse(hasattr(dlg, "ov_max_width_slider"))
                    self.assertFalse(hasattr(dlg, "move_ov_btn"))
                    self.assertTrue(win.ocr_window._is_draggable())
                    self.assertFalse(DEFAULT_CONFIG["ocr_auto_speak_show_window"])
                    self.assertEqual(DEFAULT_CONFIG["ocr_window_elements_opacity"], 30)

                    # Changing OCR sliders updates ocr_window_* without touching overlay_* or fallback_window
                    prev_fb_bg = win.fallback_window._bg_paint_color.name().lower()
                    dlg.font_slider.setValue(24)
                    dlg.bg_op_slider.setValue(55)
                    dlg.x_slider.setValue(45)
                    dlg.y_slider.setValue(180)
                    dlg.el_op_slider.setValue(80)
                    QApplication.processEvents()

                    self.assertEqual(config.get("ocr_window_font_size"), 24)
                    self.assertEqual(config.get("ocr_window_bg_opacity"), 55)
                    self.assertEqual(config.get("ocr_window_x_offset"), 45)
                    self.assertEqual(config.get("ocr_window_y_offset"), 180)
                    self.assertEqual(config.get("ocr_window_elements_opacity"), 80)
                    self.assertEqual(config.get("overlay_font_size"), 18)
                    self.assertEqual(win.fallback_window._bg_paint_color.name().lower(), prev_fb_bg)
                    self.assertTrue(win.ocr_window.isVisible())
                    self.assertIn("font-size: 24px", win.ocr_window.input_edit.styleSheet())

                    # Dragging ocr_window updates dialog X/Y sliders live
                    win.ocr_window.position_changed.emit(-75, 220)
                    self.assertEqual(dlg.x_slider.value(), -75)
                    self.assertEqual(dlg.y_slider.value(), 220)

                    # Reset defaults restores ocr_window_* defaults cleanly
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                        dlg._on_reset_defaults()
                    self.assertEqual(config.get("ocr_window_font_size"), 18)
                    self.assertEqual(config.get("ocr_window_bg_opacity"), 78)
                    self.assertEqual(config.get("ocr_window_x_offset"), 0)
                    self.assertEqual(config.get("ocr_window_y_offset"), 140)
                    self.assertEqual(config.get("ocr_window_elements_opacity"), 30)
                    self.assertEqual(dlg.font_slider.value(), 18)
                    self.assertEqual(dlg.y_slider.value(), 140)
                    self.assertEqual(dlg.el_op_slider.value(), 30)

                    # Preview resets _prev_hwnd so closing preview never steals focus
                    win.ocr_window._prev_hwnd = 987654
                    win.ocr_window.show_ocr_preview()
                    self.assertEqual(win.ocr_window._prev_hwnd, 0)

                    # _sync_ocr_action_btn_size never shrinks delete button below its own sizeHint
                    win._sync_ocr_action_btn_size()
                    self.assertGreaterEqual(
                        win.ocr_action_btn.width(),
                        win.ocr_action_btn.sizeHint().width(),
                    )

                    # _ocr_tab_hk_widgets are enabled when OCR is installed and disabled when not
                    for w in win._ocr_tab_hk_widgets:
                        self.assertTrue(w.isEnabled())
                    with patch("core.ocr_engine.is_ocr_installed", return_value=False):
                        win._refresh_ocr_ui_state()
                    for w in win._ocr_tab_hk_widgets:
                        self.assertFalse(w.isEnabled())
                    with patch("core.ocr_engine.is_ocr_installed", return_value=True):
                        win._refresh_ocr_ui_state()
                    for w in win._ocr_tab_hk_widgets:
                        self.assertTrue(w.isEnabled())
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig


class ShareXSyncedOcrLogicTests(unittest.TestCase):
    def test_split_slices_by_compound_separators_preserves_hyphenated_mixed_words(self) -> None:
        txt = "Minecraft-сервер Google/поиск"
        slices = OcrEngine._split_slices_by_compound_separators(txt, [(0, 16), (17, 29)])
        self.assertEqual([txt[s:e] for s, e in slices], ["Minecraft", "сервер", "Google", "поиск"])

    def test_repair_standalone_cyrillic_connectors_on_ukrainian_page(self) -> None:
        self.assertEqual(
            repair_standalone_cyrillic_connectors("VladiSLAVE  i Sygest - Sub", page_has_ukrainian=True),
            "VladiSLAVE  і Sygest - Sub",
        )
        self.assertEqual(
            repair_standalone_cyrillic_connectors("VladiSLAVE  i Sygest - Sub", page_has_ukrainian=False),
            "VladiSLAVE  i Sygest - Sub",
        )
        # Do not touch lowercase code variables even on Ukrainian pages
        self.assertEqual(
            repair_standalone_cyrillic_connectors("for i in range(10)", page_has_ukrainian=True),
            "for i in range(10)",
        )

    def test_looks_like_latinized_cyrillic_detects_uppercase_il_clusters(self) -> None:
        self.assertTrue(_looks_like_latinized_cyrillic("CIllA"))
        self.assertTrue(_looks_like_latinized_cyrillic("CIlA"))
        self.assertFalse(_looks_like_latinized_cyrillic("Ill"))
        self.assertFalse(_looks_like_latinized_cyrillic("Illinois"))

    def test_sort_boxes_reading_order_respects_shared_tilt_angle(self) -> None:
        # +20 deg tilted lines: the long top line's AABB MidY sits lower than the short second line's MidY
        boxes = [
            OcrLineBox(x1=20, y1=120, x2=110, y2=165, text="class.", conf=0.95, line_h=28, angle_deg=20.0),
            OcrLineBox(x1=30, y1=50, x2=620, y2=260, text="It's already afternoon. You've been skipping", conf=0.96, line_h=28, angle_deg=20.0),
        ]
        rows = sort_boxes_reading_order(boxes)
        self.assertEqual([[b.text for b in r] for r in rows], [["It's already afternoon. You've been skipping"], ["class."]])

    def test_join_ocr_lines_does_not_split_lowercase_continuation_paragraph(self) -> None:
        boxes = [
            OcrLineBox(x1=15, y1=15, x2=315, y2=45, text="ROOTWIN MC", conf=0.98, line_h=30),
            OcrLineBox(x1=13, y1=68, x2=642, y2=87, text="Minecraft-сервер ROOTWIN с экономикой и", conf=0.96, line_h=18),
            OcrLineBox(x1=14, y1=98, x2=297, y2=112, text="отдельным игровым сообществом.", conf=0.96, line_h=14),
        ]
        joined = join_ocr_lines(boxes, separate_paragraphs=True)
        self.assertEqual(
            joined,
            "ROOTWIN MC\n\nMinecraft-сервер ROOTWIN с экономикой и\nотдельным игровым сообществом.",
        )

    def test_recover_dropped_punctuation_spaces_restores_spaces_on_blank_gaps(self) -> None:
        # Build a 20x120 white crop with two dark glyph blocks separated by an 8px blank gap
        crop = np.full((20, 120, 3), 255, dtype=np.uint8)
        crop[4:16, 10:40] = 20  # "млн"
        crop[4:16, 48:70] = 20  # "3"
        # "млн3" with spans covering x=10..40 and x=48..70 (active_steps=120)
        det = ("млн3", 0.95, [(10, 20), (20, 30), (30, 40), (48, 70)], 120.0)
        by_line: dict[int, list[tuple[int, int, str]]] = {}
        OcrEngine._recover_dropped_punctuation_spaces(0, crop, det, 255.0, 235.0, by_line)
        self.assertEqual(OcrEngine._apply_replacements("млн3", by_line.get(0, [])), "млн 3")

        # Tightly adjacent "MP4" (only 1px gap) must NOT get a space inserted
        crop_tight = np.full((20, 80, 3), 255, dtype=np.uint8)
        crop_tight[4:16, 10:30] = 20
        crop_tight[4:16, 31:45] = 20
        det_tight = ("MP4", 0.95, [(10, 20), (20, 30), (31, 45)], 80.0)
        by_line_tight: dict[int, list[tuple[int, int, str]]] = {}
        OcrEngine._recover_dropped_punctuation_spaces(0, crop_tight, det_tight, 255.0, 235.0, by_line_tight)
        self.assertEqual(by_line_tight, {})

    def test_try_find_isolated_gap_ink_bounds_preserves_cursive_touching_boundary(self) -> None:
        # 24px tall white crop where gap starts at x=20 and cursive word touches x=20..42, then space, then word at 48..70
        crop = np.full((24, 90, 3), 255, dtype=np.uint8)
        crop[4:20, 18:42] = 15  # '(' touching cursive Arabic word
        crop[4:20, 48:68] = 15  # second Arabic word
        bounds = OcrEngine._try_find_isolated_gap_ink_bounds(crop, 20, 74, 255.0, 240.0)
        self.assertIsNotNone(bounds)
        assert bounds is not None
        # Must not skip all the way past x=42 and truncate the first word
        self.assertLessEqual(bounds[0], 24)
        self.assertGreaterEqual(bounds[1], 66)

    def test_apply_replacements_skips_overlapping_spans_without_corrupting_text(self) -> None:
        # Overlapping insertion (7, 7, " ") inside (5, 10, "ABC") must not shift/eat characters
        self.assertEqual(
            OcrEngine._apply_replacements("0123456789xyz", [(5, 10, "ABC"), (7, 7, " ")]),
            "01234ABCxyz",
        )
        # Non-overlapping replacements still apply cleanly
        self.assertEqual(
            OcrEngine._apply_replacements("hello world", [(0, 5, "hi"), (6, 11, "there")]),
            "hi there",
        )

    def test_explicit_lang_mode_preserves_angle_deg_for_tilted_reading_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in ("ppocrv5_mobile_det.onnx", "latin_rec.onnx", "latin_dict.txt"):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((320, 700, 3), dtype=np.uint8)
            boxes = [
                _DetectedBox((20, 120, 110, 165), angle_deg=20.0, is_rotated=False, layout_box=(20, 120, 110, 165), layout_h=28),
                _DetectedBox((30, 50, 620, 260), angle_deg=20.0, is_rotated=False, layout_box=(30, 50, 620, 260), layout_h=28),
            ]

            def fake_detailed(_crops_in, _pack: str):
                return [
                    ("class.", 0.95, [(0, 1)] * 6, 6.0),
                    ("It's already afternoon.", 0.96, [(0, 1)] * 23, 23.0),
                ]

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=boxes),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="latin")

            self.assertEqual(out_text, "It's already afternoon.\nclass.")

    def test_rejected_cjk_flip_does_not_mutate_crop_for_subsequent_packs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            for fname in (
                "ppocrv5_mobile_det.onnx",
                "eslav_rec.onnx",
                "eslav_dict.txt",
                "cjk_rec.onnx",
                "cjk_dict.txt",
                "greek_rec.onnx",
                "greek_dict.txt",
            ):
                (mdir / fname).write_bytes(b"stub")

            eng = OcrEngine(models_dir=mdir)
            img = np.zeros((100, 200, 3), dtype=np.uint8)
            # Distinctive marker pixel at top-left (0, 0) = 200, bottom-right = 10
            orig_crop = np.full((24, 80, 3), 10, dtype=np.uint8)
            orig_crop[0, 0] = 200
            box = _DetectedBox((10, 10, 90, 34), crop=orig_crop, angle_deg=70.0, is_rotated=True, layout_box=(10, 10, 90, 34), layout_h=24)

            seen_greek_top_left: list[int] = []

            def fake_detailed(crops_in, pack: str):
                if pack == "eslav":
                    return [("a b c", 0.70, [(0, 1)] * 5, 5.0)]
                if pack == "cjk":
                    # Normal crop gives low conf; flipped crop gives collapsed-space text (which gets rejected)
                    if int(crops_in[0][0, 0, 0]) == 200:
                        return [("x", 0.40, [(0, 1)], 1.0)]
                    return [("abc", 0.75, [(0, 1)] * 3, 3.0)]
                if pack == "greek":
                    seen_greek_top_left.append(int(crops_in[0][0, 0, 0]))
                    return [("αβγ", 0.92, [(0, 1)] * 3, 3.0)]
                return []

            with (
                patch.object(eng, "_detect_boxes_on_padded", return_value=[box]),
                patch.object(eng, "_recognize_crops_detailed", side_effect=fake_detailed),
            ):
                out_text, _ms = eng.recognize_bgr(img, lang_mode="auto")

            self.assertEqual(seen_greek_top_left, [200])
            self.assertEqual(out_text, "αβγ")


if __name__ == "__main__":
    unittest.main()
