import time
import unittest
from unittest.mock import patch

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
from core.tts.base import TTSEngineAdapter
from core.tts_manager import tts_manager


class TTSEngineRegistryTests(unittest.TestCase):
    def test_all_local_engines_registered_as_adapters(self) -> None:
        expected = {
            "piper",
            "silero",
            "holos",
            "teratts",
            "kokoro_82m",
            "soprano_1_1",
            "zonos3_mini",
            "qwen3_tts",
            "omnivoice",
        }
        self.assertTrue(expected.issubset(set(tts_manager._engines.keys())))
        for eid in expected:
            eng = tts_manager._engines[eid]
            self.assertIsInstance(eng, TTSEngineAdapter)
            self.assertEqual(eng.engine_id, eid)

    def test_unload_idle_engines_skips_active_and_unloads_stale_inprocess(self) -> None:
        silero_eng = tts_manager._engines["silero"]
        holos_eng = tts_manager._engines["holos"]
        orig_silero = dict(tts_manager._silero_cache)
        orig_holos = tts_manager._holos_model
        orig_ts_silero = silero_eng._last_used_monotonic
        orig_ts_holos = holos_eng._last_used_monotonic
        try:
            tts_manager._silero_cache["dummy.pt"] = object()
            tts_manager._holos_model = object()
            stale_ts = 600.0
            silero_eng._last_used_monotonic = stale_ts
            holos_eng._last_used_monotonic = stale_ts

            base_get = config.get

            def _fake_get(key, default=None):
                if key == "active_engine":
                    return "silero"
                if key == "fallback_engine":
                    return ""
                if key == "twitch_read_viewers":
                    return False
                return base_get(key, default)

            with (
                patch("core.tts.base.time.monotonic", return_value=1000.0),
                patch.object(config, "get", side_effect=_fake_get),
            ):
                unloaded = tts_manager.unload_idle_engines(max_idle_sec=300.0)

            # Silero stays loaded because it is active_engine; Holos gets unloaded
            self.assertEqual(unloaded, 1)
            self.assertIn("dummy.pt", tts_manager._silero_cache)
            self.assertIsNone(tts_manager._holos_model)
        finally:
            tts_manager._silero_cache.clear()
            tts_manager._silero_cache.update(orig_silero)
            tts_manager._holos_model = orig_holos
            silero_eng._last_used_monotonic = orig_ts_silero
            holos_eng._last_used_monotonic = orig_ts_holos


if __name__ == "__main__":
    unittest.main()
