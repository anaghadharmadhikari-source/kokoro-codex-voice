$ErrorActionPreference = "Stop"

$TargetDir = "C:\kokoro"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== Setting up JARVIS Codex Voice Bridge at $TargetDir ===" -ForegroundColor Cyan

# Pick Python 3.12 / 3.11 / 3.10 if the py launcher is available (recommended for Kokoro).
$PyExe = $null
$PyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($ver in @("-3.12", "-3.11", "-3.10")) {
        try {
            & py $ver --version *> $null
            if ($LASTEXITCODE -eq 0) {
                $PyExe = "py"
                $PyArgs = @($ver)
                break
            }
        } catch {}
    }
}
if (-not $PyExe) {
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $PyExe = "python"
        $PyArgs = @()
    } else {
        throw "Python was not found. Install Python 3.10-3.12 (64-bit) and re-run this script."
    }
}

Write-Host "Using Python: $PyExe $($PyArgs -join ' ')"
& $PyExe @PyArgs --version

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null

# Copy project files into C:\kokoro if run from another folder.
foreach ($file in @("codex_voice.py", "jarvis_voice.py", "start_voice.bat", "start_jarvis_voice.bat", "start_clipboard_voice.bat", "requirements.txt")) {
    $src = Join-Path $ScriptDir $file
    $dst = Join-Path $TargetDir $file
    if ((Test-Path $src) -and ($src -ne $dst)) {
        Copy-Item -Force $src $dst
    }
}

$ToggleFile = Join-Path $TargetDir "tts_enabled.txt"
if (-not (Test-Path $ToggleFile)) {
    Set-Content -Path $ToggleFile -Value "on" -Encoding ascii
}

# Create virtual environment.
$VenvDir = Join-Path $TargetDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating virtual environment at $VenvDir..." -ForegroundColor Cyan
    & $PyExe @PyArgs -m venv $VenvDir
}

Write-Host "Upgrading pip and installing dependencies..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install "kokoro>=0.9.4" soundfile sounddevice

# Verify espeak-ng default Windows location.
$EspeakDll = "C:\Program Files\eSpeak NG\libespeak-ng.dll"
$EspeakDllX86 = "C:\Program Files (x86)\eSpeak NG\libespeak-ng.dll"
if (-not (Test-Path $EspeakDll) -and -not (Test-Path $EspeakDllX86)) {
    Write-Warning "libespeak-ng.dll was not found in Program Files. Make sure espeak-ng.msi is installed."
}

Write-Host "Running Kokoro import + voice test..." -ForegroundColor Cyan
& $VenvPython (Join-Path $TargetDir "codex_voice.py") --test

Write-Host ""
Write-Host "Done! Double-click C:\kokoro\start_voice.bat anytime to start listening." -ForegroundColor Green
Write-Host "To mute/unmute without closing it, set C:\kokoro\tts_enabled.txt to 'off' or 'on'." -ForegroundColor Green
