@echo off
title JARVIS Clipboard Voice Reader (Kokoro bm_george)
cd /d "C:\kokoro"

if not exist "C:\kokoro\.venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found at C:\kokoro\.venv
    echo Run setup_windows.ps1 first to install Kokoro TTS.
    pause
    exit /b 1
)

if not exist "C:\kokoro\tts_enabled.txt" (
    echo on> "C:\kokoro\tts_enabled.txt"
)

echo Starting JARVIS Clipboard Voice + Server (http://127.0.0.1:8787) ...
echo Copy any AI reply (Ctrl+C) to hear it read aloud automatically.
echo Toggle mute anytime via C:\kokoro\tts_enabled.txt (off / on).
echo.
"C:\kokoro\.venv\Scripts\python.exe" "C:\kokoro\jarvis_voice.py" --clipboard
if errorlevel 1 (
    echo.
    echo [ERROR] Clipboard voice reader exited with an error.
    pause
)
