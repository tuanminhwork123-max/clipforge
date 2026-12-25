# ClipForge — Streamer Shorts Clipper

Local-first Windows web studio that turns long YouTube streamer VODs into ready-to-post **1080×1920 Shorts** (centered 16:9 clip, blurred background, external top Hook banner, and editable word-level subtitles powered by local GPU `faster-whisper` and FFmpeg NVENC).

## Requirements

- **OS:** Windows 11 (or Windows 10)
- **Python:** 3.12+
- **GPU (Recommended):** NVIDIA RTX GPU (e.g., RTX 4050) for `faster-whisper` CUDA (`int8_float16`) and FFmpeg `h264_nvenc` (automatically falls back to CPU / `libx264` if unavailable)
- **Gemini API Key:** Optional `.env` (`GEMINI_API_KEY=...`) or entered directly in the Studio UI

## Quick Start (1-Click)

1. **(Optional) Download portable FFmpeg into `bin/`:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup_ffmpeg.ps1
   ```
2. **(Optional) Configure `.env`:**
   Copy `.env.example` to `.env` and add your `GEMINI_API_KEY`.
3. **Launch ClipForge Studio:**
   Double-click `start.bat` (or run `.\start.bat` in terminal). It bootstraps `.venv`, starts FastAPI on `http://127.0.0.1:8000`, and opens your browser automatically.

## Running Tests

```powershell
.venv\Scripts\pytest.exe -v
```

## Project Layout

- `app/` — FastAPI server, schemas, JSON store, services (`youtube`, `highlights`, `transcriber`, `subtitles`, `renderer`), and REST routes.
- `web/` — OLED Dark Studio UI (`index.html`, `css/tokens.css`, `css/app.css`, `js/`).
- `scripts/setup_ffmpeg.ps1` — Portable Windows FFmpeg/FFprobe downloader into `bin/`.
- `start.bat` — 1-click Windows launcher.
- `docs/` — MVP one-pager and implementation plan.
