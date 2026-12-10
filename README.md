<div align="center">

# SilentVoice

Type to speak in voice calls, multiplayer games, and live streams without a microphone.

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)](#system-requirements)
[![TTS](https://img.shields.io/badge/TTS-Local%20%26%20Cloud%20AI-8A2BE2?style=for-the-badge)](#voice-and-tts-engine)
[![OBS Ready](https://img.shields.io/badge/OBS-Lip--Sync%20Subtitles-302E31?style=for-the-badge&logo=obsstudio&logoColor=white)](#obs-subtitles-with-lip-sync)
[![Audio](https://img.shields.io/badge/Audio-Virtual%20Cable%20%26%20VBAN-2EA44F?style=for-the-badge)](#audio-routing-and-system)

Language: **English** | [Українська](README.uk.md) | [Русский](README.ru.md)

Docs: [FAQ & Troubleshooting](docs/FAQ.md) · [Privacy & Security](SECURITY.md) · [Changelog](CHANGELOG.md)

<p align="center">
  <a href="https://gitlab.com/blaite164/silentvoice-tts/-/releases/permalink/latest">
    <img alt="Download" src="https://img.shields.io/github/downloads/blaite164/silentvoice-tts/total?style=for-the-badge&label=Download&color=2EA44F&logo=windows&logoColor=white">
  </a>
</p>

</div>

> Озвучка тексту для німих людей у реальному часі | Бесплатная озвучка текста для немых людей

If you cannot or prefer not to use a microphone, SilentVoice speaks what you type in voice calls, multiplayer games, and live streams. Built for non-verbal people, people with speech difficulties, VTubers, and gamers who communicate by text, it works over fullscreen and borderless games without stealing window focus or interrupting gameplay. It pairs game-safe typing and combat panic-cancel with one-click local neural and voice-cloning engines (OmniVoice, Qwen3-TTS, ZONOS3-Mini, HolosTTS, Piper), 7 UI languages, and lip-synced OBS subtitles.

## Video overview

This walkthrough covers installation, local and cloud TTS models, AI typo correction, Twitch chat integration, and animated OBS subtitles:

<div align="center">

[![SilentVoice video overview](https://img.youtube.com/vi/Bnoijm_mtqk/maxresdefault.jpg)](https://youtu.be/Bnoijm_mtqk)

*Click the preview above to watch the overview on YouTube*

</div>

## Features

### Voice and TTS engine

- Local offline TTS models install in one click inside the app, with progress tracking, automatic mirrors, and proxy fallback.
  - Each language comes with fast local CPU models (with voice previews) and GPU voice-cloning models (OmniVoice, Qwen3-TTS, ZONOS3-Mini).
  - GPU voice cloning supports starter voice packs (EN / UK / RU), custom audio samples, and built-in OmniVoice Voice Design (gender, age, pitch, accent, and whisper).
- Edge TTS installs in one click, and 6+ cloud TTS services connect via API with step-by-step in-app guides for getting API keys.
- You can set a primary and fallback TTS engine (the app switches over automatically if the primary fails) and apply real-time DSP audio filters.
- The speech cache stores up to ~1,000 recent generations for playback without regenerating, and keeps frequently repeated phrases permanently.
- Available voices can be filtered by language and speaker gender directly from the sidebar.

### AI orthography (typo and grammar fixer)

Before text reaches the TTS engine, an LLM fixes spelling mistakes, typos, and missing punctuation. You can connect 7+ cloud AI providers (with built-in API guides) or run completely offline via Ollama, LM Studio, or llama.cpp. The app supports primary and fallback LLMs and lets you edit the correction system prompt to match your speaking style.

### Twitch chat integration

Connect your Twitch channel via token auth using the guided in-app instructions. You can assign specific TTS engines and voices to custom chat commands (such as `!t`), choose what gets read aloud, enable auto-voicing for your own chat messages, and route your own speech and Twitch chat TTS to separate audio channels or PCs over VBAN.

### Quick phrases and soundboard

Bind frequently used text phrases to any keyboard shortcut, pre-render them to `.wav` for playback without delay, or load custom `.mp3` and audio files as a soundboard. You can also browse previously spoken phrases, replay them in one click, save them to Quick Phrases, or export them as permanent audio clips.

### Game-safe hotkeys and input modes

- Press <kbd>Ctrl</kbd> + <kbd>Space</kbd> (customizable) to type directly over fullscreen or borderless games without stealing window focus or minimizing the game.
- Conversation Mode keeps input active after pressing <kbd>Enter</kbd>, so you can carry on a back-and-forth conversation without pressing the hotkey every time (disabled by default; toggle in settings or with <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>Space</kbd>).
- Optional sound cues mark the start and end of text input, with adjustable volume (`0–200%`) and a preview button.
- Game Mode detects active games automatically (leaving browsers, media players, and Discord untouched) and toggles anytime via <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>G</kbd>. Clicking LMB/RMB or making a sharp mouse flick while typing stops capture immediately so `WASD` movement keys stay responsive, and saves your unfinished text for 20 seconds (configurable) so you can finish typing after combat.

### On-screen text and chat mirroring

- Pick from three overlay styles: floating transparent text with a subtle purple oval indicator, text inside a dark bordered frame, or a resizable multi-line input window that remembers its dimensions and includes compact Repeat, Stop, and Speak buttons.
- Every style supports optional mouse dragging, custom colors and outlines, live preview, an OBS visibility toggle, and accidental-close draft recovery (5 s default, configurable) so closing input by mistake keeps your unfinished text.
- Spoken messages can be mirrored automatically to your Twitch chat.

### OBS subtitles with lip-sync

Connect animated subtitles to OBS through Browser Source on a local port. The default letter-by-letter reveal adjusts its speed to match the exact duration of the spoken TTS audio. You can combine entrance and idle animations, pick from 4 blinking cursor styles, enable live typing preview, or edit `index.html` and `style.css` directly. A built-in web configurator opens in your browser so you can tweak animations, preview them live, and save settings back to SilentVoice.

### Audio routing and system

- Virtual Audio Cable and FFmpeg install in one click directly from the app.
- The 3-channel audio mixer gives you separate sliders for Virtual Cable output (Discord, games, OBS), local headphone monitoring (switches automatically if you plug or unplug headphones mid-playback), and microphone mixing (combines your real mic and SilentVoice into one virtual mic).
- VBAN streams TTS audio over your local network to a second streaming PC.
- The app detects your OS language automatically. If your language is not built in yet, an auto-translated welcome window lets you translate the whole UI via AI or add your own language file. The interface also includes contextual `!` help buttons, hover tooltips, system tray controls, Windows autostart, and selective settings import/export.

## Quick start

1. Run the SilentVoice installer and launch the app. A 3-step welcome guide appears on first launch.
2. Open Voice & TTS, install a local TTS engine or Edge TTS in one click, and pick a voice.
3. Install Virtual Audio Cable under Audio & System, select it as your microphone in Discord or a game, press <kbd>Ctrl</kbd> + <kbd>Space</kbd>, type, and press <kbd>Enter</kbd>.

## System requirements

| Component | Minimum | Recommended |
| :--- | :--- | :--- |
| OS | Windows 10 (64-bit) | Windows 10 / 11 (64-bit) |
| CPU | Dual-core x64 (for Cloud & CPU TTS) | Quad-core+ x64 |
| GPU | Integrated graphics | NVIDIA GPU with CUDA (for Voice Cloning & local LLMs) |
| RAM | 4 GB | 8-16 GB |
| Audio | Any sound card | Virtual Audio Cable (1-click install inside app) |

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
    <img alt="Download" src="https://img.shields.io/github/downloads/blaite164/SilentVoice-TTS/total?style=for-the-badge&label=Download&color=2EA44F&logo=windows&logoColor=white">
  </a>
</p>
