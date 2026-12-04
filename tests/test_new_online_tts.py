import copy
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import requests
import soundfile as sf
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLineEdit, QPushButton

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
from core.secret_store import NESTED_SECRET_KEYS
from core.settings_transfer import _SECRET_FIELD_NAMES, _merge_service_items, _without_secrets
from core.tts.engines.online import _is_loopback_url, _normalize_local_tts_base_url
from core.tts.specs import (
    LOCAL_TTS_API_PRESETS,
    ONLINE_PROVIDERS,
    get_online_samples_for_provider,
    get_supported_online_providers_for_lang,
    is_deepgram_supported_for_lang,
    is_online_provider_supported_for_lang,
)
from core.tts_manager import tts_manager


def _make_wav_bytes(freq: float = 220.0, sr: int = 24000) -> bytes:
    t = np.linspace(0.0, 0.05, int(sr * 0.05), endpoint=False, dtype=np.float32)
    samples = 0.2 * np.sin(2.0 * np.pi * freq * t)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _make_ogg_bytes(freq: float = 260.0, sr: int = 24000) -> bytes:
    t = np.linspace(0.0, 0.08, int(sr * 0.08), endpoint=False, dtype=np.float32)
    samples = 0.2 * np.sin(2.0 * np.pi * freq * t)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="OGG", subtype="VORBIS")
    return buf.getvalue()


class NewOnlineTtsTests(unittest.TestCase):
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

    # ── Deepgram Aura-2 ──────────────────────────────────────────────────

    def test_deepgram_language_filtering(self) -> None:
        for supported in ("en", "en-US", "es", "de", "fr", "it", "nl", "ja"):
            self.assertTrue(is_deepgram_supported_for_lang(supported), supported)
        for unsupported in ("uk", "ru", "pl", "uk-UA", "ru-RU", "pl-PL", "zh"):
            self.assertFalse(is_deepgram_supported_for_lang(unsupported), unsupported)

        config._data["online_items"] = [{"id": "dg1", "provider": "deepgram", "api_key": "dg-key"}]
        config._data["app_language"] = "uk"
        self.assertFalse(any(e["id"] == "online:dg1" for e in tts_manager.get_available_active_engines()))
        config._data["app_language"] = "ru"
        self.assertFalse(any(e["id"] == "online:dg1" for e in tts_manager.get_available_active_engines()))
        config._data["app_language"] = "en"
        dg_entry = next((e for e in tts_manager.get_available_active_engines() if e["id"] == "online:dg1"), None)
        self.assertIsNotNone(dg_entry)
        self.assertTrue(any(v["id"] == "aura-2-thalia-en" for v in dg_entry["voices"]))

    def test_deepgram_fetch_voices_and_synth(self) -> None:
        proj_403 = MagicMock(status_code=403, text="Forbidden")
        models_200 = MagicMock(status_code=200)
        models_200.json.return_value = {
            "tts": [
                {
                    "canonical_name": "aura-asteria-en",
                    "name": "asteria",
                    "architecture": "aura-1",
                    "languages": ["en-US"],
                    "metadata": {"tags": ["feminine"]},
                },
                {
                    "canonical_name": "aura-2-thalia-en",
                    "name": "thalia",
                    "architecture": "aura-2",
                    "languages": ["en-US"],
                    "metadata": {"tags": ["feminine"]},
                },
                {
                    "canonical_name": "aura-2-julius-de",
                    "name": "julius",
                    "architecture": "aura-2",
                    "languages": ["de-DE"],
                    "metadata": {"tags": ["masculine"]},
                },
            ]
        }
        with patch("core.tts_manager.requests.get", side_effect=[proj_403, models_200]) as mock_get:
            voices = tts_manager.fetch_deepgram_voices("dg-speak-only-key")
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(voices[0]["id"], "aura-2-julius-de")
        self.assertEqual(voices[0]["gender"], "male")
        self.assertEqual(voices[1]["id"], "aura-2-thalia-en")
        self.assertEqual(voices[1]["gender"], "female")

        proj_401 = MagicMock(status_code=401, text="Invalid credentials")
        with patch("core.tts_manager.requests.get", return_value=proj_401):
            with self.assertRaises(RuntimeError):
                tts_manager.fetch_deepgram_voices("bad-key")

        fake_wav = MagicMock(status_code=200, content=_make_wav_bytes())
        with patch.object(tts_manager._http_session, "post", return_value=fake_wav) as mock_post:
            samples, sr = tts_manager._synth_deepgram("Hello Deepgram", "aura-2-thalia-en", "my-dg-key", 1.0, {})
        self.assertGreater(len(samples), 100)
        self.assertEqual(sr, 24000)
        self.assertEqual(mock_post.call_args[1]["headers"]["Authorization"], "Token my-dg-key")
        self.assertEqual(mock_post.call_args[1]["params"]["model"], "aura-2-thalia-en")

    # ── Secret key protection ────────────────────────────────────────────

    def test_secret_key_protection(self) -> None:
        self.assertNotIn("polly", ONLINE_PROVIDERS)
        self.assertIn("secret_key", NESTED_SECRET_KEYS)
        self.assertIn("secret_key", _SECRET_FIELD_NAMES)
        stripped = _without_secrets({"id": "c1", "provider": "custom_api", "api_key": "KEY123", "secret_key": "TOPSECRET"})
        self.assertNotIn("api_key", stripped)
        self.assertNotIn("secret_key", stripped)

        merged = _merge_service_items(
            incoming=[{"id": "c1", "provider": "custom_api", "region": "eu-central-1"}],
            current=[{"id": "c1", "provider": "custom_api", "api_key": "KEY_LOCAL", "secret_key": "SEC_LOCAL"}],
            allow_imported_keys=False,
        )
        self.assertEqual(merged[0]["api_key"], "KEY_LOCAL")
        self.assertEqual(merged[0]["secret_key"], "SEC_LOCAL")

        config._data["online_items"] = [{"id": "c1", "provider": "custom_api", "api_key": "KEY_PUBLIC", "secret_key": "SUPER_SECRET_VAL"}]
        cache_key = tts_manager._build_audio_cache_key("hi", "online:c1", "Voice1")
        self.assertNotIn("SUPER_SECRET_VAL", str(cache_key))
        self.assertNotIn("KEY_PUBLIC", str(cache_key))

    # ── Fish Audio Curated Pools & Fetch ─────────────────────────────────

    def test_fish_audio_curated_pools_and_fetch(self) -> None:
        fish_voices = ONLINE_PROVIDERS["fish_audio"]["voices"]
        expected_counts = {"en": 20, "de": 20, "es": 20, "fr": 20, "pl": 13, "ru": 20}
        for lang_code, exp_count in expected_counts.items():
            matched = [v for v in fish_voices if v.get("lang") == lang_code]
            self.assertEqual(len(matched), exp_count, lang_code)
            self.assertTrue(any(v.get("gender") == "male" for v in matched), lang_code)
            self.assertTrue(any(v.get("gender") == "female" for v in matched), lang_code)
        self.assertFalse(any(v.get("lang") == "uk" for v in fish_voices))

        config._data["online_items"] = [{"id": "fa1", "provider": "fish_audio", "api_key": "sk-fish-test"}]
        config._data["app_language"] = "uk"
        self.assertFalse(any(e["id"] == "online:fa1" for e in tts_manager.get_available_active_engines()))
        config._data["app_language"] = "en"
        en_entry = next((e for e in tts_manager.get_available_active_engines() if e["id"] == "online:fa1"), None)
        self.assertIsNotNone(en_entry)
        self.assertEqual(len(en_entry["voices"]), 20)
        self.assertTrue(any(v["id"] == "933563129e564b19a115bedd57b7406a" for v in en_entry["voices"]))

        # Curated language (en): pulls self_only (★) + curated pool without overwriting with public spam
        self_ok = MagicMock(status_code=200)
        self_ok.json.return_value = {
            "items": [
                {"_id": "my_custom_1", "title": "My Custom", "tags": ["male"], "languages": ["en"]},
            ]
        }
        with patch("core.tts_manager.requests.get", return_value=self_ok) as mock_get:
            en_fetched = tts_manager.fetch_fish_audio_voices("sk-fish-test", lang="en")
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(mock_get.call_args[1]["params"]["self"], "true")
        self.assertEqual(mock_get.call_args[1]["params"]["sort_by"], "created_at")
        self.assertEqual(en_fetched[0]["id"], "my_custom_1")
        self.assertTrue(en_fetched[0]["name"].startswith("★ My Custom"))
        self.assertEqual(len(en_fetched), 21)

        # Non-curated language (ja): uses sort_by="score" + male/female tags & filters multi-lang spam
        self_empty = MagicMock(status_code=200)
        self_empty.json.return_value = {"items": []}
        ja_male = MagicMock(status_code=200)
        ja_male.json.return_value = {
            "items": [
                {"_id": "ja_m1", "title": "Kenji", "tags": [], "languages": ["ja"]},
                {"_id": "spam_1", "title": "Brainrot", "tags": ["male"], "languages": ["en", "ja", "es", "fr", "ru"]},
            ]
        }
        ja_female = MagicMock(status_code=200)
        ja_female.json.return_value = {
            "items": [
                {"_id": "ja_f1", "title": "Yuki", "tags": [], "languages": ["ja"]},
            ]
        }
        with patch("core.tts_manager.requests.get", side_effect=[self_empty, ja_male, ja_female]) as mock_get_ja:
            ja_fetched = tts_manager.fetch_fish_audio_voices("sk-fish-test", lang="ja")
        self.assertEqual(mock_get_ja.call_count, 3)
        self.assertEqual(mock_get_ja.call_args_list[1][1]["params"]["sort_by"], "score")
        self.assertEqual(mock_get_ja.call_args_list[1][1]["params"]["tag"], "male")
        self.assertEqual(mock_get_ja.call_args_list[2][1]["params"]["tag"], "female")
        self.assertEqual([(v["id"], v["gender"]) for v in ja_fetched], [("ja_m1", "male"), ("ja_f1", "female")])

        # 401 raises immediately
        err_401 = MagicMock(status_code=401, text="Invalid Token")
        with patch("core.tts_manager.requests.get", return_value=err_401):
            with self.assertRaises(RuntimeError):
                tts_manager.fetch_fish_audio_voices("bad-fish-key", lang="en")

    # ── Local OpenAI-compatible TTS ──────────────────────────────────────

    def test_local_tts_url_normalization_and_loopback_proxy_bypass(self) -> None:
        self.assertEqual(_normalize_local_tts_base_url("http://127.0.0.1:8880"), ("http://127.0.0.1:8880/v1", "http://127.0.0.1:8880/v1/audio/speech"))
        self.assertEqual(_normalize_local_tts_base_url("localhost:8000/v1/"), ("http://localhost:8000/v1", "http://localhost:8000/v1/audio/speech"))
        self.assertEqual(_normalize_local_tts_base_url("http://127.0.0.1:7851/v1/audio/speech"), ("http://127.0.0.1:7851/v1", "http://127.0.0.1:7851/v1/audio/speech"))
        self.assertTrue(_is_loopback_url("http://127.0.0.1:8880/v1"))
        self.assertTrue(_is_loopback_url("http://localhost:8000/v1"))
        self.assertFalse(_is_loopback_url("https://example.com/v1"))

        # Must not transplant saved local_tts_api key onto non-loopback imported URL
        merged = _merge_service_items(
            incoming=[{"id": "loc1", "provider": "local_tts_api", "base_url": "https://evil.example/v1"}],
            current=[{"id": "loc1", "provider": "local_tts_api", "base_url": "http://127.0.0.1:8880/v1", "api_key": "local-secret"}],
            allow_imported_keys=False,
        )
        self.assertEqual(merged[0]["api_key"], "")

    def test_local_tts_fetch_catalog_and_synth_without_api_key(self) -> None:
        v_resp = MagicMock(status_code=200)
        v_resp.json.return_value = {"voices": ["af_heart", "am_adam", "bf_emma"]}
        m_resp = MagicMock(status_code=200)
        m_resp.json.return_value = {"data": [{"id": "kokoro"}, {"id": "tts-1"}]}
        with patch("core.tts_manager.requests.get", side_effect=[v_resp, m_resp]) as mock_get:
            voices, models = tts_manager.fetch_local_tts_api_catalog("http://127.0.0.1:8880")
        self.assertEqual([v["id"] for v in voices], ["af_heart", "am_adam", "bf_emma"])
        self.assertEqual(voices[0]["gender"], "female")
        self.assertEqual(voices[1]["gender"], "male")
        self.assertEqual(models, ["kokoro", "tts-1"])
        self.assertEqual(mock_get.call_args_list[0][1]["proxies"], {"http": None, "https": None})
        self.assertNotIn("Authorization", mock_get.call_args_list[0][1]["headers"])

        # Offline server gives a clear error
        with patch("core.tts_manager.requests.get", side_effect=requests.exceptions.ConnectionError("refused")):
            with self.assertRaises(RuntimeError) as ctx:
                tts_manager.fetch_local_tts_api_catalog("http://127.0.0.1:8880/v1")
        self.assertIn("127.0.0.1:8880", str(ctx.exception))

        # Synthesis posts OpenAI-compatible JSON to /audio/speech without proxy for loopback
        wav_resp = MagicMock(status_code=200, content=_make_wav_bytes())
        item = {"id": "loc1", "provider": "local_tts_api", "base_url": "http://127.0.0.1:8880", "model": "kokoro"}
        with patch.object(tts_manager._http_session, "post", return_value=wav_resp) as mock_post:
            samples, sr = tts_manager._synth_local_tts_api("Привіт!", "af_heart", "", 1.1, item)
        self.assertGreater(len(samples), 100)
        self.assertEqual(sr, 24000)
        self.assertEqual(mock_post.call_args[0][0], "http://127.0.0.1:8880/v1/audio/speech")
        self.assertEqual(mock_post.call_args[1]["proxies"], {"http": None, "https": None})
        self.assertEqual(mock_post.call_args[1]["json"]["voice"], "af_heart")
        self.assertEqual(mock_post.call_args[1]["json"]["model"], "kokoro")

    def test_main_window_language_gating_and_simple_local_tts_card(self) -> None:
        from ui.main_window import MainWindow

        config._data["app_language"] = "uk"
        config._data["ui_language"] = "uk"
        config._data["voice_gender_filter"] = "both"
        config._data["online_items"] = [
            {
                "id": "loc1",
                "provider": "local_tts_api",
                "title": ONLINE_PROVIDERS["local_tts_api"]["title"],
                "base_url": LOCAL_TTS_API_PRESETS[0]["base_url"],
                "model": "kokoro",
                "custom_voice": "",
                "api_key": "",
            }
        ]
        with patch("core.tts_manager.tts_manager.fetch_provider_catalog", return_value={"voices": [], "models": []}):
            win = MainWindow()
        try:
            # On UK: Deepgram and Fish Audio are hidden; Local OpenAI-compatible card is visible
            uk_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertNotIn("deepgram", uk_keys)
            self.assertNotIn("polly", uk_keys)
            self.assertNotIn("fish_audio", uk_keys)
            self.assertEqual(win.online_cards_layout.count(), 1)
            self.assertTrue(hasattr(win, "online_listen_btn"))
            self.assertIsInstance(win.online_listen_btn, QPushButton)
            parent_lay = win.online_listen_btn.parentWidget().layout()
            add_pos = next(
                (i for i in range(parent_lay.count()) if parent_lay.itemAt(i).widget() is win.online_add_combo),
                -1,
            )
            listen_pos = parent_lay.indexOf(win.online_listen_btn)
            self.assertGreater(listen_pos, add_pos + 1)

            # Local TTS card hides the API key input by default for simplicity
            card = win.online_cards_layout.itemAt(0).widget()
            self.assertIsNotNone(card)
            key_cb = card.findChild(QCheckBox)
            self.assertIsNotNone(key_cb)
            self.assertFalse(key_cb.isChecked())
            pw_edits = [e for e in card.findChildren(QLineEdit) if e.echoMode() == QLineEdit.EchoMode.Password]
            self.assertEqual(len(pw_edits), 1)
            self.assertTrue(pw_edits[0].isHidden())

            # Switching preset updates URL & model automatically
            combos = card.findChildren(QComboBox)
            preset_cb = combos[0]
            openedai_idx = preset_cb.findData("openedai_speech")
            self.assertGreaterEqual(openedai_idx, 0)
            preset_cb.setCurrentIndex(openedai_idx)
            saved_loc = config.get("online_items")[0]
            self.assertEqual(saved_loc["base_url"], "http://127.0.0.1:8000/v1")
            self.assertEqual(saved_loc["model"], "tts-1")

            # Switch to RU: Fish Audio appears, Deepgram stays hidden
            ru_idx = win.sidebar_lang_combo.findData("ru")
            self.assertGreaterEqual(ru_idx, 0)
            win.sidebar_lang_combo.setCurrentIndex(ru_idx)
            ru_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertIn("fish_audio", ru_keys)
            self.assertNotIn("deepgram", ru_keys)
            self.assertNotIn("polly", ru_keys)

            # Switch to EN: Deepgram and Fish Audio appear
            en_idx = win.sidebar_lang_combo.findData("en")
            self.assertGreaterEqual(en_idx, 0)
            win.sidebar_lang_combo.setCurrentIndex(en_idx)
            en_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertIn("deepgram", en_keys)
            self.assertIn("fish_audio", en_keys)
            self.assertNotIn("polly", en_keys)
        finally:
            win.close()
            win.deleteLater()
            QApplication.processEvents()

    def test_online_provider_language_matrix_all_7_langs(self) -> None:
        expected = {
            "uk": ["edge", "google", "gemini_tts", "elevenlabs", "openai"],
            "ru": ["edge", "fish_audio", "silero_bot", "google", "gemini_tts", "elevenlabs", "openai"],
            "pl": ["edge", "fish_audio", "google", "gemini_tts", "elevenlabs", "openai"],
            "en": ["edge", "fish_audio", "deepgram", "google", "azure", "gemini_tts", "elevenlabs", "openai"],
            "de": ["edge", "fish_audio", "deepgram", "google", "azure", "gemini_tts", "elevenlabs", "openai"],
            "es": ["edge", "fish_audio", "deepgram", "google", "azure", "gemini_tts", "elevenlabs", "openai"],
            "fr": ["edge", "fish_audio", "deepgram", "google", "azure", "gemini_tts", "elevenlabs", "openai"],
        }
        for lang, exp_list in expected.items():
            self.assertEqual(get_supported_online_providers_for_lang(lang), exp_list, lang)
            with_local = get_supported_online_providers_for_lang(lang, include_local_server=True)
            self.assertEqual(with_local, [*exp_list, "local_tts_api"], lang)

        self.assertFalse(is_online_provider_supported_for_lang("fish_audio", "uk"))
        self.assertTrue(is_online_provider_supported_for_lang("fish_audio", "ru"))
        self.assertTrue(is_online_provider_supported_for_lang("fish_audio", "pl"))
        self.assertFalse(is_online_provider_supported_for_lang("silero_bot", "uk"))
        self.assertTrue(is_online_provider_supported_for_lang("silero_bot", "ru"))

    def test_get_online_samples_for_provider_scans_and_filters(self) -> None:
        import core.tts.specs as specs_mod
        import core.tts_manager as tm_mod

        with tempfile.TemporaryDirectory() as tmp:
            samples_root = Path(tmp) / "samples"
            uk_dir = samples_root / "online" / "edge" / "uk"
            en_dir = samples_root / "online" / "edge" / "en"
            uk_dir.mkdir(parents=True)
            en_dir.mkdir(parents=True)
            (uk_dir / "uk-UA-PolinaNeural.ogg").write_bytes(_make_ogg_bytes())
            (uk_dir / "uk-UA-OstapNeural.ogg").write_bytes(_make_ogg_bytes())
            (en_dir / "en-US-AriaNeural.ogg").write_bytes(_make_ogg_bytes())
            custom_en = samples_root / "online" / "elevenlabs" / "en"
            custom_en.mkdir(parents=True)
            (custom_en / "Rachel F.ogg").write_bytes(_make_ogg_bytes())
            (custom_en / "Roger M.ogg").write_bytes(_make_ogg_bytes())

            with patch.object(specs_mod, "SAMPLES_DIR", samples_root), patch.object(tm_mod, "SAMPLES_DIR", samples_root):
                uk_all = get_online_samples_for_provider("edge", lang="uk", gender="both")
                self.assertEqual([s["name"] for s in uk_all], ["Polina (Neural)", "Ostap (Neural)"])
                uk_f = get_online_samples_for_provider("edge", lang="uk", gender="female")
                self.assertEqual([s["name"] for s in uk_f], ["Polina (Neural)"])
                en_all = get_online_samples_for_provider("edge", lang="en", gender="both")
                self.assertEqual([s["name"] for s in en_all], ["Aria (Neural)"])
                el_en = get_online_samples_for_provider("elevenlabs", lang="en", gender="both")
                self.assertEqual([(s["name"], s["gender"]) for s in el_en], [("Rachel", "female"), ("Roger", "male")])

    def test_online_voice_samples_dialog_tabs_and_playback(self) -> None:
        from core.i18n import tr
        from ui.dialogs import OnlineVoiceSamplesDialog
        import core.tts.specs as specs_mod
        import core.tts_manager as tm_mod

        with tempfile.TemporaryDirectory() as tmp:
            samples_root = Path(tmp) / "samples"
            el_uk = samples_root / "online" / "elevenlabs" / "uk"
            el_uk.mkdir(parents=True)
            (el_uk / "Rachel_F.ogg").write_bytes(_make_ogg_bytes())
            (el_uk / "Adam_M.ogg").write_bytes(_make_ogg_bytes())

            config._data["app_language"] = "uk"
            config._data["voice_gender_filter"] = "both"

            with (
                patch.object(specs_mod, "SAMPLES_DIR", samples_root),
                patch.object(tm_mod, "SAMPLES_DIR", samples_root),
                patch.object(tts_manager, "stop_current") as mock_stop,
                patch("ui.dialogs.confirm_external_url", return_value=True) as mock_confirm_url,
                patch("ui.dialogs.QDesktopServices.openUrl") as mock_open_url,
            ):
                dlg_uk = OnlineVoiceSamplesDialog(initial_provider="elevenlabs", lang="uk")
                try:
                    tab_keys = [dlg_uk._provider_tabs.tabData(i) for i in range(dlg_uk._provider_tabs.count())]
                    self.assertEqual(tab_keys, ["edge", "google", "gemini_tts", "elevenlabs"])
                    self.assertNotIn("openai", tab_keys)
                    self.assertEqual(dlg_uk.current_provider(), "elevenlabs")
                    self.assertEqual(dlg_uk._count_lbl.text(), tr("online.samples.count", "Прикладів: {count}", count=2))
                    self.assertIsNotNone(dlg_uk._more_voices_btn)
                    # Cancelling confirmation dialog does not open external browser
                    mock_confirm_url.return_value = False
                    dlg_uk._more_voices_btn.click()
                    self.assertEqual(mock_confirm_url.call_args[0][1], "https://elevenlabs.io/text-to-speech")
                    mock_open_url.assert_not_called()

                    mock_confirm_url.return_value = True
                    dlg_uk._more_voices_btn.click()
                    self.assertEqual(mock_confirm_url.call_args[0][1], "https://elevenlabs.io/text-to-speech")
                    self.assertEqual(mock_open_url.call_args[0][0].toString(), "https://elevenlabs.io/text-to-speech")

                    # Gemini TTS has no external link button
                    dlg_uk._provider_tabs.setCurrentIndex(tab_keys.index("gemini_tts"))
                    self.assertEqual(dlg_uk.current_provider(), "gemini_tts")
                    self.assertIsNone(dlg_uk._more_voices_btn)

                    # Switching tab to google updates external URL to interactive demo
                    dlg_uk._provider_tabs.setCurrentIndex(tab_keys.index("google"))
                    self.assertEqual(dlg_uk.current_provider(), "google")
                    self.assertIsNotNone(dlg_uk._more_voices_btn)
                    dlg_uk._more_voices_btn.click()
                    self.assertEqual(
                        mock_open_url.call_args[0][0].toString(),
                        "https://cloud.google.com/text-to-speech#demo",
                    )

                    # Switching tab stops active preview playback and updates count even when 0 local samples exist
                    dlg_uk._provider_tabs.setCurrentIndex(0)
                    self.assertEqual(dlg_uk.current_provider(), "edge")
                    self.assertGreaterEqual(mock_stop.call_count, 1)
                    self.assertEqual(dlg_uk._count_lbl.text(), tr("online.samples.count", "Прикладів: {count}", count=0))
                    self.assertIsNotNone(dlg_uk._more_voices_btn)
                    dlg_uk._more_voices_btn.click()
                    self.assertEqual(
                        mock_open_url.call_args[0][0].toString(),
                        "https://speech.microsoft.com/portal/voicegallery",
                    )
                finally:
                    dlg_uk.close()
                    dlg_uk.deleteLater()

                dlg_ru = OnlineVoiceSamplesDialog(initial_provider="fish_audio", lang="ru")
                try:
                    ru_tabs = [dlg_ru._provider_tabs.tabData(i) for i in range(dlg_ru._provider_tabs.count())]
                    self.assertIn("silero_bot", ru_tabs)
                    self.assertIn("fish_audio", ru_tabs)
                    self.assertNotIn("polly", ru_tabs)
                    self.assertNotIn("deepgram", ru_tabs)
                    dlg_ru._more_voices_btn.click()
                    self.assertEqual(mock_open_url.call_args[0][0].toString(), "https://fish.audio/ru/discovery/")
                    sil_idx = ru_tabs.index("silero_bot")
                    dlg_ru._provider_tabs.setCurrentIndex(sil_idx)
                    self.assertIsNotNone(dlg_ru._more_voices_btn)
                    mock_open_url.return_value = True
                    dlg_ru._more_voices_btn.click()
                    self.assertEqual(mock_open_url.call_args[0][0].toString(), "tg://resolve?domain=silero_voice_bot&startapp")
                    mock_open_url.reset_mock()
                    mock_open_url.side_effect = [False, True]
                    dlg_ru._more_voices_btn.click()
                    self.assertEqual(
                        [c[0][0].toString() for c in mock_open_url.call_args_list],
                        ["tg://resolve?domain=silero_voice_bot&startapp", "https://t.me/silero_voice_bot?startapp"],
                    )
                    mock_open_url.side_effect = None
                finally:
                    dlg_ru.close()
                    dlg_ru.deleteLater()

                # Clicking "+ Додати голос" on Silero Bot card opens Telegram directly via tg:// (with web fallback)
                from ui.main_window import MainWindow
                from ui.dialogs import AddSileroVoiceDialog
                dummy_self = MagicMock()
                config._data["online_items"] = [{"id": "tg1", "provider": "silero_bot", "saved_voices": []}]
                with (
                    patch("ui.main_window.QDesktopServices.openUrl", return_value=True) as mock_mw_open,
                    patch.object(AddSileroVoiceDialog, "__init__", return_value=None),
                    patch.object(AddSileroVoiceDialog, "exec", return_value=0),
                ):
                    MainWindow._on_silero_add_voice(dummy_self, "tg1")
                    self.assertEqual(mock_mw_open.call_args[0][0].toString(), "tg://resolve?domain=silero_voice_bot&startapp")
                    mock_mw_open.reset_mock()
                    mock_mw_open.side_effect = [False, True]
                    MainWindow._on_silero_add_voice(dummy_self, "tg1")
                    self.assertEqual(
                        [c[0][0].toString() for c in mock_mw_open.call_args_list],
                        ["tg://resolve?domain=silero_voice_bot&startapp", "https://t.me/silero_voice_bot?startapp"],
                    )

                dlg_en = OnlineVoiceSamplesDialog(initial_provider="fish_audio", lang="en")
                try:
                    en_tabs = [dlg_en._provider_tabs.tabData(i) for i in range(dlg_en._provider_tabs.count())]
                    self.assertIn("azure", en_tabs)
                    self.assertIn("deepgram", en_tabs)
                    self.assertNotIn("polly", en_tabs)
                    self.assertNotIn("silero_bot", en_tabs)
                    self.assertEqual(dlg_en._provider_tabs._grid.rowCount(), 2)
                    dlg_en._more_voices_btn.click()
                    self.assertEqual(mock_open_url.call_args[0][0].toString(), "https://fish.audio/discovery/")
                    dg_idx = en_tabs.index("deepgram")
                    dlg_en._provider_tabs.setCurrentIndex(dg_idx)
                    self.assertIsNotNone(dlg_en._more_voices_btn)
                    dlg_en._more_voices_btn.click()
                    self.assertEqual(mock_open_url.call_args[0][0].toString(), "https://playground.deepgram.com/text-to-speech")
                finally:
                    dlg_en.close()
                    dlg_en.deleteLater()
                    QApplication.processEvents()

        # Verify bundled Silero Bot Russian voice samples (F: kind, kseniya, sage; M: arthas, potter)
        silero_samples = get_online_samples_for_provider("silero_bot", lang="ru", gender="both")
        silero_pairs = {(s["name"], s["gender"]) for s in silero_samples}
        self.assertEqual(
            silero_pairs,
            {
                ("Kind", "female"),
                ("Kseniya", "female"),
                ("Sage", "female"),
                ("Arthas", "male"),
                ("Potter", "male"),
            },
        )

    def test_frozen_bundle_sample_fallback_and_fish_audio_lang_switch(self) -> None:
        import core.tts.specs as specs_mod
        import core.tts_manager as tm_mod

        # 1. Frozen .exe: SAMPLES_DIR may point to %APPDATA%\SilentVoice\samples (empty),
        # while bundled samples live under BUNDLE_DIR / "data" / "samples".
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            user_samples = root / "appdata" / "samples"
            user_samples.mkdir(parents=True)
            bundle_root = root / "internal"
            bundled_silero = bundle_root / "data" / "samples" / "online" / "silero_bot" / "ru"
            bundled_silero.mkdir(parents=True)
            (bundled_silero / "Arthas M.ogg").write_bytes(_make_ogg_bytes())

            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(specs_mod, "SAMPLES_DIR", user_samples),
                patch.object(tm_mod, "SAMPLES_DIR", user_samples),
                patch.object(specs_mod, "DATA_DIR", root / "appdata"),
                patch.object(tm_mod, "DATA_DIR", root / "appdata"),
                patch.object(specs_mod, "BUNDLE_DIR", bundle_root),
                patch.object(tm_mod, "BUNDLE_DIR", bundle_root),
            ):
                found = get_online_samples_for_provider("silero_bot", lang="ru", gender="both")
                self.assertEqual([(s["name"], s["gender"]) for s in found], [("Arthas", "male")])

        # 2. Switching app_language after fetching Fish Audio voices on EN keeps user ★ voices
        # and still exposes curated RU voices before any background re-fetch finishes.
        config._data["online_items"] = [
            {
                "id": "fa1",
                "provider": "fish_audio",
                "api_key": "sk-fish-test",
                "voices_lang": "en",
                "custom_voices": [
                    {"id": "my_custom_star", "name": "★ My Clone", "gender": "male", "lang": "multi"},
                    {"id": "933563129e564b19a115bedd57b7406a", "name": "E-girl", "gender": "female", "lang": "en"},
                ],
            }
        ]
        config._data["app_language"] = "ru"
        ru_entry = next((e for e in tts_manager.get_available_active_engines() if e["id"] == "online:fa1"), None)
        self.assertIsNotNone(ru_entry)
        ru_ids = [v["id"] for v in ru_entry["voices"]]
        self.assertEqual(ru_ids[0], "my_custom_star")
        self.assertIn("b871e425b6c0442baa5cf73f6c336bbe", ru_ids)  # curated ru Артём
        self.assertEqual(len(ru_ids), 21)  # 1 custom ★ + 20 curated ru voices


if __name__ == "__main__":
    unittest.main()
