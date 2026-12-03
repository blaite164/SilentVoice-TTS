import copy
import io
import sys
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf
from PySide6.QtWidgets import QApplication

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
from core.tts.specs import ONLINE_PROVIDERS, is_azure_supported_for_lang
from core.tts_manager import tts_manager


def _make_wav_bytes(freq: float = 220.0, sr: int = 24000) -> bytes:
    t = np.linspace(0.0, 0.05, int(sr * 0.05), endpoint=False, dtype=np.float32)
    samples = 0.2 * np.sin(2.0 * np.pi * freq * t)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class AzureTtsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self) -> None:
        self._orig_data = copy.deepcopy(config._data)
        self._save_patch = patch.object(config, "save", return_value=None)
        self._save_patch.start()

    def tearDown(self) -> None:
        self._save_patch.stop()
        config._data = self._orig_data

    def test_azure_language_filter_only_shows_styled_languages(self) -> None:
        for unsupported in ("uk", "ru", "pl", "uk-UA", "ru-RU", "pl-PL"):
            self.assertFalse(is_azure_supported_for_lang(unsupported), unsupported)
        for supported in ("en", "en-US", "de", "es", "fr", "it", "pt", "ja", "ko", "zh", "hi"):
            self.assertTrue(is_azure_supported_for_lang(supported), supported)

        config._data["online_items"] = [{"id": "az_test", "provider": "azure", "api_key": "testkey", "region": "eastus"}]
        config._data["app_language"] = "uk"
        avail_uk = tts_manager.get_available_active_engines()
        self.assertFalse(any(e["id"] == "online:az_test" for e in avail_uk))

        config._data["app_language"] = "ru"
        avail_ru = tts_manager.get_available_active_engines()
        self.assertFalse(any(e["id"] == "online:az_test" for e in avail_ru))

        config._data["app_language"] = "en"
        avail_en = tts_manager.get_available_active_engines()
        az_entry = next((e for e in avail_en if e["id"] == "online:az_test"), None)
        self.assertIsNotNone(az_entry)
        self.assertTrue(any(v["id"] == "en-US-JennyNeural" for v in az_entry["voices"]))

    def test_build_azure_ssml_handles_styles_roles_prosody_and_xml_escape(self) -> None:
        ssml_plain = tts_manager._build_azure_ssml("A & B <tag>", "en-US-JennyNeural", 1.0)
        self.assertNotIn("mstts:express-as", ssml_plain)
        self.assertIn("A &amp; B &lt;tag&gt;", ssml_plain)

        ssml_styled = tts_manager._build_azure_ssml(
            "Hello world",
            "zh-CN-YunxiNeural",
            1.25,
            style="cheerful",
            style_degree=1.5,
            role="Boy",
            pitch_pct=10,
        )
        self.assertIn('xmlns:mstts="https://www.w3.org/2001/mstts"', ssml_styled)
        self.assertIn('xml:lang="zh-CN"', ssml_styled)
        self.assertIn('<mstts:express-as style="cheerful" styledegree="1.50" role="Boy">', ssml_styled)
        self.assertIn('<prosody rate="+25%" pitch="+10%">Hello world</prosody>', ssml_styled)

    def test_fetch_azure_voices_parses_styles_and_prioritizes_styled_voices(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = [
            {
                "ShortName": "uk-UA-PolinaNeural",
                "LocalName": "Поліна",
                "Gender": "Female",
                "Locale": "uk-UA",
                "StyleList": [],
                "RolePlayList": [],
            },
            {
                "ShortName": "en-US-BrandonNeural",
                "LocalName": "Brandon",
                "Gender": "Male",
                "Locale": "en-US",
                "StyleList": [],
                "RolePlayList": [],
            },
            {
                "ShortName": "en-US-JennyNeural",
                "LocalName": "Jenny",
                "Gender": "Female",
                "Locale": "en-US",
                "StyleList": ["cheerful", "sad"],
                "RolePlayList": [],
            },
        ]
        with patch("core.tts_manager.requests.get", return_value=fake_resp) as mock_get:
            voices = tts_manager.fetch_azure_voices("my-key", region="westeurope")

        mock_get.assert_called_once()
        self.assertIn("westeurope.tts.speech.microsoft.com/cognitiveservices/voices/list", mock_get.call_args[0][0])
        ids = [v["id"] for v in voices]
        self.assertNotIn("uk-UA-PolinaNeural", ids)
        self.assertEqual(ids[0], "en-US-JennyNeural")
        self.assertEqual(voices[0]["styles"], ["cheerful", "sad"])

    def test_synth_azure_posts_ssml_and_decodes_wav(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = _make_wav_bytes()

        item = {
            "id": "az1",
            "provider": "azure",
            "api_key": "secret-az-key",
            "region": "GermanyWestCentral",
            "style": "whispering",
            "style_degree": 1.3,
            "role": "",
            "pitch_pct": -5,
        }
        with patch.object(tts_manager._http_session, "post", return_value=fake_resp) as mock_post:
            samples, sr = tts_manager._synth_azure("Hello!", "en-US-AriaNeural", "secret-az-key", 1.1, item)

        self.assertGreater(len(samples), 100)
        self.assertEqual(sr, 24000)
        mock_post.assert_called_once()
        called_url = mock_post.call_args[0][0]
        self.assertEqual(called_url, "https://germanywestcentral.tts.speech.microsoft.com/cognitiveservices/v1")
        body = mock_post.call_args[1]["data"].decode("utf-8")
        self.assertIn('style="whispering"', body)
        self.assertIn('pitch="-5%"', body)

    def test_azure_settings_dialog_and_main_window_language_filtering(self) -> None:
        from ui.dialogs import AzureSettingsDialog
        from ui.main_window import MainWindow

        config._data["app_language"] = "uk"
        config._data["ui_language"] = "uk"
        config._data["voice_gender_filter"] = "both"
        config._data["online_items"] = [
            {
                "id": "az1",
                "provider": "azure",
                "title": ONLINE_PROVIDERS["azure"]["title"],
                "api_key": "k",
                "region": "eastus",
                "style": "",
                "style_degree": 1.0,
                "role": "",
                "pitch_pct": 0,
            }
        ]
        with patch("core.tts_manager.tts_manager.fetch_provider_catalog", return_value={"voices": [], "models": []}):
            win = MainWindow()
        try:
            # On UK, azure is hidden from add combo and cards
            combo_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertNotIn("azure", combo_keys)
            self.assertEqual(win.online_cards_layout.count(), 0)

            # Switch to EN -> Azure card becomes visible, but Settings button stays hidden until connected
            en_idx = win.sidebar_lang_combo.findData("en")
            self.assertGreaterEqual(en_idx, 0)
            win.sidebar_lang_combo.setCurrentIndex(en_idx)
            self.assertEqual(win.online_cards_layout.count(), 1)
            self.assertIn("az1", win._azure_settings_btns)
            self.assertTrue(win._azure_settings_btns["az1"].isHidden())
            config._data["active_engine"] = "online:az1"
            win._sync_active_engine_settings_btn()
            self.assertTrue(win.all_prim_settings_btn.isHidden())

            # Simulate successful API connection -> Settings button appears on card and in active engine bar
            win._on_provider_catalog_fetched(
                "az1",
                {"voices": [dict(ONLINE_PROVIDERS["azure"]["voices"][0])], "models": []},
                "",
                None,
                True,
            )
            self.assertIn("az1", win._azure_settings_btns)
            self.assertFalse(win._azure_settings_btns["az1"].isHidden())
            win._sync_active_engine_settings_btn()
            self.assertFalse(win.all_prim_settings_btn.isHidden())

            # Clearing API key disconnects Azure -> Settings button hides again
            win._on_online_item_key_changed("az1", "")
            self.assertTrue(win._azure_settings_btns["az1"].isHidden())
            self.assertTrue(win.all_prim_settings_btn.isHidden())

            dlg = AzureSettingsDialog("az1", win)
            try:
                j_idx = dlg.voice_combo.findData("en-US-JennyNeural")
                self.assertGreaterEqual(j_idx, 0)
                dlg.voice_combo.setCurrentIndex(j_idx)
                ch_idx = dlg.style_combo.findData("cheerful")
                self.assertGreater(ch_idx, 0)
                dlg.style_combo.setCurrentIndex(ch_idx)
                dlg.degree_slider.setValue(160)
                dlg.pitch_slider.setValue(5)
                dlg._save_and_accept()
            finally:
                dlg.close()
                dlg.deleteLater()

            saved_az = config.get("online_items")[0]
            self.assertEqual(saved_az["style"], "cheerful")
            self.assertAlmostEqual(saved_az["style_degree"], 1.6, places=2)
            self.assertEqual(saved_az["pitch_pct"], 5)
        finally:
            win.close()
            win.deleteLater()
            QApplication.processEvents()

    def test_azure_ssml_strips_control_chars_handles_bad_numbers_and_preserves_style_in_dialog(self) -> None:
        from ui.dialogs import AzureSettingsDialog

        ssml = tts_manager._build_azure_ssml("Hi\x00\x0b\x1fthere", "en-US-JennyNeural", 1.0)
        self.assertIn("Hithere", ssml)
        self.assertNotIn("\x00", ssml)
        self.assertNotIn("\x0b", ssml)

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = _make_wav_bytes()
        bad_item = {
            "id": "az_bad",
            "provider": "azure",
            "api_key": "k",
            "region": "eastus",
            "style": "cheerful",
            "style_degree": "not_a_float",
            "pitch_pct": "not_an_int",
        }
        with patch.object(tts_manager._http_session, "post", return_value=fake_resp):
            samples, sr = tts_manager._synth_azure("Hello", "en-US-JennyNeural", "k", 1.0, bad_item)
        self.assertGreater(len(samples), 0)
        self.assertEqual(sr, 24000)

        config._data["app_language"] = "en"
        config._data["voice_gender_filter"] = "both"
        config._data["online_items"] = [
            {
                "id": "az_keep",
                "provider": "azure",
                "api_key": "k",
                "region": "eastus",
                "style": "",
                "style_degree": 1.0,
                "role": "",
                "pitch_pct": 0,
            }
        ]
        dlg = AzureSettingsDialog("az_keep")
        try:
            dlg.voice_combo.setCurrentIndex(dlg.voice_combo.findData("en-US-JennyNeural"))
            dlg.style_combo.setCurrentIndex(dlg.style_combo.findData("cheerful"))
            self.assertEqual(dlg.style_combo.currentData(), "cheerful")

            # Switching to another voice that supports cheerful preserves the selection
            dlg.voice_combo.setCurrentIndex(dlg.voice_combo.findData("en-US-AriaNeural"))
            self.assertEqual(dlg.style_combo.currentData(), "cheerful")

            # Switching to a voice without cheerful falls back to normal ("")
            dlg.voice_combo.setCurrentIndex(dlg.voice_combo.findData("en-US-AvaNeural"))
            self.assertEqual(dlg.style_combo.currentData(), "")
        finally:
            dlg.close()
            dlg.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
