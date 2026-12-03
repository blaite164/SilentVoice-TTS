# SilentVoice — FAQ & Troubleshooting

> 🌐 [English](FAQ.md) | [Українська](FAQ.uk.md) | [Русский](FAQ.ru.md)

---

## 1. Friends, Discord, or a game don't hear my TTS voice

1. **Check Virtual Audio Cable:**
   - Open **Audio & System** in SilentVoice and make sure **Virtual Audio Cable** is installed (`CABLE Input (VB-Audio Virtual Cable)`).
   - Set **Output 1 (Virtual Microphone)** in SilentVoice to `CABLE Input (VB-Audio Virtual Cable)` (not `__off__` and not your regular speakers).
2. **Select `CABLE Output` as your mic in Discord / Steam / Game:**
   - In Discord (`Settings → Voice & Video → Input Device`), select `CABLE Output (VB-Audio Virtual Cable)`.
   - Also check Windows **Sound → Recording**: set `CABLE Output` as the **Default Communication Device** if your game uses the Windows default mic.
3. **Discord cuts off or distorts TTS speech:**
   - Disable **Krisp** / aggressive noise suppression and **Echo Cancellation** in Discord if synthesized voices sound muffled or clipped.
4. **Want to hear your own voice and mix your real microphone?**
   - Use **Output 2 (Headphones / Monitor)** for your headphones, and enable **Microphone Mixing** in **Audio & System** to blend your physical mic + TTS into `CABLE Input`.

---

## 2. Hotkeys or typing overlay don't work inside a game

1. **Windows UIPI (Administrator privileges):**
   - If a game, launcher, or Discord runs **as Administrator**, Windows blocks low-level keyboard hooks from non-elevated apps.
   - Keep **"Run as administrator"** enabled in **Audio & System** (default) when playing elevated games.
   - If you prefer running without elevation, disable it or launch with `--no-admin-relaunch`.
2. **Anti-cheat or Exclusive Fullscreen:**
   - Some kernel anti-cheats block external overlay windows on top of **Exclusive Fullscreen** mode. Switch the game to **Borderless Windowed** mode so the SilentVoice overlay stays visible without minimizing the game.
3. **Typing suddenly stopped during combat:**
   - That is **Smart Game Mode** (`Ctrl+Shift+G`) protecting your controls: clicking LMB/RMB or flicking the mouse exits typing mode immediately so `WASD` works, while saving your draft text for ~20 seconds.
   - If you don't want mouse movement/clicks to interrupt typing, turn off **Game Mode** in **Keys & Input**.

---

## 3. Windows SmartScreen or Antivirus warning on the installer

- SilentVoice is an open-source GPL-3.0 project distributed without a commercial EV code-signing certificate, so Windows Defender SmartScreen may show *"Windows protected your PC"* on new releases until enough users download it.
- **How to verify the file safely:**
  1. Download `SilentVoice_Setup_<version>.exe` and `SHA256SUMS.txt` only from the official [GitHub Releases](https://github.com/blaite164/SilentVoice-TTS/releases) or [GitLab Releases](https://gitlab.com/blaite164/silentvoice-tts/-/releases).
  2. Compare the SHA-256 hash in PowerShell:
     ```powershell
     Get-FileHash .\SilentVoice_Setup_1.1.1.exe -Algorithm SHA256
     ```
- SilentVoice collects **zero telemetry** and stores API keys and tokens encrypted via Windows DPAPI. Full details are in [SECURITY.md](../SECURITY.md).

---

## 4. OBS subtitles don't appear or capture the typing overlay

1. Make sure **OBS Subtitles** is enabled in the **OBS Subtitles** tab (default loopback address: `http://127.0.0.1:8765`).
2. Add a **Browser Source** in OBS Studio pointing to that URL (`127.0.0.1` only — never exposed to the public network).
3. To hide the floating SilentVoice typing overlay from OBS Game/Window Capture, enable **Hide overlay from OBS / screen capture** in **On-Screen Text** settings.

---

## 5. Where are settings, logs, and downloaded models stored?

- All user data lives in `%APPDATA%\SilentVoice`:
  - `config.json` — settings (automatically backed up to `config.json.bak`)
  - `logs\` — last 5 timestamped session logs
  - `engines\` — downloaded local TTS models and runtimes (`piper`, `silero`, `omnivoice`, `qwen3_tts`, etc.)
- **How to send a bug report safely:**
  - Open **Audio & System → Diagnostics & Logs** and click **Export diagnostics (.zip)** (or use the crash dialog if the app crashed).
  - The archive includes only logs and OS version — **never** `config.json`, API keys, or Telegram sessions, and automatically masks your Windows username.
