@echo off
title J.A.R.V.I.S. Voice Assistant (http://127.0.0.1:8787)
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

echo Starting J.A.R.V.I.S. Voice Assistant...
echo Your browser will open http://127.0.0.1:8787 automatically once Kokoro is ready.
echo.
"C:\kokoro\.venv\Scripts\python.exe" "C:\kokoro\jarvis_voice.py" --open
if errorlevel 1 (
    echo.
    echo [ERROR] J.A.R.V.I.S. exited with an error.
    pause
)
