# Security policy and privacy overview

Back to: [README](README.md) · [FAQ & Troubleshooting](docs/FAQ.md) · [Changelog](CHANGELOG.md)

This document explains how **SilentVoice TTS** handles privileges, local secrets, integrity checks, and network connections.

## 1. Administrator privileges (optional, Windows UIPI)

By default, SilentVoice requests elevation via standard Windows UAC (`run_as_admin: true`).

Elevation is used for two Windows operations:

- Windows UIPI (User Interface Privilege Isolation) blocks low-level global keyboard hooks (`WH_KEYBOARD_LL`) from capturing hotkeys and overlay typing while a game, anti-cheat launcher, or Discord window running as administrator has focus.
- One-click installation of the VB-Audio Virtual Cable driver requires administrator rights.

You can run SilentVoice without administrator rights at any time by disabling **"Run as administrator"** in **Audio & System** settings (`"run_as_admin": false`) or launching with `--no-admin-relaunch`. All non-elevated applications (browsers, standard games, Discord without admin mode) continue to work normally without elevation.

## 2. Local secret storage (Windows DPAPI)

All sensitive credentials stored locally by SilentVoice are encrypted at rest using **Windows DPAPI** (`CryptProtectData` / `CryptUnprotectData`, scoped to the current Windows user account) via [`core/secret_store.py`](core/secret_store.py):

- Cloud TTS and AI API keys (`online_items`, `ai_items`)
- Twitch IRC OAuth token (`twitch_token`)
- Custom HTTP/SOCKS5 proxy URLs (which may contain embedded `user:pass@` credentials)
- Telegram API Hash (`tg_app_keys.json`) and Telethon session (`telegram_silero.session.dpapi`, stored as a DPAPI-encrypted `StringSession` rather than a plaintext `.session` SQLite database)

Existing plaintext secrets from earlier versions are automatically migrated to DPAPI on first load. Portable settings exports ([`core/settings_transfer.py`](core/settings_transfer.py)) strip all credential fields unless the user explicitly opts in.

## 3. Integrity, backups, and diagnostics privacy

- **Release verification:** GitHub Releases include Build Provenance Attestation (`actions/attest-build-provenance@v2`) and SHA-256 digests for `SilentVoice_Setup_<version>.exe`, while GitLab Releases also publish `SHA256SUMS.txt`.
- **Downloaded runtimes and OCR models:** Binary runtimes (`omnivoice-runtime`, `whisper.cpp`, `llama.cpp`) and offline PP-OCRv5 models are verified against expected SHA-256 checksums via [`core/checksums.py`](core/checksums.py).
- **Config recovery:** SilentVoice writes an automatic `config.json.bak` backup; if `config.json` is damaged on startup, the broken file is preserved as `config.corrupted.json` and settings restore from backup.
- **External link confirmation:** Buttons opening external provider pages display the target URL and ask for confirmation before launching your browser.
- **Diagnostics `.zip` exports:** Manual exports from **Audio & System** and crash reports include only session logs and OS version, exclude `config.json`, API keys, and Telegram sessions, and mask the Windows username.

## 4. Network connections and local ports

SilentVoice contains zero telemetry, analytics, or advertising SDKs. All external network access is feature-driven and optional:

| Feature | Destination / Port | Default State | How to Disable |
| :--- | :--- | :--- | :--- |
| Local TTS (`Piper`, `Silero`, `HolosTTS`, `TeraTTS`, `Kokoro-82M`, `Soprano-1.1`, `OmniVoice`, `Qwen3-TTS`, `ZONOS3-Mini`) | 100% offline after one-time model download (Hugging Face / Silero / GitHub) | Off until downloaded | Do not download or delete model in **Voice & TTS** |
| Local OpenAI-compatible TTS server | User-configured `127.0.0.1` or LAN endpoint | Off | Do not select Local TTS Server |
| Offline Screen OCR (`PP-OCRv5`) | 100% offline after one-time SHA-256 verified model download | Off | Keep **Screen OCR** unchecked |
| Cloud TTS (`Edge TTS`, `Microsoft Azure TTS`, `Deepgram Aura-2`, `OpenAI`, `ElevenLabs`, `Google Cloud`, `Fish Audio`, `Telegram Silero`) | Respective provider APIs (sends text to synthesize speech) | Opt-in (`Edge TTS` default if selected) | Select a local offline TTS engine |
| Edge-TTS auto-updater | PyPI (`pypi.org`) wheel metadata and download when Edge TTS is used | Active when Edge TTS is enabled | Select a local offline TTS engine |
| AI Orthography | Configured cloud LLM API or local `127.0.0.1` Ollama / LM Studio / llama.cpp | Off | Keep **AI Orthography** unchecked |
| Twitch Chat Integration | `irc.chat.twitch.tv` (TLS) | Off | Keep Twitch integration disabled |
| OBS Subtitles Server | Local loopback HTTP + WebSocket on `127.0.0.1:8765` (same-origin checked, never exposed to LAN) | On (loopback only) | Uncheck OBS Subtitles in **OBS Subtitles** tab |
| VBAN Network Audio | Outbound UDP audio stream (default port `6980`, user-configured target IP) | Off | Keep VBAN disabled in **Audio & System** |
| Auto-Update Check | GitHub / GitLab Releases API (HTTPS), with SHA-256 / attestation verification on downloads | On | Uncheck **Auto-check updates** in **Audio & System** |
| Download Proxy Bypass | Optional mirror/proxy fallback when downloading models in restricted networks | On for downloads | Uncheck proxy bypass in **Voice & TTS** |

## 5. Reporting a vulnerability

If you discover a security issue in SilentVoice TTS, please report it via GitHub Issues (for non-sensitive bugs) or contact the maintainer directly before public disclosure so it can be fixed promptly.
