import copy
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
from core.tts_manager import split_into_sentences_punct, tts_manager
from core.voice_presets import (
    apply_voice_preset,
    delete_voice_preset,
    list_voice_presets,
    rename_voice_preset,
    reorder_voice_presets,
    save_new_voice_preset,
    set_voice_preset_hotkey,
    update_voice_preset_from_current,
)


class VoicePresetsAndQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self) -> None:
        self._orig_data = copy.deepcopy(config._data)
        self._save_patch = patch.object(config, "save", return_value=None)
        self._save_patch.start()
        while not tts_manager._queue.empty():
            try:
                tts_manager._queue.get_nowait()
                tts_manager._queue.task_done()
            except Exception:
                break

    def tearDown(self) -> None:
        while not tts_manager._queue.empty():
            try:
                tts_manager._queue.get_nowait()
                tts_manager._queue.task_done()
            except Exception:
                break
        self._save_patch.stop()
        config._data = self._orig_data

    def test_smart_long_text_split_without_periods_and_tag_safety(self) -> None:
        words = ["слово"] * 90 + ["[whisper]", "тихо"] + ["слово"] * 50
        long_text = " ".join(words)
        chunks = split_into_sentences_punct(long_text, min_len=25, max_len=200)
        self.assertGreater(len(chunks), 2)
        for ch in chunks:
            self.assertLessEqual(len(ch), 240)
            self.assertEqual(ch.count("["), ch.count("]"))

    def test_speak_captures_queue_snapshot_isolated_from_later_changes(self) -> None:
        tts_manager.clear_audio_cache()
        config._data["app_language"] = "uk"
        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_uk_lada"
        config._data["fallback_engine"] = ""
        config._data["fallback_voice"] = ""
        config._data["engine_dsp_settings"] = {"piper": {"volume": 125, "enabled": True}}
        config._data["word_replacements"] = [{"source": "brb", "target": "зараз буду", "whole_word": True, "enabled": True}]
        config._data["word_replacements_enabled"] = True

        with patch.object(tts_manager._queue, "put") as mock_put:
            tts_manager.speak("Я brb", save_history=False)

        mock_put.assert_called_once()
        payload = mock_put.call_args[0][0]
        self.assertEqual(len(payload), 11)
        snap = payload[10]
        self.assertEqual(snap["engine"], "piper")
        self.assertEqual(snap["voice"], "piper_uk_lada")
        self.assertEqual(snap["dsp"]["volume"], 125)

        # Now user changes active engine/voice/DSP before queue executes the earlier item
        config._data["active_engine"] = "silero"
        config._data["active_voice"] = "silero_ua_tetiana"
        config._data["engine_dsp_settings"] = {"piper": {"volume": 40, "enabled": False}}
        config._data["word_replacements"] = []

        captured = {}
        fake_engines = [
            {"id": "piper", "title": "Piper", "voices": [{"id": "piper_uk_lada", "name": "Lada"}]},
            {"id": "silero", "title": "Silero", "voices": [{"id": "silero_ua_tetiana", "name": "Tetiana"}]},
        ]

        def _fake_dispatch(eng_id, voice_id, text, speed, item_override=None):
            captured["eng"] = eng_id
            captured["voice"] = voice_id
            captured["text"] = text
            return np.zeros(100, dtype=np.float32), 22050

        with (
            patch.object(tts_manager, "get_available_active_engines", return_value=fake_engines),
            patch.object(tts_manager, "_synthesize_dispatch", side_effect=_fake_dispatch),
            patch("core.tts_manager.apply_engine_dsp", side_effect=lambda s, sr, e, v, d=None: (captured.setdefault("dsp", d) and (s, sr)) or (s, sr)),
        ):
            tts_manager._synthesize_with_fallback("Я brb", snapshot=snap)

        self.assertEqual(captured["eng"], "piper")
        self.assertEqual(captured["voice"], "piper_uk_lada")
        self.assertIn("зараз буду", captured["text"])
        self.assertEqual(captured["dsp"]["volume"], 125)
        tts_manager.clear_audio_cache()

    def test_voice_preset_crud_and_apply_with_online_style(self) -> None:
        config._data["online_items"] = [
            {"id": "az1", "provider": "azure", "api_key": "k", "region": "eastus", "style": "cheerful", "style_degree": 1.4}
        ]
        config._data["active_engine"] = "online:az1"
        config._data["active_voice"] = "en-US-JennyNeural"
        config._data["engine_dsp_settings"] = {"online:az1": {"volume": 135, "enabled": True}}

        p1 = save_new_voice_preset("Весела Дженні", apply_to_all=False)
        self.assertIsNotNone(p1)
        pid = p1["id"]

        # Switch away and modify DSP / Azure style
        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_en_amy"
        config._data["engine_dsp_settings"]["online:az1"]["volume"] = 80
        config._data["online_items"][0]["style"] = "sad"

        avail = [
            {"id": "online:az1", "title": "Microsoft Azure TTS API", "voices": [{"id": "en-US-JennyNeural", "name": "Jenny"}]},
            {"id": "piper", "title": "Piper", "voices": [{"id": "piper_en_amy", "name": "Amy"}]},
        ]
        ok, applied, reason = apply_voice_preset(pid, available_engines=avail)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "ok")
        self.assertEqual(config.get("active_engine"), "online:az1")
        self.assertEqual(config.get("active_voice"), "en-US-JennyNeural")
        self.assertEqual(config.get("online_items")[0]["style"], "cheerful")
        self.assertEqual(config.get("engine_dsp_settings")["online:az1"]["volume"], 135)

        self.assertTrue(rename_voice_preset(pid, "Оновлена Дженні"))
        config._data["engine_dsp_settings"]["online:az1"]["volume"] = 110
        upd = update_voice_preset_from_current(pid)
        self.assertEqual(upd["dsp"]["volume"], 110)

        self.assertTrue(delete_voice_preset(pid))
        self.assertEqual(list_voice_presets(), [])

    def test_main_window_voice_presets_card_is_collapsed_by_default(self) -> None:
        from ui.main_window import MainWindow

        config._data["app_language"] = "en"
        config._data["ui_language"] = "uk"
        config._data["active_engine"] = "online:edge"
        config._data["active_voice"] = "en-US-JennyNeural"
        config._data["fallback_engine"] = "online:edge"
        config._data["fallback_voice"] = "en-US-GuyNeural"
        config._data["voice_presets"] = [
            {"id": "vp1", "name": "Test Preset", "hotkey": "Alt+F9", "engine": "piper", "voice": "piper_en_amy", "dsp": {}, "engine_opts": {}}
        ]
        win = MainWindow()
        try:
            self.assertTrue(hasattr(win, "vp_expand_btn"))
            self.assertFalse(win.vp_expand_btn.isChecked())
            self.assertFalse(win.vp_body.isVisible())
            self.assertNotIn("🎚", win.vp_expand_btn.text())
            self.assertNotIn("➕", win.vp_save_new_btn.text())
            self.assertEqual(win.vp_list.count(), 1)

            # Verify Voice Presets card sits directly below Primary DSP and ABOVE Fallback DSP
            parent_lay = win.vp_card.parentWidget().layout()
            assert parent_lay is not None
            idx_primary = parent_lay.indexOf(win.primary_dsp_layout)
            idx_vp = parent_lay.indexOf(win.vp_card)
            idx_fallback = parent_lay.indexOf(win.fallback_dsp_layout)
            self.assertGreaterEqual(idx_primary, 0)
            self.assertEqual(idx_vp, idx_primary + 1)
            self.assertEqual(idx_fallback, idx_vp + 1)
        finally:
            win.close()
            win.deleteLater()
            QApplication.processEvents()

    def test_voice_preset_hotkey_reorder_and_global_hook_trigger(self) -> None:
        import ctypes
        from core.win_api import KBDLLHOOKSTRUCT, KeyboardHookManager, WM_KEYDOWN, WM_KEYUP

        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_en_amy"
        p1 = save_new_voice_preset("Перший", hotkey="Alt+F9")
        p2 = save_new_voice_preset("Другий", hotkey="")
        assert p1 is not None and p2 is not None
        self.assertTrue(set_voice_preset_hotkey(p2["id"], "Ctrl+Shift+F10"))

        # Overwrite preserves hotkey
        upd = update_voice_preset_from_current(p1["id"])
        assert upd is not None
        self.assertEqual(upd["hotkey"], "Alt+F9")

        # Reordering works and persists
        self.assertTrue(reorder_voice_presets([p2["id"], p1["id"]]))
        self.assertEqual([p["id"] for p in list_voice_presets()], [p2["id"], p1["id"]])

        # KeyboardHookManager triggers voice_preset_triggered on Alt+F9 and ignores key-repeat
        mgr = KeyboardHookManager()
        mgr.update_from_config(config._data)
        fired: list[str] = []
        mgr.voice_preset_triggered.connect(fired.append)

        def _fake_next(_h, _n, _w, _l):
            return 0

        def _fire(vk_code: int, wparam: int, mods_set: set[str]) -> None:
            kb = KBDLLHOOKSTRUCT()
            kb.vkCode = vk_code
            kb.scanCode = 0
            with (
                patch.object(mgr, "_get_pressed_modifiers", return_value=set(mods_set)),
                patch("core.win_api.user32.CallNextHookEx", side_effect=_fake_next),
            ):
                mgr._low_level_keyboard_proc(0, wparam, ctypes.addressof(kb))

        VK_F9 = 0x78
        _fire(VK_F9, WM_KEYDOWN, {"alt"})
        _fire(VK_F9, WM_KEYDOWN, {"alt"})  # OS key-repeat must be ignored
        _fire(VK_F9, WM_KEYUP, {"alt"})
        self.assertEqual(fired, [p1["id"]])

    def test_smooth_drag_reorder_list_scroll_delta_outside_and_inside(self) -> None:
        from ui.dialogs import SmoothDragReorderListWidget

        fn = SmoothDragReorderListWidget._compute_drag_scroll_delta
        # Center dead-zone: no scroll
        self.assertEqual(fn(120, 240), 0)
        # Near top edge inside viewport: gentle upward scroll
        up_edge = fn(10, 240)
        self.assertLess(up_edge, 0)
        self.assertGreaterEqual(up_edge, -4)
        # Dragged ABOVE list (negative local_y): moderate capped upward scroll
        up_out = fn(-80, 240)
        self.assertLessEqual(up_out, -4)
        self.assertGreaterEqual(up_out, -6)
        # Near bottom edge inside viewport: gentle downward scroll
        dn_edge = fn(230, 240)
        self.assertGreater(dn_edge, 0)
        self.assertLessEqual(dn_edge, 4)
        # Dragged BELOW list (local_y > vp_height): moderate capped downward scroll
        dn_out = fn(350, 240)
        self.assertGreaterEqual(dn_out, 4)
        self.assertLessEqual(dn_out, 6)

    def test_confirm_external_url_remember_choice(self) -> None:
        from ui.dialogs.common import confirm_external_url

        # Already remembered -> skips dialog immediately
        config._data["skip_external_url_confirm"] = True
        with patch("ui.dialogs.common.QMessageBox") as mock_mb:
            self.assertTrue(confirm_external_url(None, "https://example.com"))
            mock_mb.assert_not_called()

        # Unchecked -> asks, does not flip preference
        config._data["skip_external_url_confirm"] = False
        created_btns = []
        created_chk = []

        class _FakeMsgBox:
            class Icon:
                Question = 4

            class ButtonRole:
                AcceptRole = 0
                RejectRole = 1

            def __init__(self, _parent=None):
                self._chk = None
                self._clicked = None

            def setWindowTitle(self, _t): ...
            def setIcon(self, _i): ...
            def setText(self, _t): ...
            def setStyleSheet(self, _s): ...
            def setCheckBox(self, chk):
                self._chk = chk
                created_chk.append(chk)

            def addButton(self, text, role):
                btn = (text, role)
                created_btns.append(btn)
                return btn

            def setDefaultButton(self, _btn): ...

            def exec(self):
                if self._chk is not None:
                    self._chk.setChecked(True)
                self._clicked = created_btns[-2]  # open_btn (AcceptRole)

            def clickedButton(self):
                return self._clicked

        with patch("ui.dialogs.common.QMessageBox", _FakeMsgBox):
            self.assertTrue(confirm_external_url(None, "https://example.com"))
        self.assertTrue(config.get("skip_external_url_confirm"))
        self.assertTrue(bool(created_chk))

    def test_voice_preset_edit_dialog_updates_name_and_dsp_and_syncs_active(self) -> None:
        from core.voice_presets import update_voice_preset_details
        from ui.dialogs import VoicePresetEditDialog

        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_en_amy"
        config._data["engine_dsp_settings"] = {"piper": {"volume": 100, "enabled": False, "pitch_enabled": False, "pitch_steps": 0.0}}
        p = save_new_voice_preset("Мій голос", hotkey="Alt+F8")
        assert p is not None
        pid = p["id"]

        dlg = VoicePresetEditDialog(p, engine_title="Piper", parent=None)
        try:
            self.assertEqual(dlg.name_edit.text(), "Мій голос")
            self.assertEqual(dlg.sl_volume.value(), 100)
            dlg.name_edit.setText("Ніжний голос")
            dlg.sl_volume.setValue(130)
            dlg.chk_pitch.setChecked(True)
            dlg.sl_pitch.setValue(25)  # +2.5 st
            res = dlg.get_result()
        finally:
            dlg.close()
            dlg.deleteLater()

        self.assertEqual(res["name"], "Ніжний голос")
        self.assertEqual(res["hotkey"], "Alt+F8")
        self.assertEqual(res["dsp"]["volume"], 130)
        self.assertTrue(res["dsp"]["pitch_enabled"])
        self.assertAlmostEqual(res["dsp"]["pitch_steps"], 2.5, places=1)
        self.assertTrue(res["dsp"]["enabled"])

        self.assertTrue(update_voice_preset_details(pid, name=res["name"], hotkey=res["hotkey"], dsp=res["dsp"]))
        saved = next(x for x in list_voice_presets() if x["id"] == pid)
        self.assertEqual(saved["name"], "Ніжний голос")
        self.assertEqual(saved["dsp"]["volume"], 130)
        # Since preset is active, active engine DSP is synced too
        self.assertEqual(config.get("engine_dsp_settings")["piper"]["volume"], 130)
        self.assertAlmostEqual(config.get("engine_dsp_settings")["piper"]["pitch_steps"], 2.5, places=1)

    def test_apply_voice_preset_preserves_scroll_position_without_jumping_to_top(self) -> None:
        import time
        from PySide6.QtWidgets import QPushButton
        from ui.main_window import MainWindow

        config._data["app_language"] = "en"
        config._data["ui_language"] = "uk"
        config._data["first_run_lang_checked"] = True
        config._data["first_run_help_shown"] = True
        config._data["language_confirmed"] = True
        config._data["auto_check_updates"] = False
        config._data["active_engine"] = "online:edge"
        config._data["active_voice"] = "en-US-JennyNeural"
        config._data["fallback_engine"] = "online:edge"
        config._data["fallback_voice"] = "en-US-GuyNeural"
        config._data["voice_presets"] = [
            {"id": "vp1", "name": "Preset 1", "hotkey": "", "engine": "online:edge", "voice": "en-US-JennyNeural", "dsp": {"volume": 100}, "engine_opts": {}},
            {"id": "vp2", "name": "Preset 2", "hotkey": "", "engine": "online:edge", "voice": "en-US-GuyNeural", "dsp": {"volume": 120}, "engine_opts": {}},
        ]
        fake_avail = [
            {
                "id": "online:edge",
                "title": "Microsoft Edge-TTS",
                "voices": [
                    {"id": "en-US-JennyNeural", "name": "Jenny"},
                    {"id": "en-US-GuyNeural", "name": "Guy"},
                ],
            }
        ]
        with (
            patch.object(tts_manager, "schedule_smart_warmup"),
            patch.object(tts_manager, "get_available_active_engines", return_value=fake_avail),
            patch("ui.main_window.QMessageBox.warning"),
        ):
            win = MainWindow()
            try:
                win.resize(900, 520)
                win.show()
                if hasattr(win, "tts_tabs"):
                    win.tts_tabs.setCurrentWidget(win._active_tts_scroll)
                QApplication.processEvents()
                win.vp_expand_btn.setChecked(True)
                for _ in range(5):
                    QApplication.processEvents()
                    time.sleep(0.01)
                sb = win._active_tts_scroll.verticalScrollBar()
                self.assertGreater(sb.maximum(), 50)
                sb.setValue(sb.maximum())
                QApplication.processEvents()
                before = sb.value()
                self.assertGreater(before, 50)

                row_w = win.vp_list.itemWidget(win.vp_list.item(1))
                assert row_w is not None
                apply_btn = [b for b in row_w.findChildren(QPushButton) if b.text() == "✓"][0]
                apply_btn.click()
                for _ in range(10):
                    QApplication.processEvents()
                    time.sleep(0.01)

                after = sb.value()
                self.assertGreater(after, 50)
                self.assertAlmostEqual(after, before, delta=15)
                self.assertEqual(config.get("active_voice_preset_id"), "vp2")
            finally:
                win.close()
                win.deleteLater()
                QApplication.processEvents()

    def test_queue_snapshot_preserves_azure_across_app_language_switch(self) -> None:
        tts_manager.clear_audio_cache()
        config._data["app_language"] = "en"
        config._data["online_items"] = [
            {"id": "az_snap", "provider": "azure", "api_key": "k", "region": "eastus", "style": "excited", "style_degree": 1.3}
        ]
        config._data["active_engine"] = "online:az_snap"
        config._data["active_voice"] = "en-US-JennyNeural"
        config._data["fallback_engine"] = ""
        config._data["fallback_voice"] = ""

        snap = tts_manager._capture_queue_snapshot()
        # Switch sidebar language to Ukrainian (where Azure is hidden) before worker synthesizes
        config._data["app_language"] = "uk"
        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_ua_tetiana"

        captured: dict = {}

        def _fake_dispatch(eng_id, voice_id, text, speed, item_override=None):
            captured["eng"] = eng_id
            captured["voice"] = voice_id
            captured["item"] = item_override
            return np.zeros(100, dtype=np.float32), 24000

        with (
            patch.object(tts_manager, "_synthesize_dispatch", side_effect=_fake_dispatch),
            patch("core.tts_manager.apply_engine_dsp", side_effect=lambda s, sr, *a, **k: (s, sr)),
        ):
            tts_manager._synthesize_with_fallback("Hello!", snapshot=snap)

        self.assertEqual(captured["eng"], "online:az_snap")
        self.assertEqual(captured["voice"], "en-US-JennyNeural")
        self.assertEqual(captured["item"]["style"], "excited")
        tts_manager.clear_audio_cache()

    def test_voice_preset_resets_azure_style_to_defaults_and_generates_unique_ids(self) -> None:
        config._data["online_items"] = [
            {"id": "az1", "provider": "azure", "api_key": "k", "region": "eastus", "style": "cheerful", "style_degree": 1.5, "pitch_pct": 8}
        ]
        config._data["active_engine"] = "online:az1"
        config._data["active_voice"] = "en-US-JennyNeural"

        p_styled = save_new_voice_preset("Styled", apply_to_all=False)
        # Simulate legacy/fresh Azure item without explicit style/pitch keys
        config._data["online_items"] = [{"id": "az1", "provider": "azure", "api_key": "k"}]
        p_plain = save_new_voice_preset("Plain", apply_to_all=False)
        self.assertIsNotNone(p_styled)
        self.assertIsNotNone(p_plain)
        assert p_styled is not None and p_plain is not None
        self.assertNotEqual(p_styled["id"], p_plain["id"])

        avail = [{"id": "online:az1", "title": "Microsoft Azure TTS API", "voices": [{"id": "en-US-JennyNeural", "name": "Jenny"}]}]
        ok1, _, _ = apply_voice_preset(p_styled["id"], available_engines=avail)
        self.assertTrue(ok1)
        self.assertEqual(config.get("online_items")[0]["style"], "cheerful")
        self.assertEqual(config.get("online_items")[0]["pitch_pct"], 8)

        ok2, _, _ = apply_voice_preset(p_plain["id"], available_engines=avail)
        self.assertTrue(ok2)
        self.assertEqual(config.get("online_items")[0]["style"], "")
        self.assertEqual(config.get("online_items")[0]["style_degree"], 1.0)
        self.assertEqual(config.get("online_items")[0]["role"], "")
        self.assertEqual(config.get("online_items")[0]["pitch_pct"], 0)

    def test_voice_preset_apply_to_all_default_and_edit_dialog_target_visibility(self) -> None:
        from core.voice_presets import update_voice_preset_details
        from ui.dialogs.voice_tools import VoicePresetEditDialog

        config._data["active_engine"] = "online:edge"
        config._data["active_voice"] = "en-US-JennyNeural"
        config._data["engine_dsp_settings"] = {"online:edge": {"volume": 140, "enabled": True, "pitch_enabled": True, "pitch_steps": 2.5}}

        # За замовчуванням apply_to_all == False
        p_def = save_new_voice_preset("Конкретний")
        assert p_def is not None
        self.assertFalse(p_def["apply_to_all"])

        # Явно створений із apply_to_all=True НЕ змінює рушій/голос, а застосовує DSP до поточного
        p = save_new_voice_preset("Рація", apply_to_all=True)
        assert p is not None
        self.assertTrue(p["apply_to_all"])

        # Перемикаємось на інший TTS і голос -> застосування пресету НЕ змінює рушій/голос, а застосовує DSP до поточного
        config._data["active_engine"] = "piper"
        config._data["active_voice"] = "piper_en_amy"
        config._data["engine_dsp_settings"]["piper"] = {"volume": 100, "enabled": False}

        ok, _, reason = apply_voice_preset(p["id"], available_engines=[])
        self.assertTrue(ok, reason)
        self.assertEqual(config.get("active_engine"), "piper")
        self.assertEqual(config.get("active_voice"), "piper_en_amy")
        self.assertEqual(config.get("engine_dsp_settings")["piper"]["volume"], 140)
        self.assertEqual(config.get("engine_dsp_settings")["piper"]["pitch_steps"], 2.5)

        # Вікно редагування: коли apply_to_all=True — поля рушія/голосу приховані; при знятті галочки — з'являються
        avail = [
            {"id": "piper", "title": "Piper TTS", "voices": [{"id": "piper_en_amy", "name": "Amy"}, {"id": "piper_en_ryan", "name": "Ryan"}]},
            {"id": "online:edge", "title": "Edge TTS", "voices": [{"id": "en-US-JennyNeural", "name": "Jenny"}]},
        ]
        dlg = VoicePresetEditDialog(p, available_engines=avail)
        try:
            self.assertTrue(dlg.chk_apply_to_all.isChecked())
            self.assertTrue(dlg.target_box.isHidden())

            dlg.chk_apply_to_all.setChecked(False)
            self.assertFalse(dlg.target_box.isHidden())

            # Обираємо Piper -> Ryan
            idx_piper = dlg.engine_combo.findData("piper")
            self.assertGreaterEqual(idx_piper, 0)
            dlg.engine_combo.setCurrentIndex(idx_piper)
            idx_ryan = dlg.voice_combo.findData("piper_en_ryan")
            self.assertGreaterEqual(idx_ryan, 0)
            dlg.voice_combo.setCurrentIndex(idx_ryan)

            res = dlg.get_result()
            self.assertFalse(res["apply_to_all"])
            self.assertEqual(res["engine"], "piper")
            self.assertEqual(res["voice"], "piper_en_ryan")
        finally:
            dlg.close()
            dlg.deleteLater()

        # Збереження деталей із apply_to_all=False і новим рушієм/голосом працює
        self.assertTrue(
            update_voice_preset_details(
                p["id"],
                apply_to_all=False,
                engine="piper",
                voice="piper_en_ryan",
            )
        )
        config._data["active_engine"] = "online:edge"
        config._data["active_voice"] = "en-US-JennyNeural"
        ok2, _, reason2 = apply_voice_preset(p["id"], available_engines=avail)
        self.assertTrue(ok2, reason2)
        self.assertEqual(config.get("active_engine"), "piper")
        self.assertEqual(config.get("active_voice"), "piper_en_ryan")


if __name__ == "__main__":
    unittest.main()
