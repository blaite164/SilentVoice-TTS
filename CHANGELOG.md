# Changelog

All notable changes to **SilentVoice TTS** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.1] - 2026-12-23

### Added
- Expanded offline Screen OCR (`PP-OCRv5`) with multilingual recognition models: Latin multilingual (Polish, Czech, Turkish, German, French, Spanish, and others), CJK (Simplified/Traditional Chinese and Japanese, including vertical `tategaki`), plus Arabic (with RTL normalization), Korean, Hindi/Devanagari, Thai, and Greek (~83 MB full pack).
- Added `gemini-helium` as the primary model for automatic UI locale translation ahead of `gemini-4-hydrogen`.

### Changed
- Filtered deprecated Gemini models below version 3 (`gemini-1.*`, `gemini-2.*`, including `gemini-2.5-*` and `gemini-2.0-*`) and `gemini-helium` out of the AI Proofreading Gemini model selector so only working Gemini 3+ fast models are listed.
- Switched OpenRouter's default AI Proofreading model to `deepseek/deepseek-v4.1-flash` and updated its priority sorting to current DeepSeek and Gemini 3 models.
- Simplified the in-app update button label across all 7 locales and removed the redundant confirmation prompt when cancelling the Windows installer.
- Updated `README.md`, `README.uk.md`, `README.ru.md`, `docs/FAQ.md`, `docs/FAQ.uk.md`, `docs/FAQ.ru.md`, and `SECURITY.md` for `v1.3.0` (Screen OCR `Alt+Shift+Q`, Selected Text Reader `Alt+Shift+X`, Deepgram Aura-2, Local OpenAI-compatible TTS servers, `Alt+Shift` default hotkeys, `10 s` draft retention, and GitHub attestation / `SHA256SUMS.txt` verification details).

### Fixed
- Fixed multilingual OCR detection and decoding edge cases and added unit test coverage in `tests/test_ocr_engine.py`.

## [1.3.0] - 2026-12-13

### Added
- Offline screen text recognition (PP-OCRv5) via `Alt+Shift+Q` supporting mixed Cyrillic and Latin text, tilted box deskewing, SHA-256 model integrity checks, a copy/speak results window, and optional auto-speak mode.
- Selected text and clipboard TTS reader tab (`Alt+Shift+X`) with a dedicated voice, optional link stripping, and automatic pause/resume when speaking your own phrase.
- Google Gemini "Auto (recommended)" cascade mode, reduced unnecessary thinking on supported models, and in-memory caching for repeated LLM spellcheck calls.
- Isolated local TTS worker subprocess for warmup and inference (Silero, Piper, HolosTTS, TeraTTS) to keep the GUI responsive.
- Automatic PyPI wheel updater for `edge-tts` and 114 built-in Edge voice previews.
- Conflict-free `Alt+Shift` default hotkeys (`S` stop, `R` repeat, `G` game mode, `X` read selection, `Q` OCR) with conflict checks, triple-tap Stop to clear the full playback queue (single tap stops only the current phrase), and a drag-to-scroll tab strip.
- Sidebar context menu to hide unused sections or lock always-mini mode, plus 2-level adaptive sidebar height.
- Engine and voice pickers plus an "Apply to all voices" toggle in the voice preset editor.
- Fullscreen-aware non-modal Windows tray error notifications (click to open details) and smooth translucent global tooltips.

### Changed
- Enabled the pure-NumPy Noise Gate by default on noisy local voices; removed the old English Silero model, Groq AI provider, and Gemini TTS online provider (stale config entries are cleaned automatically).
- Restored Z.ai (GLM) models, tuned per-language AI provider order, and separated OpenAI LLM and OpenAI TTS setup guides.
- Tuned two-stage sentence splitting so the first sentence starts playing immediately while following chunks on online voices (Azure, Silero Bot) group larger within rate limits.
- Sped up startup by deferring hidden tabs, heavy imports, and audio device probing.

### Fixed
- Matched MME stream sample rates to WASAPI with prefiltered downsampling to prevent clicks and stuttering on long phrases.
- Rendered button emojis as HiDPI `QIcon`s to avoid Windows DirectWrite clipping, and fixed hover/pressed states in voice preview and cloning guide dialogs.
- Hardened Edge-TTS disconnect retries, immediate cancel on Stop, accurate prefetch timing metrics, and clean worker shutdown.
- Fixed live language switching issues, Polish translations, save-dialog scaling at 130%+ DPI, UI stutter while dragging DSP sliders, startup widget flashes, and cyclic GC crashes in background threads.
- Improved updater release notes rendering, image links, translation speed, and badge icons.

## [1.2.0] - 2026-12-06

### Added
- Language-aware Russian Qwen3-TTS model (`RU-Stress Q8_0`) with automatic Russian stress and homograph resolution (`RUAccent`) and updated Russian demo samples.
- Microsoft Azure TTS (EN, DE, ES, FR) with SSML speaking styles, style intensity, roles, and pitch controls.
- Deepgram Aura-2 TTS (EN, DE, ES, FR) and Local OpenAI-compatible TTS Server support (Kokoro-FastAPI, OpenedAI Speech, AllTalk) with offline presets.
- Online Voice Previews dialog with ~190 built-in voice samples across all 7 languages (including Silero Bot), gender filtering, and external voice gallery links.
- Custom pronunciation replacement dictionary (`WordReplacementsDialog`) preserving typed text in overlay, history, and OBS subtitles while changing spoken TTS output.
- Voice Presets with 1-click switching, global hotkeys, dedicated DSP/style edit dialog, and drag-and-drop reordering.
- Auto-close input mode on inactivity (20 s default when `<= 1` character is typed).
- Automatic `config.json.bak` backup and recovery on startup (preserving corrupted files as `config.corrupted.json`), SHA-256 checksum verification for downloaded runtimes (`omnivoice-runtime`, `whisper.cpp`, `llama.cpp`), and one-click diagnostics export (`.zip` with logs only) in Audio & System.
- External URL confirmation dialog with "Remember my choice", multilingual FAQ & Troubleshooting guides (`docs/FAQ.md`, `docs/FAQ.uk.md`, `docs/FAQ.ru.md`), PR/push CI workflow (`.github/workflows/ci.yml`), pinned `requirements.lock.txt`, and frozen `--verify-imports` checks.

### Changed
- Sorted online TTS and AI spellcheck menus by recommended options per language, placed custom cloned voices at the top of samples lists, updated provider guides (Azure, Deepgram, Fish Audio, ElevenLabs), and opened Telegram Silero Bot directly in the Telegram Mini App with DPAPI auto-connect.

### Fixed
- Prevented `Ctrl+Shift` and `Alt+Shift` hotkeys from triggering Windows keyboard layout switching, fixed a `KeyboardHookManager` ctypes crash, and ignored key-repeat events on held hotkeys.
- Filtered localized Windows Sound Mapper / Primary Sound Driver entries and prioritized `CABLE Input` auto-selection after VB-Cable installation.
- Added per-phrase queue snapshots, smart punctuation-free sentence splitting, Twitch Chat TTS voice list independence from the sidebar gender filter, frozen sample lookup and Fish Audio sync fixes, and scroll preservation when applying voice presets.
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
