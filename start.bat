@echo off
setlocal
cd /d "%~dp0"

echo [ClipForge] Starting local studio...

if not exist ".venv\Scripts\python.exe" (
    echo [ClipForge] Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ClipForge] ERROR: Python 3.12+ is required in PATH.
        pause
        exit /b 1
    )
)

if not exist ".venv\Scripts\uvicorn.exe" (
    echo [ClipForge] Installing dependencies from requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ClipForge] ERROR: Failed to install dependencies.
        pause
        exit /b 1
    )
)

if not exist "bin\ffmpeg.exe" (
    where ffmpeg >nul 2>nul
    if errorlevel 1 (
        echo [ClipForge] WARNING: bin\ffmpeg.exe not found and ffmpeg is not in PATH.
        echo [ClipForge] Run: powershell -ExecutionPolicy Bypass -File scripts\setup_ffmpeg.ps1
    )
)

start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
".venv\Scripts\uvicorn.exe" app.main:app --host 127.0.0.1 --port 8000
endlocal
