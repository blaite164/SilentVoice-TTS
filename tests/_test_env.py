"""
tests/_test_env.py — Ідемпотентна ізоляція тестового середовища SilentVoice TTS.

Працює однаково як при `python -m unittest discover -s tests` (коли `tests/__init__.py`
не імпортується автоматично), так і при `python -m unittest tests.<module>`.
"""

from __future__ import annotations

import atexit
import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def install_test_isolation() -> None:
    if getattr(sys, "_sv_test_env_installed", False):
        return
    setattr(sys, "_sv_test_env_installed", True)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv[:1])
        app.setQuitOnLastWindowClosed(False)
        setattr(sys, "_sv_test_qapp", app)
    except Exception:
        pass

    tmp_dir = Path(tempfile.mkdtemp(prefix="sv_unittest_"))
    setattr(sys, "_sv_test_tmp_dir", tmp_dir)

    def _cleanup() -> None:
        try:
            import core.config as _cfg_mod

            with _cfg_mod.config._lock:
                if _cfg_mod.config._save_timer is not None:
                    _cfg_mod.config._save_timer.cancel()
                    _cfg_mod.config._save_timer = None
        except Exception:
            pass
        shutil.rmtree(tmp_dir, ignore_errors=True)

    atexit.register(_cleanup)

    import core.config as cfg_mod

    with cfg_mod.config._lock:
        if cfg_mod.config._save_timer is not None:
            cfg_mod.config._save_timer.cancel()
            cfg_mod.config._save_timer = None
        cfg_mod.CONFIG_FILE = tmp_dir / "config.json"
        cfg_mod.config._data = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)

    try:
        from core.win_api import KeyboardHookManager

        KeyboardHookManager.start = lambda self: None  # type: ignore[method-assign]
    except Exception:
        pass

    try:
        from core.obs_server import OBSSubtitleServer

        OBSSubtitleServer.start = lambda self, port=8765: None  # type: ignore[method-assign]
    except Exception:
        pass

    try:
        from core.audio_router import DualAudioRouter

        DualAudioRouter.prewarm_monitor_device = lambda self: None  # type: ignore[method-assign]
    except Exception:
        pass

    try:
        from ui.theme_canvas import _EasterEggAudioPlayer

        _EasterEggAudioPlayer._open_stream = staticmethod(lambda *args, **kwargs: None)  # type: ignore[method-assign]
    except Exception:
        pass

    try:
        from core.tts_manager import TTSEngineManager, tts_manager

        with tts_manager._warmup_lock:
            if tts_manager._warmup_timer is not None:
                tts_manager._warmup_timer.cancel()
                tts_manager._warmup_timer = None
        TTSEngineManager.schedule_smart_warmup = lambda self, delay_sec=2.5, reason="startup", _retry=0: None  # type: ignore[method-assign]
    except Exception:
        pass

    import unittest

    orig_do_cleanups = unittest.TestCase.doCleanups

    def _isolated_do_cleanups(self) -> None:
        orig_do_cleanups(self)
        try:
            qtw = sys.modules.get("PySide6.QtWidgets")
            if qtw is not None:
                app = qtw.QApplication.instance()
                if app is not None:
                    app.setQuitOnLastWindowClosed(False)
                    setattr(sys, "_sv_test_qapp", app)
                    app.processEvents()
        except Exception:
            pass

    unittest.TestCase.doCleanups = _isolated_do_cleanups  # type: ignore[method-assign]


install_test_isolation()
