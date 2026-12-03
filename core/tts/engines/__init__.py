"""
core/tts/engines — Адаптери локальних та онлайн TTS-рушіїв SilentVoice.
"""

from .holos import HolosEngine
from .llama_group import LlamaGroupEngine
from .omnivoice import OmniVoiceEngine
from .piper import PiperEngine
from .silero import SileroEngine, _get_torch
from .teratts import TeraTTSEngine

__all__ = [
    "HolosEngine",
    "LlamaGroupEngine",
    "OmniVoiceEngine",
    "PiperEngine",
    "SileroEngine",
    "TeraTTSEngine",
    "_get_torch",
]
