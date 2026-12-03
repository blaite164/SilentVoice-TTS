import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

import core.config as cfg_mod


class ConfigBackupRecoveryTests(unittest.TestCase):
    def test_save_maintains_valid_backup_and_recovers_from_corrupted_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.json"
            bak_path = tmp_dir / "config.json.bak"
            corrupt_path = tmp_dir / "config.corrupted.json"

            with mock.patch.object(cfg_mod, "CONFIG_FILE", cfg_path), mock.patch.object(
                cfg_mod, "DATA_DIR", tmp_dir
            ):
                mgr = cfg_mod.ConfigManager()
                mgr.set("active_engine", "piper")
                mgr.set("hotkey", "F8")
                self.assertTrue(cfg_path.is_file())
                self.assertTrue(bak_path.is_file())

                # Verify .bak holds valid JSON even after corrupting config.json
                cfg_path.write_text("{corrupted_json: [1, 2", encoding="utf-8")

                recovered = cfg_mod.ConfigManager()
                self.assertEqual(recovered.get("active_engine"), "piper")
                self.assertTrue(corrupt_path.is_file())
                self.assertIn("corrupted_json", corrupt_path.read_text(encoding="utf-8"))

                # config.json itself must be restored to valid JSON
                restored_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(restored_disk.get("active_engine"), "piper")

    def test_corrupted_config_without_backup_keeps_corrupted_file_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.json"
            corrupt_path = tmp_dir / "config.corrupted.json"
            cfg_path.write_text("{bad json", encoding="utf-8")

            with mock.patch.object(cfg_mod, "CONFIG_FILE", cfg_path), mock.patch.object(
                cfg_mod, "DATA_DIR", tmp_dir
            ):
                mgr = cfg_mod.ConfigManager()
                self.assertEqual(mgr.get("active_engine"), cfg_mod.DEFAULT_CONFIG["active_engine"])
                self.assertTrue(corrupt_path.is_file())
                self.assertEqual(corrupt_path.read_text(encoding="utf-8"), "{bad json")

    def test_legacy_config_migration_preserves_values_and_migrates_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.json"
            legacy_payload = {
                "ui_language": "uk",
                "active_engine": "online:openai_1",
                "active_voice": "alloy",
                "quick_phrases": [{"id": "custom_1", "title": "Hi", "text": "Hello!", "hotkey": "Alt+1"}],
                "twitch_token": "oauth:legacy_plaintext_token_12345",
                "online_items": [
                    {
                        "id": "openai_1",
                        "provider": "openai",
                        "title": "OpenAI",
                        "api_key": "sk-legacy-plaintext-key",
                        "enabled": True,
                    }
                ],
            }
            cfg_path.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding="utf-8")

            with mock.patch.object(cfg_mod, "CONFIG_FILE", cfg_path), mock.patch.object(
                cfg_mod, "DATA_DIR", tmp_dir
            ):
                mgr = cfg_mod.ConfigManager()
                self.assertTrue(mgr.get("first_run_lang_checked"))
                self.assertEqual(mgr.get("active_engine"), "online:openai_1")
                self.assertEqual(mgr.get("quick_phrases")[0]["text"], "Hello!")
                self.assertEqual(mgr.get("twitch_token"), "oauth:legacy_plaintext_token_12345")
                self.assertEqual(mgr.get("online_items")[0]["api_key"], "sk-legacy-plaintext-key")
                # New defaults added in later versions are present
                self.assertIn("omnivoice_steps", mgr.data)

                on_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertNotEqual(on_disk.get("twitch_token"), "oauth:legacy_plaintext_token_12345")


if __name__ == "__main__":
    unittest.main()
