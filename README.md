# JARVIS Codex Voice Bridge (Kokoro TTS)

Local, free Windows text-to-speech bridge that watches your latest OpenAI Codex session log (`%USERPROFILE%\.codex\sessions\`) and reads finished assistant replies aloud using **Kokoro TTS** (`lang_code='b'`, voice `bm_george`).

## Setup on Windows

1. Make sure **Python 3.10–3.12 (64-bit)** and **espeak-ng** (`espeak-ng.msi`) are installed.
2. Put these files in `C:\kokoro` (or anywhere, and let the script copy them to `C:\kokoro`).
3. Run PowerShell in that folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
   ```
   This creates `C:\kokoro\.venv`, installs `kokoro>=0.9.4`, `soundfile`, and `sounddevice`, creates `C:\kokoro\tts_enabled.txt` (`on`), and speaks:
   > "Good morning, sir. All systems are online."

## Usage

- **Launch:** Double-click `C:\kokoro\start_voice.bat`
- **Mute / unmute live (without closing):**
  - Mute: `echo off > C:\kokoro\tts_enabled.txt`
  - Unmute: `echo on > C:\kokoro\tts_enabled.txt`
- **Test voice only:**
  ```powershell
  C:\kokoro\.venv\Scripts\python.exe C:\kokoro\codex_voice.py --test
  ```
- **Dry-run (print cleaned replies without audio):**
  ```powershell
  C:\kokoro\.venv\Scripts\python.exe C:\kokoro\codex_voice.py --dry-run
  ```
- **Optional fallback for non-interactive modes without `task_complete`:** pass `--speak-all`.
