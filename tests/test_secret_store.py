import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.secret_store import (
    DPAPI_PREFIX,
    is_dpapi_available,
    protect_config_dict,
    protect_secret,
    unprotect_config_dict,
    unprotect_secret,
)


class SecretStoreTests(unittest.TestCase):
    def test_dpapi_roundtrip_and_plaintext_fallback(self) -> None:
        raw = "sk-test-secret-12345-україна"
        protected = protect_secret(raw)
        if is_dpapi_available():
            self.assertTrue(protected.startswith(DPAPI_PREFIX))
            self.assertNotIn(raw, protected)
            # Idempotent: protecting an already protected value does not double-wrap
            self.assertEqual(protect_secret(protected), protected)
        else:
            self.assertEqual(protected, raw)
        self.assertEqual(unprotect_secret(protected), raw)
        # Legacy plaintext passes through cleanly
        self.assertEqual(unprotect_secret("plain-legacy-token"), "plain-legacy-token")

    def test_protect_and_unprotect_config_dict_migrates_secrets(self) -> None:
        sample = {
            "ui_language": "uk",
            "twitch_token": "oauth:supersecret123",
            "socks5_proxy_url": "socks5h://user:pass@127.0.0.1:1080",
            "online_items": [
                {"id": "el_1", "provider": "elevenlabs", "api_key": "el_key_secret"},
                {"id": "tg_1", "provider": "telegram_silero", "tg_api_hash": "0123456789abcdef0123456789abcdef", "tg_phone": "+380501234567"},
            ],
            "ai_items": [
                {"id": "oa_1", "provider": "openai", "api_key": "sk-openai-secret"},
            ],
        }
        # Plaintext config triggers migration flag on Windows
        loaded_plain, needs_mig = unprotect_config_dict(sample)
        self.assertEqual(loaded_plain["twitch_token"], "oauth:supersecret123")
        self.assertEqual(needs_mig, is_dpapi_available())

        # Protected copy hides all secrets on disk and decrypts back identically
        protected = protect_config_dict(sample)
        if is_dpapi_available():
            self.assertTrue(protected["twitch_token"].startswith(DPAPI_PREFIX))
            self.assertTrue(protected["socks5_proxy_url"].startswith(DPAPI_PREFIX))
            self.assertTrue(protected["online_items"][0]["api_key"].startswith(DPAPI_PREFIX))
            self.assertTrue(protected["online_items"][1]["tg_api_hash"].startswith(DPAPI_PREFIX))
            self.assertTrue(protected["online_items"][1]["tg_phone"].startswith(DPAPI_PREFIX))
            self.assertTrue(protected["ai_items"][0]["api_key"].startswith(DPAPI_PREFIX))
            self.assertEqual(protected["ui_language"], "uk")

        restored, needs_mig_after = unprotect_config_dict(protected)
        self.assertFalse(needs_mig_after)
        self.assertEqual(restored, sample)

    def test_telegram_app_keys_and_session_dpapi_storage(self) -> None:
        from core import telegram_silero as ts

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            keys_file = tmp_dir / "tg_app_keys.json"
            sess_base = tmp_dir / "telegram_silero"
            sess_file = sess_base.with_suffix(".session")
            sess_dpapi = tmp_dir / "telegram_silero.session.dpapi"

            with (
                patch.object(ts, "DATA_DIR", tmp_dir),
                patch.object(ts, "APP_KEYS_FILE", keys_file),
                patch.object(ts, "SESSION_PATH_BASE", sess_base),
                patch.object(ts, "SESSION_FILE", sess_file),
                patch.object(ts, "SESSION_DPAPI_FILE", sess_dpapi),
            ):
                ts.save_default_api_credentials(123456, "abcdef0123456789abcdef0123456789")
                raw_json = json.loads(keys_file.read_text(encoding="utf-8"))
                if is_dpapi_available():
                    self.assertTrue(str(raw_json["api_hash"]).startswith(DPAPI_PREFIX))
                    self.assertNotIn("abcdef0123456789", keys_file.read_text(encoding="utf-8"))
                aid, ahash, src = ts.load_default_api_credentials()
                self.assertEqual((aid, ahash, src), (123456, "abcdef0123456789abcdef0123456789", "app_keys_file"))

                # Session persistence via DPAPI
                mgr = ts.TelegramSileroManager
                self.assertFalse(mgr._has_saved_session())
                mgr._save_protected_session_string("1BVtsOHoDUMMY_SESSION_STRING")
                self.assertTrue(mgr._has_saved_session())
                disk_text = sess_dpapi.read_text(encoding="utf-8")
                if is_dpapi_available():
                    self.assertTrue(disk_text.startswith(DPAPI_PREFIX))
                    self.assertNotIn("DUMMY_SESSION_STRING", disk_text)
                self.assertEqual(unprotect_secret(disk_text), "1BVtsOHoDUMMY_SESSION_STRING")
                mgr._remove_session_files()
                self.assertFalse(mgr._has_saved_session())

    def test_silero_bot_dpapi_session_auto_connect_and_availability(self) -> None:
        from core import telegram_silero as ts
        from core import tts_manager as tm
        from ui import main_window as mw

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sess_base = tmp_dir / "telegram_silero"
            sess_file = sess_base.with_suffix(".session")
            sess_dpapi = tmp_dir / "telegram_silero.session.dpapi"

            fake_cfg = {
                "app_language": "ru",
                "online_items": [
                    {
                        "id": "silero_bot_test",
                        "provider": "silero_bot",
                        "title": "Silero Bot",
                        "enabled": True,
                        "saved_voices": [{"id": "arthas", "description": "Warcraft 3"}],
                    }
                ],
            }

            def _cfg_get(key: str, default=None):
                return fake_cfg.get(key, default)

            with (
                patch.object(ts, "DATA_DIR", tmp_dir),
                patch.object(ts, "SESSION_PATH_BASE", sess_base),
                patch.object(ts, "SESSION_FILE", sess_file),
                patch.object(ts, "SESSION_DPAPI_FILE", sess_dpapi),
                patch.object(ts.telegram_silero, "_connected", False),
                patch.object(ts, "is_telethon_installed", return_value=True),
                patch.object(ts.telegram_silero, "has_effective_credentials", return_value=True),
                patch.object(tm.config, "get", side_effect=_cfg_get),
                patch.object(mw.config, "get", side_effect=_cfg_get),
                patch.object(tm.tts_manager, "is_engine_installed", return_value=False),
            ):
                # 1. No session files -> not detected
                self.assertFalse(ts.telegram_silero.has_saved_session())
                self.assertFalse(ts.telegram_silero.get_cached_status()["session_exists"])

                calls_empty: list = []
                fake_win = SimpleNamespace(
                    _silero_connecting=False,
                    _silero_error="",
                    _rebuild_online_cards=lambda: None,
                    _sync_tts_page_selectors=lambda: None,
                    _silero_fetch_initial_meta=lambda _id: None,
                )
                with patch.object(mw, "run_in_background", side_effect=lambda *args: calls_empty.append(args)):
                    mw.MainWindow._auto_connect_silero_bot(fake_win)  # type: ignore[arg-type]
                self.assertEqual(calls_empty, [])

                # 2. Only DPAPI session file exists (no legacy .session) -> detected everywhere
                ts.TelegramSileroManager._save_protected_session_string("1BVtsOHoDUMMY_DPAPI_ONLY")
                self.assertFalse(sess_file.exists())
                self.assertTrue(sess_dpapi.exists())
                self.assertTrue(ts.telegram_silero.has_saved_session())
                self.assertTrue(ts.telegram_silero.get_cached_status()["session_exists"])

                active = tm.tts_manager.get_available_active_engines(lang_override="ru")
                self.assertIn("online:silero_bot_test", [e.get("id") for e in active])

                calls_dpapi: list = []
                with patch.object(mw, "run_in_background", side_effect=lambda *args: calls_dpapi.append(args)):
                    mw.MainWindow._auto_connect_silero_bot(fake_win)  # type: ignore[arg-type]
                self.assertEqual(len(calls_dpapi), 1)
                self.assertEqual(calls_dpapi[0][1], ts.telegram_silero.connect_existing)
                self.assertTrue(fake_win._silero_connecting)

    def test_silero_history_voice_detection_avoids_speaker_spam(self) -> None:
        from core import telegram_silero as ts
        from ui import main_window as mw

        # 1. extract_latest_voice_from_messages ignores outgoing commands and parses incoming bot replies
        msgs = [
            SimpleNamespace(out=True, raw_text="/speaker wrong_voice"),
            SimpleNamespace(out=False, raw_text="Постороннее сообщение без голоса"),
            SimpleNamespace(out=False, raw_text="Успешно выбран тот же самый спикер: Arthas"),
            SimpleNamespace(out=False, raw_text="Выбранный голос: /speaker hamster_clerk\nНаходится в паке: Хомяки"),
        ]
        self.assertEqual(ts.extract_latest_voice_from_messages(msgs), {"id": "arthas", "name": "arthas"})
        self.assertEqual(
            ts.extract_latest_voice_from_messages([SimpleNamespace(out=False, raw_text="Выбранный голос: /speaker hamster_clerk\nНаходится в паке: Хомяки")]),
            {"id": "hamster_clerk", "name": "Хомяки"},
        )
        self.assertIsNone(ts.extract_latest_voice_from_messages([SimpleNamespace(out=True, raw_text="Успешно выбран спикер: arthas")]))

        # 2. _async_set_speaker reads history silently first and skips /speaker <voice> if already active
        mgr = ts.TelegramSileroManager()
        fake_client = MagicMock()
        fake_client.get_messages = AsyncMock(return_value=[SimpleNamespace(out=False, raw_text="Успешно выбран спикер: arthas")])
        fake_client.send_message = AsyncMock()
        mgr._ensure_ready = AsyncMock(return_value=(fake_client, object(), 123))  # type: ignore[method-assign]

        ok, voice = asyncio.run(mgr._async_set_speaker("arthas", force=False))
        self.assertTrue(ok)
        self.assertEqual(voice, "arthas")
        self.assertEqual(mgr._confirmed_speaker, "arthas")
        fake_client.get_messages.assert_awaited_once()
        fake_client.send_message.assert_not_called()

        # 3. Startup meta fetch schedules silent history read instead of /speaker command
        fake_win = SimpleNamespace()
        scheduled: list = []
        with patch.object(mw, "run_in_background", side_effect=lambda _w, fn, _cb: scheduled.append(fn)):
            mw.MainWindow._silero_fetch_initial_meta(fake_win, "silero_bot_test")  # type: ignore[arg-type]

        self.assertEqual(scheduled, [ts.telegram_silero.get_limits, ts.telegram_silero.get_current_voice_from_history])
        self.assertNotIn(ts.telegram_silero.get_current_voice, scheduled)


if __name__ == "__main__":
    unittest.main()
