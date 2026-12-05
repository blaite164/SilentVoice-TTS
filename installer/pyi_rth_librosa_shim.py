"""Lightweight frozen runtime shim for librosa.resample using scipy.signal.

Eliminates the ~128 MB numba/llvmlite/librosa/sklearn dependency chain that was
pulled in solely for a single `librosa.resample(..., orig_sr=sr, target_sr=24000)`
call in `holos.models.VoiceEncoder.preprocess_audio`.
"""

import importlib.machinery
import importlib.util
import sys
import types
from fractions import Fraction


def _resample_scipy(y, orig_sr: float, target_sr: float, axis: int = -1):
    import numpy as np
    from scipy.signal import resample_poly

    arr = np.asarray(y, dtype=np.float32)
    if float(orig_sr) == float(target_sr):
        return arr
    ratio = Fraction(float(target_sr) / float(orig_sr)).limit_denominator(1000)
    resampled = resample_poly(arr, ratio.numerator, ratio.denominator, axis=axis)
    return np.asarray(resampled, dtype=np.float32)


def _install_librosa_shim() -> None:
    if "librosa" not in sys.modules:
        mod = types.ModuleType("librosa")
        mod.__spec__ = importlib.machinery.ModuleSpec("librosa", None)
        mod.__version__ = "0.10.2"
        mod.__path__ = []

        def resample(
            y,
            *,
            orig_sr: float,
            target_sr: float,
            res_type: str = "soxr_hq",
            fix: bool = True,
            scale: bool = False,
            axis: int = -1,
            **kwargs,
        ):
            _ = (res_type, fix, scale, kwargs)
            return _resample_scipy(y, orig_sr, target_sr, axis=axis)

        mod.resample = resample
        sys.modules["librosa"] = mod

    # transformers>=5.x audio_utils executes `import soxr` whenever `is_librosa_available()` is True
    if "soxr" not in sys.modules and importlib.util.find_spec("soxr") is None:
        soxr_mod = types.ModuleType("soxr")
        soxr_mod.__spec__ = importlib.machinery.ModuleSpec("soxr", None)
        soxr_mod.__version__ = "0.5.0"

        def soxr_resample(x, in_rate: float, out_rate: float, quality: str = "HQ"):
            _ = quality
            return _resample_scipy(x, in_rate, out_rate, axis=0)

        soxr_mod.resample = soxr_resample
        sys.modules["soxr"] = soxr_mod


_install_librosa_shim()
