@echo off
title JARVIS Voice Server (Kokoro bm_george - http://127.0.0.1:8787)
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

echo Starting JARVIS Voice Server on http://127.0.0.1:8787 ...
echo Open http://127.0.0.1:8787 in your browser for the Voice Console.
echo Toggle mute anytime via the button or C:\kokoro\tts_enabled.txt
echo.
"C:\kokoro\.venv\Scripts\python.exe" "C:\kokoro\jarvis_voice.py"
if errorlevel 1 (
    echo.
    echo [ERROR] Voice server exited with an error.
    pause
)
