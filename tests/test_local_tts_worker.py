import os
import unittest
from unittest.mock import MagicMock, patch

import numpy as np


class LocalTTSWorkerTests(unittest.TestCase):
    def test_subprocess_worker_lifecycle_and_no_qt_import(self) -> None:
        from core.local_tts_worker import LocalTTSWorkerClient

        client = LocalTTSWorkerClient()
        try:
            resp, _ = client._request({"cmd": "ping"}, timeout=15.0, ensure_started=True)
            self.assertTrue(resp.get("ok"))
            self.assertTrue(client.is_running())
            self.assertEqual(client.loaded_engines(), [])
            client.unload("silero")
            client.shutdown()
            self.assertFalse(client.is_running())
        finally:
            client.shutdown()

    def test_tts_manager_worker_dispatch_fallback_and_idle_unload(self) -> None:
        from core.local_tts_worker import LocalTTSWorkerClient, LocalWorkerCrashError
        from core.tts.engines import SileroEngine
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._use_local_worker = True
        mgr._force_local_worker = True
        mgr._remote_loaded_engines = set()
        mgr._silero_cache = {}
        mgr._silero_importers = {}
        mgr._engines = {"silero": SileroEngine(mgr)}
        mgr._local_worker = MagicMock(spec=LocalTTSWorkerClient)

        expected_pcm = np.array([0.1, -0.2, 0.3], dtype=np.float32)
        mgr._local_worker.synthesize.return_value = (expected_pcm, 48000)
        mgr._local_worker.is_running.return_value = True

        with (
            patch.object(mgr, "unload_idle_engines", return_value=0),
            patch.object(mgr, "_current_lang", return_value="uk"),
        ):
            pcm, sr = mgr._synthesize_dispatch("silero", "silero_ua_tetiana", "Привіт", 1.0)
        self.assertEqual(sr, 48000)
        self.assertTrue(np.allclose(pcm, expected_pcm))
        self.assertIn("silero", mgr._remote_loaded_engines)
        mgr._local_worker.synthesize.assert_called_once()

        # Worker IPC crash transparently falls back to in-process adapter
        mgr._local_worker.synthesize.side_effect = LocalWorkerCrashError("pipe broken")
        fallback_pcm = np.array([0.5, 0.5], dtype=np.float32)
        with (
            patch.object(mgr, "unload_idle_engines", return_value=0),
            patch.object(mgr, "_current_lang", return_value="uk"),
            patch.object(SileroEngine, "synthesize", return_value=(fallback_pcm, 48000)) as inproc_synth,
        ):
            pcm_fb, sr_fb = mgr._synthesize_dispatch("silero", "silero_ua_tetiana", "Привіт", 1.0)
        self.assertEqual(sr_fb, 48000)
        self.assertTrue(np.allclose(pcm_fb, fallback_pcm))
        inproc_synth.assert_called_once()

        # Idle unload clears remote engine and shuts down idle worker process
        mgr._remote_loaded_engines.add("silero")
        mgr._engines["silero"]._last_used_monotonic = 1.0
        with patch("core.tts_manager.config.get", return_value="piper"):
            cnt = mgr.unload_idle_engines(max_idle_sec=5.0)
        self.assertEqual(cnt, 1)
        mgr._local_worker.unload.assert_called_with("silero")
        mgr._local_worker.shutdown.assert_called_once()

        # Offscreen mode stays in-process unless forced (keeps existing unit-test mocks intact)
        mgr._force_local_worker = False
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            self.assertFalse(mgr._should_use_local_worker("silero"))
