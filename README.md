# JARVIS Voice Bridge (Kokoro TTS — `bm_george`)

Local, free Windows text-to-speech bridge using **Kokoro TTS** (`lang_code='b'`, voice `bm_george`) with live `sounddevice` playback (no `.wav` pileup).

Works in **three modes**:
1. **Universal Voice Server & Console (`start_jarvis_voice.bat`)** — No Codex required! Runs a browser console at `http://127.0.0.1:8787/` and a local HTTP API (`POST /speak`, `POST /stop`, `POST /mute`, `GET /health`) with CORS enabled so your web app (e.g. `http://127.0.0.1:5173/`) can speak any AI reply.
2. **Clipboard Reader (`start_clipboard_voice.bat`)** — Runs the same server **plus** automatically speaks any text you copy (`Ctrl+C`) from any AI chat (ChatGPT, Ollama, Claude, browser, etc.).
3. **Codex Session Watcher (`start_voice.bat`)** — Automatically reads finished OpenAI Codex replies from `%USERPROFILE%\.codex\sessions\`.

## Setup on Windows

Make sure **Python 3.10–3.12 (64-bit)** and **espeak-ng** (`espeak-ng.msi`) are installed, then run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
```

## Quick API Example (for `http://127.0.0.1:5173/`)

```js
fetch('http://127.0.0.1:8787/speak', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ text: replyText }),
});
```

## Mute / Unmute Anytime

All modes share `C:\kokoro\tts_enabled.txt`:
- Mute: `echo off > C:\kokoro\tts_enabled.txt`
- Unmute: `echo on > C:\kokoro\tts_enabled.txt`

## CLI Helpers

```powershell
C:\kokoro\.venv\Scripts\python.exe C:\kokoro\codex_voice.py --test
C:\kokoro\.venv\Scripts\python.exe C:\kokoro\jarvis_voice.py --say "At your service, sir."
C:\kokoro\.venv\Scripts\python.exe C:\kokoro\jarvis_voice.py --clipboard
```
