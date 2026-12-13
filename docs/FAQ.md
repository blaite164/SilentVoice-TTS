# SilentVoice TTS FAQ and troubleshooting

Language: **English** | [Українська](FAQ.uk.md) | [Русский](FAQ.ru.md)

Back to: [README](../README.md) · [Privacy & Security](../SECURITY.md) · [Changelog](../CHANGELOG.md)

## 1. Friends, Discord, or a game cannot hear my TTS voice

1. Open **Audio & System** in SilentVoice TTS and verify that **Virtual Audio Cable** is installed (`CABLE Input (VB-Audio Virtual Cable)`).
2. Keep **Output 1 (Virtual Microphone)** set to `CABLE Input (VB-Audio Virtual Cable)`, not disabled (`__off__`) and not your regular speakers.
3. In Discord (**Settings > Voice & Video > Input Device**), select `CABLE Output (VB-Audio Virtual Cable)`. If a game uses the Windows default mic instead of its own picker, set `CABLE Output` as the **Default Communication Device** under Windows **Sound > Recording**.
4. Disable **Krisp**, aggressive noise suppression, and **Echo Cancellation** in Discord if synthesized voices sound muffled or cut off.
5. To hear your own TTS speech and blend a physical mic, select your headphones in **Output 2 (Headphones / Monitor)** and enable **Microphone Mixing** in **Audio & System**.

## 2. Hotkeys or typing overlay do not work inside a game

1. **Windows UIPI (Administrator privileges):** If a game, launcher, or Discord runs as Administrator, Windows blocks low-level keyboard hooks from non-elevated apps. Keep **"Run as administrator"** enabled in **Audio & System** (default) when playing elevated games, or disable it / launch with `--no-admin-relaunch` for standard non-elevated apps.
2. **Exclusive Fullscreen and anti-cheat:** Some kernel anti-cheats block external overlay windows over Exclusive Fullscreen. Switch the game to **Borderless Windowed** mode so the SilentVoice overlay stays visible without minimizing the game.
3. **Typing stops during combat:** Smart Game Mode (`Alt+Shift+G`) intentionally interrupts typing when you click LMB/RMB or flick the mouse so `WASD` movement stays responsive, and holds your unfinished draft for 20 seconds (configurable). Turn off **Game Mode** in **Keys & Input** if you do not want mouse input to exit typing.
4. **Windows keyboard layout switching:** Default `Ctrl+Shift` and `Alt+Shift` shortcuts send a Win32 modifier mask key so Windows does not switch your keyboard layout when you trigger a SilentVoice hotkey.

## 3. Windows SmartScreen or antivirus warning on the installer

SilentVoice TTS is an open-source GPL-3.0 project distributed without a commercial EV code-signing certificate, so Windows Defender SmartScreen may warn on new releases until enough users install them.

1. Download `SilentVoice_Setup_<version>.exe` only from official [GitHub Releases](https://github.com/blaite164/SilentVoice-TTS/releases) or [GitLab Releases](https://gitlab.com/blaite164/silentvoice-tts/-/releases).
2. On **GitHub Releases**, compare the file hash against the SHA-256 digest shown on the release page or verify the Build Provenance Attestation with GitHub CLI:
   ```powershell
   Get-FileHash .\SilentVoice_Setup_1.3.0.exe -Algorithm SHA256
   gh attestation verify .\SilentVoice_Setup_1.3.0.exe --owner blaite164
   ```
3. On **GitLab Releases**, download `SHA256SUMS.txt` from the same release and compare it with `Get-FileHash`.

SilentVoice collects zero telemetry and encrypts all API keys and tokens via Windows DPAPI. Full details are in [SECURITY.md](../SECURITY.md).

## 4. OBS subtitles do not appear or OBS captures the typing overlay

1. Make sure **OBS Subtitles** is enabled in the **OBS Subtitles** tab (local loopback address: `http://127.0.0.1:8765`, never exposed to the public network).
2. Add a **Browser Source** in OBS Studio pointing to `http://127.0.0.1:8765`.
3. To hide the floating SilentVoice typing overlay from OBS Game Capture or Window Capture, enable **Hide overlay from OBS / screen capture** in **On-Screen Text** settings.

## 5. Screen OCR (`Alt+Shift+Q`) or Selected Text Reader (`Alt+Shift+X`) does not respond

1. Enable **Screen OCR** or **Selected Text Reader** in its tab first (both are off by default). For offline Screen OCR, let the app finish the one-time SHA-256 verified PP-OCRv5 model download.
2. Check **Keys & Input** for hotkey conflict warnings if another app already owns `Alt+Shift+Q` or `Alt+Shift+X`. If the active window runs as Administrator, SilentVoice also needs administrator privileges to capture the global hotkey.
3. While Selected Text Reader is speaking a long passage, speaking your own phrase pauses reading automatically and resumes once your phrase finishes.

## 6. Edge TTS or cloud voices disconnect or show errors

1. During fullscreen games, SilentVoice suppresses error popups so you keep focus. Outside fullscreen apps, when minimized to the tray, errors appear as quiet Windows tray notifications; click the notification or open the main window to see the details.
2. Set a fallback TTS engine in **Voice & TTS** (such as a local Piper or Silero voice) so speech continues automatically if a cloud provider drops or hits a rate limit.
3. Edge TTS includes automatic retry handling and a background PyPI wheel updater.

## 7. Default hotkeys reference

| Action | Default shortcut | Notes |
| :--- | :--- | :--- |
| Open or close typing overlay | `Ctrl+Space` | Works over borderless games without stealing focus |
| Toggle Conversation Mode | `Ctrl+Shift+Space` | Keeps input open after `Enter` |
| Stop TTS playback | `Alt+Shift+S` | Single press stops current phrase; triple-tap clears queue |
| Repeat last spoken phrase | `Alt+Shift+R` | Replays from speech cache |
| Toggle Smart Game Mode | `Alt+Shift+G` | Saves combat draft for 20 s on mouse click or flick |
| Read selected text or clipboard | `Alt+Shift+X` | Uses dedicated voice; pauses for your own speech |
| Screen text recognition (OCR) | `Alt+Shift+Q` | Offline PP-OCRv5 capture |

## 8. Where settings, models, and logs are stored, and how to report a bug

All user data lives in `%APPDATA%\SilentVoice`:

- `config.json` stores your settings, with an automatic `config.json.bak` backup (if corruption occurs, the broken file is preserved as `config.corrupted.json` while settings recover from backup).
- `logs\` holds the last 5 timestamped session logs.
- `engines\` stores downloaded local TTS models, runtimes (`piper`, `silero`, `omnivoice`, `qwen3_tts`), and offline OCR models.

To send a safe bug report, open **Audio & System** and click **Export diagnostics (.zip)** (or use the crash dialog if the app crashed). The archive includes only session logs and OS version, omits `config.json`, API keys, and Telegram sessions, and masks your Windows username.
