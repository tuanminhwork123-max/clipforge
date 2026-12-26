# ClipForge — Streamer Shorts Studio

Local-first Windows desktop/web studio that turns long YouTube streamer VODs into ready-to-post **1080×1920 vertical Shorts, Reels, and TikToks** — complete with AI highlight & hook discovery, local GPU word-level subtitles, hardware-accelerated FFmpeg rendering, and multi-account social publishing.

## What ClipForge v1 Does

- **Multi-Video Project Workspaces:** Organize projects by streamer or topic (e.g., `KSI`, `IShowSpeed`), add or remove multiple YouTube VOD sources inside each project, and delete projects cleanly with automatic cache cleanup (while keeping rendered MP4s in `outputs/`).
- **AI Highlight & Hook Discovery:** Combines YouTube's *Most Replayed* heatmap + English transcript + Google Gemini (`gemini-3.5-flash-lite`) to detect high-retention moments and suggest punchy top hooks, with manual `Start` / `End` timestamp editing and heatmap scrubbing.
- **Flexible Framing & Live Studio Preview:** Switch between `16:9` (centered with blurred video-frame background), `1:1`, and `9:16` modes in a live preview showing the external top hook banner and playhead-synced subtitles.
- **Local GPU Subtitles & NVENC Rendering:** Uses `faster-whisper` on CUDA (`int8_float16` with automatic CPU fallback) locked to English, converts cues to styled `.ass` (`libass`) subtitles, and exports single or batch MP4s using FFmpeg `h264_nvenc` (with automatic `libx264` fallback).
- **Multi-Account Social Auto-Publish:** Built-in OAuth 2.0 flows for **YouTube Shorts**, **TikTok**, **Facebook Reels**, and **Instagram Reels** — supports multiple labeled accounts per platform, Windows DPAPI encrypted local token storage (`data/secrets/social_tokens.json`), CSRF state protection, and partial-failure isolation across selected accounts.

## Requirements

- **OS:** Windows 11 (or Windows 10)
- **Python:** 3.12+
- **Node.js:** Required by `yt-dlp` (`yt-dlp-ejs`) for YouTube signature/n-challenge solving
- **GPU (Recommended):** NVIDIA RTX GPU (e.g., RTX 4050) for `faster-whisper` CUDA (`int8_float16`) and FFmpeg `h264_nvenc` (automatically falls back to CPU / `libx264` if unavailable)
- **Gemini API Key:** Optional `.env` (`GEMINI_API_KEY=...`) or entered directly in the Studio UI (stored locally in browser `localStorage`)

## Quick Start (1-Click)

1. **Download portable FFmpeg & FFprobe into `bin/`:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup_ffmpeg.ps1
   ```
2. **(Optional) Configure `.env`:**
   Copy `.env.example` to `.env`. Add `GEMINI_API_KEY`, YouTube cookies (`YTDLP_COOKIES_FILE=data/secrets/youtube_cookies.txt` if YouTube asks for bot verification), and OAuth app credentials (`YOUTUBE_CLIENT_ID`, `TIKTOK_CLIENT_KEY`, `META_APP_ID`, etc.) as needed.
3. **Launch ClipForge Studio:**
   Double-click `start.bat` (or run `.\start.bat` in terminal). It bootstraps `.venv`, starts FastAPI on `http://127.0.0.1:8000`, and opens your browser automatically.

## Running Tests

```powershell
.venv\Scripts\pytest.exe -v
```

## Project Layout

- `app/` — FastAPI server (`main.py`), Pydantic v2 schemas (`schemas.py`), atomic JSON + cache store (`store.py`), REST routes (`routes/`), core services (`youtube`, `highlights`, `transcriber`, `subtitles`, `renderer`), and social OAuth publishers (`services/publishers/`).
- `web/` — OLED Dark Vanilla HTML/CSS/JS Studio (`index.html`, `css/tokens.css`, `css/app.css`, `js/api.js`, `js/player.js`, `js/editor.js`, `js/social.js`, `js/app.js`).
- `scripts/setup_ffmpeg.ps1` — Portable Windows FFmpeg/FFprobe downloader into `bin/`.
- `start.bat` — 1-click Windows launcher.
- `docs/` — MVP specs ([`streamer-shorts-mvp.md`](docs/ideas/streamer-shorts-mvp.md)), implementation plans, and v2 research ([`v2-clipping-styles-and-tech.md`](docs/research/v2-clipping-styles-and-tech.md)).

## Security & Local Privacy

- All secrets (`.env`, `data/secrets/youtube_cookies.txt`, DPAPI-encrypted `data/secrets/social_tokens.json`), downloaded segments (`data/cache/`), and rendered exports (`outputs/`) are gitignored and stay local on your machine.
- The local server enforces `Host` / `Origin` checks and never exposes OAuth `access_token` or `refresh_token` values in API responses or HTML.
