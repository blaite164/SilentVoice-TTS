<div align="center">

# SilentVoice TTS

Type to speak through a virtual microphone in Discord, voice calls, games, and live streams on Windows.

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)](#system-requirements)
[![TTS](https://img.shields.io/badge/TTS-Local%20%26%20Cloud%20AI-8A2BE2?style=for-the-badge)](#voice-and-tts-engine)
[![OBS Ready](https://img.shields.io/badge/OBS-Lip--Sync%20Subtitles-302E31?style=for-the-badge&logo=obsstudio&logoColor=white)](#obs-subtitles-with-lip-sync)
[![Audio](https://img.shields.io/badge/Audio-Virtual%20Cable%20%26%20VBAN-2EA44F?style=for-the-badge)](#audio-routing-and-system)

Language: **English** | [Українська](README.uk.md) | [Русский](README.ru.md)

Docs: [FAQ & Troubleshooting](docs/FAQ.md) · [Privacy & Security](SECURITY.md) · [Changelog](CHANGELOG.md)

Sections: [Features](#features) · [TTS engines](#tts-engines-at-a-glance) · [Quick start](#quick-start) · [System requirements](#system-requirements) · [Privacy](#privacy-and-security) · [FAQ](#frequently-asked-questions)

<p align="center">
  <a href="https://github.com/blaite164/SilentVoice-TTS/releases/latest">
    <img alt="Download" src="https://img.shields.io/github/downloads/blaite164/SilentVoice-TTS/total?style=for-the-badge&label=Download&color=2EA44F&logo=github&logoColor=white">
  </a>
</p>

</div>

> Озвучка тексту для німих людей у реальному часі | Бесплатная озвучка текста для немых людей

SilentVoice TTS is a free, open-source Windows text-to-speech virtual microphone built for non-verbal people, people with speech difficulties, gamers, and VTubers. When you press a hotkey and type, the app converts your text into speech and sends it directly to Discord voice channels, in-game voice chat, or OBS without a physical microphone. It runs over fullscreen and borderless games without stealing window focus, pairs combat panic-cancel with one-click offline CPU and GPU voice-cloning engines, supports 7 UI languages (EN, UK, RU, DE, ES, FR, PL) plus lip-synced OBS subtitles, and collects zero telemetry.

## Video overview

This walkthrough covers installation, local and cloud TTS models, AI typo correction, Twitch chat integration, and animated OBS subtitles:

<div align="center">

[![SilentVoice video overview](https://img.youtube.com/vi/Bnoijm_mtqk/maxresdefault.jpg)](https://youtu.be/Bnoijm_mtqk)

*Click the preview above to watch the overview on YouTube*

</div>

## TTS engines at a glance

| Tier | Supported engines | Hardware and setup | Best for |
| :--- | :--- | :--- | :--- |
| Offline CPU and local servers | Piper, Silero, HolosTTS (UK), TeraTTS (RU), Kokoro-82M, Soprano-1.1, Local OpenAI-compatible TTS servers (Kokoro-FastAPI, OpenedAI Speech, AllTalk) | Any x64 CPU or self-hosted endpoint, 1-click model install | Fast speech without internet, GPU, or API keys |
| Offline GPU voice cloning | OmniVoice, Qwen3-TTS (with RU-Stress + RUAccent for RU), ZONOS3-Mini | NVIDIA GPU with CUDA recommended | Starter voice packs (EN/UK/RU), custom samples, OmniVoice Voice Design |
| Cloud and API | Edge TTS (free, 1-click), Microsoft Azure TTS, Deepgram Aura-2, OpenAI, ElevenLabs, Google Cloud, Fish Audio, Telegram Silero | Internet connection, in-app API guides | Natural cloud voices, SSML speaking styles (Azure), automatic fallback |

## Features

### Voice and TTS engine

- Local offline TTS models install in one click inside the app, with progress tracking, automatic mirrors, and proxy fallback, and run inside an isolated worker subprocess so the interface stays responsive during warmup and synthesis.
- GPU voice cloning supports starter voice packs (EN, UK, RU), custom audio samples, and OmniVoice Voice Design (gender, age, pitch, accent, and whisper).
- Edge TTS installs in one click (with automatic PyPI wheel updates and 114 built-in previews). Cloud options also include Microsoft Azure TTS (SSML speaking styles, intensity, roles, pitch), Deepgram Aura-2, OpenAI, ElevenLabs, Google Cloud, Fish Audio, Telegram Silero, and local OpenAI-compatible TTS servers (`Kokoro-FastAPI`, `OpenedAI Speech`, `AllTalk`), with ~190 built-in online voice previews.
- Set a primary and fallback TTS engine (the app switches automatically if the primary fails), apply real-time DSP audio filters (including a pure-NumPy Noise Gate enabled by default on noisy local voices), and save complete combinations as one-click Voice Presets with optional global hotkeys.
- A custom pronunciation replacement dictionary lets you adjust how slang, game terms, or nicknames sound while keeping your original text in the overlay, history, and OBS subtitles.
- The speech cache keeps up to ~1,000 recent generations for instant replay and stores frequently repeated phrases permanently, with sidebar filters by language and speaker gender.

### AI orthography (typo and grammar fixer)

Before text reaches the TTS engine, an LLM fixes spelling mistakes, typos, and missing punctuation. You can connect cloud AI providers (including Google Gemini with "Auto (recommended)" cascade mode, OpenAI, DeepSeek, Z.ai, and others with built-in guides) or run offline via Ollama, LM Studio, or llama.cpp. The app reduces unnecessary thinking delays on supported models, caches repeated spellcheck requests in memory, supports primary and fallback LLMs, and lets you edit the correction system prompt to match how you talk.

### Screen OCR and selected text reader

- Offline screen text recognition (PP-OCRv5) captures any screen region with <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>Q</kbd> and reads mixed Cyrillic and Latin text (including tilted boxes), letting you copy or speak the result or enable auto-speak without opening the results window.
- Selected text and clipboard reader (<kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>X</kbd>) speaks highlighted text with a dedicated voice and optional link stripping, and pauses automatically if you speak your own phrase until your line finishes.

### Twitch chat integration

Connect your Twitch channel via token auth using the guided in-app instructions. Assign separate TTS engines and voices to custom chat commands (such as `!t`), choose which messages get read aloud, enable auto-voicing for your own chat messages, and route your speech and Twitch chat TTS to different audio channels or a second PC over VBAN.

### Quick phrases and soundboard

Bind frequently used text phrases to any keyboard shortcut, pre-render them to `.wav` for zero-delay playback, or load custom `.mp3` and audio files as a soundboard. You can browse previously spoken phrases, replay them in one click, save them to Quick Phrases, or export them as audio clips.

### Game-safe hotkeys and input modes

- Press <kbd>Ctrl</kbd> + <kbd>Space</kbd> (customizable) to type directly over fullscreen or borderless games without stealing window focus or minimizing the game.
- Conflict-free <kbd>Alt</kbd> + <kbd>Shift</kbd> defaults cover playback and utilities: <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>S</kbd> stops the current phrase (triple-tap clears the entire queue), <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>R</kbd> repeats the last phrase, <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>X</kbd> reads selected text, and <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>Q</kbd> runs screen OCR.
- Conversation Mode keeps input active after pressing <kbd>Enter</kbd>, so you can hold a back-and-forth conversation without pressing the hotkey before every message (disabled by default; toggle in settings or with <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>Space</kbd>). An optional inactivity timer (20 s default) exits input mode automatically if virtually nothing was typed.
- Optional sound cues mark the start and end of text input, with adjustable volume (`0-200%`) and a preview button.
- Smart Game Mode detects active games automatically while leaving browsers, media players, and Discord untouched (toggle anytime with <kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>G</kbd>). Clicking LMB/RMB or making a sharp mouse flick while typing exits capture immediately so `WASD` movement stays responsive, and holds your unfinished text for 20 seconds (configurable) until combat ends.

### On-screen text and chat mirroring

- Pick from three overlay styles: floating transparent text with a subtle purple oval indicator, text inside a dark bordered frame, or a resizable multi-line input window that remembers its dimensions and adds compact Repeat, Stop, and Speak buttons.
- Every style supports optional mouse dragging, custom colors and outlines, live preview, an OBS visibility toggle, and accidental-close draft recovery (10 s default, configurable).
- Spoken messages can be mirrored automatically to your Twitch chat.

### OBS subtitles with lip-sync

Connect animated subtitles to OBS through a Browser Source on the local loopback port (`http://127.0.0.1:8765`). The default letter-by-letter reveal matches the exact duration of the spoken TTS audio. You can combine entrance and idle animations, pick from 4 blinking cursor styles, enable live typing preview, or edit `index.html` and `style.css` directly in the built-in browser configurator.

### Audio routing and system

- Virtual Audio Cable and FFmpeg install in one click directly from the app.
- The 3-channel audio mixer provides separate sliders for Virtual Cable output (Discord, games, OBS), local headphone monitoring (switches automatically when plugging or unplugging headphones mid-playback), and microphone mixing (blends your physical mic and SilentVoice into one virtual mic).
- VBAN streams TTS audio over your local network to a second streaming PC.
- The app detects your OS language automatically; if a language is not built in yet, an auto-translated welcome window lets you translate the interface via AI or add a localization file. Right-clicking the sidebar hides unused sections or locks mini mode, and the sidebar adapts automatically to smaller window heights. Built-in `!` help buttons, translucent tooltips, fullscreen-aware tray error notifications, system tray controls, Windows autostart, automatic `config.json.bak` recovery, selective settings import/export, and one-click `.zip` diagnostics export complete the setup.

## Quick start

1. Run the SilentVoice installer and open the app. A 3-step welcome guide walks you through initial setup.
2. Open **Voice & TTS**, install a local TTS engine (such as Piper) or Edge TTS in one click, and pick a voice.
3. Open **Audio & System**, install Virtual Audio Cable in one click, and select `CABLE Output (VB-Audio Virtual Cable)` as your microphone in Discord or your game. Turn off Discord Krisp / aggressive noise suppression if synthesized voices sound clipped.
4. Press <kbd>Ctrl</kbd> + <kbd>Space</kbd>, type a message, and press <kbd>Enter</kbd> to speak.

## System requirements

| Component | Minimum | Recommended |
| :--- | :--- | :--- |
| OS | Windows 10 (64-bit) | Windows 10 / 11 (64-bit) |
| CPU | Dual-core x64 (for Cloud & CPU TTS) | Quad-core+ x64 |
| GPU | Integrated graphics | NVIDIA GPU with CUDA (for Voice Cloning & local LLMs) |
| RAM | 4 GB | 8-16 GB |
| Audio | Any sound card | Virtual Audio Cable (1-click install inside app) |

## Privacy and security

SilentVoice TTS contains zero telemetry, analytics, or advertising SDKs. Offline TTS models and local LLMs process text entirely on your machine after download, while cloud TTS and AI providers remain opt-in.

All local credentials (API keys, Twitch OAuth token, proxy passwords, and Telegram sessions) are encrypted at rest via Windows DPAPI (`CryptProtectData`). GitHub Releases include Build Provenance Attestation and SHA-256 digests on each release page, GitLab Releases ship with `SHA256SUMS.txt`, and downloaded runtimes (`omnivoice-runtime`, `whisper.cpp`, `llama.cpp`) plus offline PP-OCRv5 models are SHA-256 verified before use. Administrator privileges are requested by default only so global hotkeys work over elevated games under Windows UIPI and VB-Cable can install cleanly; you can turn elevation off in **Audio & System** or launch with `--no-admin-relaunch`. Diagnostic `.zip` exports include only session logs and OS version, omit `config.json` and secrets, and mask your Windows username. See [SECURITY.md](SECURITY.md) for the full policy.

## Frequently asked questions

### How do I make Discord or a game hear my TTS voice?

Install Virtual Audio Cable from **Audio & System**, keep SilentVoice Output 1 set to `CABLE Input (VB-Audio Virtual Cable)`, and select `CABLE Output (VB-Audio Virtual Cable)` as the input device in Discord or Windows Sound settings. Disable Krisp and echo cancellation in Discord if your TTS voice gets cut off.

### Can I use SilentVoice TTS completely free and offline?

Yes. SilentVoice TTS is licensed under GPL-3.0, and local CPU models like Piper, Silero, HolosTTS, TeraTTS, Kokoro-82M, and Soprano-1.1 run locally without API keys or an internet connection after download. Edge TTS is also free with an internet connection.

### Why does typing stop or fail inside some fullscreen games?

Strict anti-cheat tools can block overlays over Exclusive Fullscreen windows, so switching the game to Borderless Windowed mode keeps the overlay visible. If typing stops when you click a mouse button or flick your aim, Smart Game Mode (<kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>G</kbd>) is returning `WASD` control for combat and holds your draft for 20 seconds.

### Why does Windows SmartScreen warn on the installer?

SilentVoice TTS is an open-source project without a commercial EV code-signing certificate. Download `SilentVoice_Setup_<version>.exe` only from official [GitHub Releases](https://github.com/blaite164/SilentVoice-TTS/releases) (verify the SHA-256 digest or Build Provenance Attestation) or [GitLab Releases](https://gitlab.com/blaite164/silentvoice-tts/-/releases) (with `SHA256SUMS.txt`). More troubleshooting steps are in [docs/FAQ.md](docs/FAQ.md).

## The story behind SilentVoice

The idea started while watching VTuber podcasts and live streams, where non-verbal creators and gamers who rely on text-to-speech often had to choose between clunky, robotic free tools and expensive, overly complex setups. Later, a non-verbal viewer reached out asking for a way to have an AI speak for her on stream. That led to building a multilingual desktop app that anyone, even without technical experience, can install in minutes and use daily in games, calls, and streams.

## Support the project

If SilentVoice helps you communicate, stream, or game more comfortably, you can support its development:

- Star this repository to help others find SilentVoice.
- Report bugs or suggest features in [Issues](https://github.com/blaite164/SilentVoice-TTS/issues).
- Support the developer financially:
  - Bank card (Visa / Mastercard): [Donatello](https://donatello.to/B1M)
  - PayPal (International): [Ko-fi](https://ko-fi.com/b1m164/tip)
  - Cryptocurrency (Worldwide): [Crypto wallets](https://b1m164.notion.site/Donate-via-cryptocurrency-3f6eff284d6780289505cfaa2b43f748)

## License

This project is licensed under the [GNU General Public License v3.0](LICENSE).

<p align="center">
  <a href="https://github.com/blaite164/SilentVoice-TTS/releases/latest">
    <img alt="Download" src="https://img.shields.io/github/downloads/blaite164/SilentVoice-TTS/total?style=for-the-badge&label=Download&color=2EA44F&logo=github&logoColor=white">
  </a>
</p>
