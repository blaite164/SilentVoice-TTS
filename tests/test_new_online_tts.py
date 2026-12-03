import copy
from datetime import datetime, timezone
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
from core.tts.engines.online import _aws_sigv4_headers, _is_loopback_url, _normalize_local_tts_base_url
from core.tts.specs import (
    LOCAL_TTS_API_PRESETS,
    ONLINE_PROVIDERS,
    get_online_samples_for_provider,
    get_supported_online_providers_for_lang,
    is_deepgram_supported_for_lang,
    is_online_provider_supported_for_lang,
    is_polly_supported_for_lang,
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

    # ── Amazon Polly ─────────────────────────────────────────────────────

    def test_polly_language_filtering(self) -> None:
        for supported in ("en", "ru", "de", "es", "fr", "pl", "ja", "zh", "cmn-CN", "ar", "arb"):
            self.assertTrue(is_polly_supported_for_lang(supported), supported)
        for unsupported in ("uk", "uk-UA"):
            self.assertFalse(is_polly_supported_for_lang(unsupported), unsupported)

        config._data["online_items"] = [{"id": "p1", "provider": "polly", "api_key": "AKIA123", "secret_key": "sec123"}]
        config._data["app_language"] = "uk"
        self.assertFalse(any(e["id"] == "online:p1" for e in tts_manager.get_available_active_engines()))
        config._data["app_language"] = "pl"
        pl_entry = next((e for e in tts_manager.get_available_active_engines() if e["id"] == "online:p1"), None)
        self.assertIsNotNone(pl_entry)
        self.assertTrue(any(v["id"] == "Ola" for v in pl_entry["voices"]))
        config._data["app_language"] = "ru"
        ru_entry = next((e for e in tts_manager.get_available_active_engines() if e["id"] == "online:p1"), None)
        self.assertIsNotNone(ru_entry)
        self.assertTrue(any(v["id"] == "Tatyana" for v in ru_entry["voices"]))

    def test_aws_sigv4_headers_and_polly_fetch_and_synth(self) -> None:
        fixed_dt = datetime(2026, 4, 15, 12, 30, 0, tzinfo=timezone.utc)
        hdrs, qs = _aws_sigv4_headers(
            method="GET",
            host="polly.eu-central-1.amazonaws.com",
            canonical_uri="/v1/voices",
            query_params={"NextToken": "abc/def=1"},
            body_bytes=b"",
            access_key="AKIAEXAMPLE",
            secret_key="SECRETEXAMPLE",
            region="eu-central-1",
            service="polly",
            now_utc=fixed_dt,
        )
        self.assertEqual(qs, "NextToken=abc%2Fdef%3D1")
        self.assertEqual(hdrs["X-Amz-Date"], "20260415T123000Z")
        self.assertIn("AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20260415/eu-central-1/polly/aws4_request", hdrs["Authorization"])
        self.assertIn("SignedHeaders=host;x-amz-content-sha256;x-amz-date", hdrs["Authorization"])

        page1 = MagicMock(status_code=200, content=b"{}")
        page1.json.return_value = {
            "Voices": [
                {"Id": "Tatyana", "Name": "Tatyana", "Gender": "Female", "LanguageCode": "ru-RU", "SupportedEngines": ["standard"]},
                {"Id": "Joanna", "Name": "Joanna", "Gender": "Female", "LanguageCode": "en-US", "SupportedEngines": ["neural", "standard"]},
            ],
            "NextToken": "tok2",
        }
        page2 = MagicMock(status_code=200, content=b"{}")
        page2.json.return_value = {
            "Voices": [
                {"Id": "Zhiyu", "Name": "Zhiyu", "Gender": "Female", "LanguageCode": "cmn-CN", "SupportedEngines": ["neural", "standard"]},
            ],
        }
        with patch("core.tts_manager.requests.get", side_effect=[page1, page2]) as mock_get:
            voices = tts_manager.fetch_polly_voices("AKIA123", "SECRET456", region="eu-central-1")
        self.assertEqual(mock_get.call_count, 2)
        self.assertIn("NextToken=tok2", mock_get.call_args_list[1][0][0])
        self.assertEqual(voices[0]["id"], "Joanna")
        zh_voice = next(v for v in voices if v["id"] == "Zhiyu")
        self.assertEqual(zh_voice["lang"], "zh")

        # Test neural fallback to standard when Polly rejects neural engine with 400
        err_400 = MagicMock(status_code=400, text="This voice does not support the selected engine")
        ok_200 = MagicMock(status_code=200, content=_make_ogg_bytes())
        item = {"id": "p1", "provider": "polly", "api_key": "AKIA123", "secret_key": "SECRET456", "region": "us-east-1", "polly_engine": "neural"}
        with patch.object(tts_manager._http_session, "post", side_effect=[err_400, ok_200]) as mock_post:
            samples, sr = tts_manager._synth_polly("Привет", "Tatyana", "AKIA123", 1.0, item)
        self.assertEqual(mock_post.call_count, 2)
        self.assertGreater(len(samples), 100)
        self.assertEqual(sr, 24000)
        self.assertIn('"Engine": "standard"', mock_post.call_args_list[1][1]["data"].decode("utf-8"))

    def test_polly_secret_key_protection(self) -> None:
        self.assertIn("secret_key", NESTED_SECRET_KEYS)
        self.assertIn("secret_key", _SECRET_FIELD_NAMES)
        stripped = _without_secrets({"id": "p1", "provider": "polly", "api_key": "AKIA", "secret_key": "TOPSECRET"})
        self.assertNotIn("api_key", stripped)
        self.assertNotIn("secret_key", stripped)

        merged = _merge_service_items(
            incoming=[{"id": "p1", "provider": "polly", "region": "eu-central-1"}],
            current=[{"id": "p1", "provider": "polly", "api_key": "AKIA_LOCAL", "secret_key": "SEC_LOCAL"}],
            allow_imported_keys=False,
        )
        self.assertEqual(merged[0]["api_key"], "AKIA_LOCAL")
        self.assertEqual(merged[0]["secret_key"], "SEC_LOCAL")

        config._data["online_items"] = [{"id": "p1", "provider": "polly", "api_key": "AKIA_KEY", "secret_key": "SUPER_SECRET_VAL"}]
        cache_key = tts_manager._build_audio_cache_key("hi", "online:p1", "Joanna")
        self.assertNotIn("SUPER_SECRET_VAL", str(cache_key))
        self.assertNotIn("AKIA_KEY", str(cache_key))

    def test_polly_scp_explicit_deny_raises_clear_message(self) -> None:
        from core.i18n import tr

        scp_payload = '{"Message":"User: arn:aws:iam::123:user/test is not authorized to perform: polly:DescribeVoices with an explicit deny in a service control policy: arn:aws:organizations::456:policy/p-123"}'
        err_403 = MagicMock(status_code=403, text=scp_payload)
        err_403.json.return_value = {"Message": scp_payload}
        expected_msg = tr(
            "polly.err.scp_denied",
            "Amazon Polly заблоковано політикою вашого AWS-акаунту (Free Plan SCP). Перейдіть в AWS Billing / Settings та переведіть акаунт на Paid Plan (або дочекайтесь активації акаунту).",
        )
        with patch("core.tts_manager.requests.get", return_value=err_403):
            with self.assertRaises(RuntimeError) as ctx_fetch:
                tts_manager.fetch_polly_voices("AKIA123", "SECRET456", region="us-east-1")
        self.assertEqual(str(ctx_fetch.exception), expected_msg)

        item = {"id": "p1", "provider": "polly", "api_key": "AKIA123", "secret_key": "SECRET456", "region": "us-east-1"}
        with patch.object(tts_manager._http_session, "post", return_value=err_403):
            with self.assertRaises(RuntimeError) as ctx_synth:
                tts_manager._synth_polly("Hello", "Joanna", "AKIA123", 1.0, item)
        self.assertEqual(str(ctx_synth.exception), expected_msg)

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
            # On UK: Deepgram, Polly and Fish Audio are hidden; Local OpenAI-compatible card is visible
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

            # Switch to RU: Polly and Fish Audio appear, Deepgram stays hidden
            ru_idx = win.sidebar_lang_combo.findData("ru")
            self.assertGreaterEqual(ru_idx, 0)
            win.sidebar_lang_combo.setCurrentIndex(ru_idx)
            ru_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertIn("polly", ru_keys)
            self.assertIn("fish_audio", ru_keys)
            self.assertNotIn("deepgram", ru_keys)

            # Switch to EN: Deepgram, Polly and Fish Audio appear
            en_idx = win.sidebar_lang_combo.findData("en")
            self.assertGreaterEqual(en_idx, 0)
            win.sidebar_lang_combo.setCurrentIndex(en_idx)
            en_keys = [win.online_add_combo.itemData(i) for i in range(win.online_add_combo.count())]
            self.assertIn("deepgram", en_keys)
            self.assertIn("polly", en_keys)
            self.assertIn("fish_audio", en_keys)
        finally:
            win.close()
            win.deleteLater()
            QApplication.processEvents()

    def test_online_provider_language_matrix_all_7_langs(self) -> None:
        expected = {
            "uk": ["edge", "google", "elevenlabs", "openai", "gemini_tts"],
            "ru": ["edge", "silero_bot", "fish_audio", "elevenlabs", "openai", "gemini_tts", "google", "polly"],
            "pl": ["edge", "google", "elevenlabs", "openai", "gemini_tts", "fish_audio", "polly"],
            "en": ["edge", "google", "elevenlabs", "openai", "gemini_tts", "fish_audio", "azure", "deepgram", "polly"],
            "de": ["edge", "google", "elevenlabs", "openai", "gemini_tts", "fish_audio", "azure", "deepgram", "polly"],
            "es": ["edge", "google", "elevenlabs", "openai", "gemini_tts", "fish_audio", "azure", "deepgram", "polly"],
            "fr": ["edge", "google", "elevenlabs", "openai", "gemini_tts", "fish_audio", "azure", "deepgram", "polly"],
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
            ):
                dlg_uk = OnlineVoiceSamplesDialog(initial_provider="elevenlabs", lang="uk")
                try:
                    tab_keys = [dlg_uk._provider_tabs.tabData(i) for i in range(dlg_uk._provider_tabs.count())]
                    self.assertEqual(tab_keys, ["edge", "google", "elevenlabs", "openai", "gemini_tts"])
                    self.assertEqual(dlg_uk.current_provider(), "elevenlabs")
                    self.assertEqual(dlg_uk._count_lbl.text(), tr("online.samples.count", "Прикладів: {count}", count=2))

                    # Switching tab stops active preview playback and updates count
                    dlg_uk._provider_tabs.setCurrentIndex(0)
                    self.assertEqual(dlg_uk.current_provider(), "edge")
                    self.assertGreaterEqual(mock_stop.call_count, 1)
                    self.assertEqual(dlg_uk._count_lbl.text(), tr("online.samples.count", "Прикладів: {count}", count=0))
                finally:
                    dlg_uk.close()
                    dlg_uk.deleteLater()

                dlg_ru = OnlineVoiceSamplesDialog(lang="ru")
                try:
                    ru_tabs = [dlg_ru._provider_tabs.tabData(i) for i in range(dlg_ru._provider_tabs.count())]
                    self.assertIn("silero_bot", ru_tabs)
                    self.assertIn("fish_audio", ru_tabs)
                    self.assertIn("polly", ru_tabs)
                    self.assertNotIn("deepgram", ru_tabs)
                finally:
                    dlg_ru.close()
                    dlg_ru.deleteLater()

                dlg_en = OnlineVoiceSamplesDialog(lang="en")
                try:
                    en_tabs = [dlg_en._provider_tabs.tabData(i) for i in range(dlg_en._provider_tabs.count())]
                    self.assertIn("azure", en_tabs)
                    self.assertIn("deepgram", en_tabs)
                    self.assertIn("polly", en_tabs)
                    self.assertNotIn("silero_bot", en_tabs)
                finally:
                    dlg_en.close()
                    dlg_en.deleteLater()
                    QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
