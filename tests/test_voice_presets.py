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
    save_new_voice_preset,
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

        p1 = save_new_voice_preset("Весела Дженні")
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
        config._data["voice_presets"] = [
            {"id": "vp1", "name": "Test Preset", "engine": "piper", "voice": "piper_en_amy", "dsp": {}, "engine_opts": {}}
        ]
        win = MainWindow()
        try:
            self.assertTrue(hasattr(win, "vp_expand_btn"))
            self.assertFalse(win.vp_expand_btn.isChecked())
            self.assertFalse(win.vp_body.isVisible())
            self.assertGreaterEqual(win.vp_combo.count(), 2)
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

        p_styled = save_new_voice_preset("Styled")
        # Simulate legacy/fresh Azure item without explicit style/pitch keys
        config._data["online_items"] = [{"id": "az1", "provider": "azure", "api_key": "k"}]
        p_plain = save_new_voice_preset("Plain")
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


if __name__ == "__main__":
    unittest.main()
