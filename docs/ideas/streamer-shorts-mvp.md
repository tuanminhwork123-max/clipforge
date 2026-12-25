# ClipForge — Streamer Shorts Clipper MVP One-Pager

## 1. Problem Statement (How Might We)
How might we turn **1 long streamer YouTube URL** (e.g., IShowSpeed, Kai Cenat VODs) into **multiple 1–2 minute Shorts (1080×1920)**—with the original 16:9 video centered, blurred background top/bottom, an external punchy Hook above the video, and editable word-level subtitles—in **under 2 minutes** at near-\$0 cost?

## 2. Recommended Direction
A local-first **FastAPI + Vanilla HTML/CSS/JS** web application launched with a single click via `start.bat` (opening `http://localhost:8000` in the user's browser).
- **Zero-download instant preview:** Uses YouTube IFrame Player API on the frontend so the user can inspect and fine-tune `start–end` timestamps immediately without downloading multi-hour VODs.
- **Two-stage AI & local GPU pipeline:**
  1. `yt-dlp` extracts metadata, YouTube `Most Replayed` heatmap, and existing transcript → **Gemini 2.5 Flash** (`google-genai`, structured Pydantic JSON) identifies 5–10 viral 60–120s segments and writes 3 streamer-style hooks per clip.
  2. For approved clips only, `yt-dlp --download-sections` fetches the exact clip range → **`faster-whisper`** runs locally on the **RTX 4050 (`cuda`, `int8_float16`, `word_timestamps=True`)** to produce accurate word-level subtitles editable in the UI → **FFmpeg** (`h264_nvenc` with automatic `libx264` fallback) renders the final 1080×1920 Shorts.

## 3. Key Assumptions & Mitigations
- [x] **Streamer chaos/screaming isn't captured in text transcripts:** Mitigate by feeding YouTube `Most Replayed` heatmap peak scores alongside transcript text into Gemini 2.5 Flash, with manual clip creation fallback when heatmaps are unavailable.
- [x] **Downloading 1–3 hour VODs ruins turnaround speed:** Mitigate by previewing via YouTube IFrame Player API (0 MB downloaded) and using `yt-dlp` `download_range_func` + `force_keyframes_at_cuts=True` only on selected clips.
- [x] **AI hooks sound robotic & Whisper mishears streamer slang/names:** Mitigate with a strict streamer-tone anti-cliché prompt, direct Hook text input in the UI, and an inline editable subtitle table before rendering.
- [x] **Layout mismatches after slow renders:** Mitigate by rendering a live 9:16 preview container (blurred canvas + 16:9 player + live top hook text + subtitle preview) directly in the web studio before export.
- [x] **Platform API Constraints (Realistic Guardrails):**
  - **YouTube Data API v3 (`videos.insert`):** Native local binary upload via Desktop OAuth; unaudited Google apps default uploads to `private` until app verification (with 1-click flip to public in Studio).
  - **TikTok Content Posting API v2 (`FILE_UPLOAD`):** Supports direct local binary upload; unaudited/sandbox apps are restricted to `SELF_ONLY` (private) or **Inbox Draft** upload (`/v2/post/publish/inbox/video/init/`) until TikTok API Audit approval.
  - **Facebook Reels & Instagram Reels (Meta Graph API):** Requires a Facebook Page (and linked Instagram Business Account). Uses Meta's **Resumable Upload (`rupload.facebook.com`)** so local MP4 files upload directly without needing external public HTTPS hosting.

## 4. MVP Scope (In v1)
- **Phase 1 — Core Clipping & Render Studio:**
  - 1-click Windows launcher (`start.bat`) starting FastAPI on `localhost:8000` and opening the browser.
  - YouTube URL analyzer returning multiple 60–120s candidate clips (Heatmap + Transcript + Gemini 2.5 Flash) plus manual `+ Add Clip` mode.
  - Live YouTube Embed preview with interactive `start` / `end` trim controls (`±1s`, `±5s`, set from playhead).
  - Hook selector (3 AI options) + custom Hook editor positioned outside/above the 16:9 frame.
  - Local `faster-whisper` GPU transcription per selected clip + inline subtitle text/timing editor.
  - Single & batch export to 1080×1920 MP4 (blurred background, centered 16:9, top Hook text, bottom `.ass` highlighted subtitles) via portable `bin/ffmpeg.exe` (`h264_nvenc` / `libx264` fallback).
- **Phase 2 — Social Connect & Auto-Publish:**
  - OAuth 2.0 connection manager for **YouTube**, **TikTok**, **Facebook (Page Reels)**, and **Instagram (Business Reels)** with local token storage (`data/secrets/social_tokens.json`, gitignored).
  - One-click multi-platform **Auto-Publish** from any exported clip with shared or per-platform title/caption/hashtags/privacy (`PUBLIC` / `PRIVATE` / `DRAFT`) and idempotent job tracking.

## 5. Not Doing in v1 (and Why)
- ❌ **Face-tracking / dynamic 9:16 reframing** — Streamer VODs already have webcam + game/chat layouts that look better preserved in 16:9.
- ❌ **Jump-cut silence removal / Cold Open reordering** — Original streamer edits already have fast pacing; automated jump-cuts risk breaking comedic timing in v1.
- ❌ **`pywebview` / `.exe` packaging** — `start.bat` + native browser keeps iteration fast, avoids WebView2 bundling complexity, and cuts v1 boilerplate.
- ❌ **Multi-agent autonomous loops** — High token cost and unnecessary latency; human-in-the-loop review in the studio before publishing is faster and safer.
- ❌ **Heavy database / user accounts** — Local JSON state + `outputs/` directory is sufficient for single-user desktop usage.
