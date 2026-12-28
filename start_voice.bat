@echo off
title JARVIS Codex Voice Bridge (Kokoro bm_george)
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

echo Starting JARVIS Codex Voice Bridge...
echo Toggle mute anytime by writing "off" or "on" into C:\kokoro\tts_enabled.txt
echo.
"C:\kokoro\.venv\Scripts\python.exe" "C:\kokoro\codex_voice.py"
if errorlevel 1 (
    echo.
    echo [ERROR] Voice bridge exited with an error.
    pause
)
