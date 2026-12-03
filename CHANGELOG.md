# Changelog

All notable changes to **SilentVoice TTS** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Automatic `config.json.bak` backup and recovery on startup (`core/config.py`), preserving corrupted files as `config.corrupted.json` instead of silently resetting user settings.
- Manual diagnostics export button (`🩺 Export diagnostics (.zip)`) and logs folder button in **Audio & System** (`core/app_logger.py`, `ui/main_window.py`) across all 7 UI languages.
- SHA-256 verification for downloaded binary runtimes (`omnivoice-runtime`, `whisper.cpp`, `llama.cpp`) via `core/checksums.py`.
- Multilingual FAQ & Troubleshooting guides (`docs/FAQ.md`, `docs/FAQ.uk.md`, `docs/FAQ.ru.md`).
- PR/push CI workflow (`.github/workflows/ci.yml`), pinned dependency constraints (`requirements.lock.txt`), and frozen `--verify-imports` smoke verification in `build_installer.ps1` and `release.yml`.
- Custom pronunciation replacement dictionary (`📖 Dictionary` / `WordReplacementsDialog`) preserving typed text in overlay/history/OBS while substituting words for TTS.
- Collapsible **Voice Presets** dropdown after DSP cards (`core/voice_presets.py`) saving and restoring primary TTS, voice, DSP, and engine style parameters.
- Per-phrase queue snapshot (`speak()`) and smart punctuation-free long-chunk splitting (`split_into_sentences_punct`).
- Microsoft Azure TTS provider (`AzureSettingsDialog`, SSML speaking styles/intensity/roles & pitch) filtered automatically to style-capable languages.

### Fixed
- Fixed truncated video preview markdown and Download badge hex colors in `README.md` and `README.ru.md`.

## [1.1.1] - 2026-12-02

### Added
- First-run language confirmation/picker with OS autodetection and AI translation across 30+ installer languages.

### Fixed
- Kept OBS blinking cursor inline on multi-line subtitles.
- Ignored orphaned `lms.exe` stubs when LM Studio is uninstalled (`core/local_llm.py`).
- Aligned VB-Cable install button layout with FFmpeg button in **Audio & System**.
- Applied script transliteration consistently across all local TTS models and preserved text opacity on color emoji glyphs.

## [1.1.0] - 2026-11-30

### Added
- Quick OmniVoice seed controls, Voice Design attributes, and sentence-scoped Whisper reference transcription.
- Non-modal Blaite easter egg window with looping audio routed strictly to speakers/headphones.
- Smooth live volume scaling with soft limiter (`core/audio_router.py`).
- Multi-line emoji-safe OBS subtitle animations and `Tab` autocomplete for reaction commands.

### Fixed
- Prevented elevated installer from terminating itself (`taskkill` without `/T`) and suppressed false crash dialogs after auto-updates or recovered UI freezes.
- Clamped combo box popups and window pickers within screen `availableGeometry`.
- Deferred `noisereduce`/PyTorch import until denoising is actually enabled.

## [1.0.3] - 2026-11-25

### Added
- Built-in Opus `.ogg` voice samples for ZONOS3-Mini (7 languages), Kokoro-82M (16 voices), and Soprano-1.1-80M.
- Automatic GPU/CPU backend selection without manual device dropdowns.

### Fixed
- Eliminated cross-thread `shiboken6` `QObject` lifetime races in background UI tasks and VB-Cable installation.
- Excluded `KeyboardInterrupt`/`SystemExit` and non-fatal handled COM exceptions from crash reporting.

## [1.0.0] - 2026-11-23

### Added
- Initial public release of **SilentVoice TTS**: game-safe zero-focus overlay typing, Smart Game Mode, local CPU/GPU TTS engines (Piper, Silero, HolosTTS, TeraTTS, Kokoro-82M, Soprano-1.1, ZONOS3-Mini, Qwen3-TTS, OmniVoice), cloud TTS providers, AI typo correction, Twitch chat TTS, OBS lip-sync subtitles, 3-channel audio mixer, VBAN streaming, and DPAPI secret encryption.
