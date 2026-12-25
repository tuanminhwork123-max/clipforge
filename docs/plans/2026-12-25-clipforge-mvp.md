# ClipForge — Streamer Shorts Clipper MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local-first Windows web app (`FastAPI` + Vanilla HTML/CSS/JS + 1-click `start.bat`) that turns a long streamer YouTube URL into multiple 1080×1920 Shorts (16:9 centered, blurred background, external top Hook, editable word-level subtitles) via Gemini 2.5 Flash, `faster-whisper` on RTX 4050, and portable FFmpeg.

**Architecture:** FastAPI serves static web studio assets (`web/`) and a REST API (`app/routes/`) backed by JSON project state in `data/projects/` and async background jobs with atomic `Idempotency-Key` tracking. Instant `start–end` trimming runs client-side in YouTube IFrame Player API (`0 MB` downloaded), while only approved clips are sliced via `yt-dlp`, transcribed locally on CUDA via `faster-whisper`, and rendered to 1080×1920 MP4 by portable `bin/ffmpeg.exe`.

**Tech Stack:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, `yt-dlp`, `google-genai` (`gemini-2.5-flash`), `faster-whisper` (`cuda`/`int8_float16`), portable FFmpeg (`h264_nvenc` / `libx264` fallback), `google-api-python-client`, `google-auth-oauthlib`, `httpx`, Vanilla HTML/CSS/JS (`Inter` + 3-layer CSS tokens), `pytest`.

**Spec:** [streamer-shorts-mvp.md](file:///c:/codeproject/clipping/docs/ideas/streamer-shorts-mvp.md)

## Global Constraints

- **Runtime:** Python 3.12+ on Windows 11, launched 1-click via `start.bat` opening `http://localhost:8000` (no `pywebview`, no Node/React build step).
- **Binary Dependency:** Resolve FFmpeg/FFprobe from `bin/ffmpeg.exe` and `bin/ffprobe.exe` first, then fall back to system `PATH`; fail clearly with setup guidance if missing.
- **GPU & CPU Fallback:** `faster-whisper` defaults to `device="cuda", compute_type="int8_float16"` on RTX 4050 and falls back to `cpu` / `int8`; FFmpeg defaults to `h264_nvenc` and falls back to `libx264 -preset veryfast`.
- **UI Design Tokens:** Use 3-layer CSS variables from `design-system/clipforge/tokens.css` (`#0F172A` background, `#192134` cards, `#EC4899` primary CTA, `#2563EB` timeline/heatmap accent, `Inter`, SVG icons only — zero emojis, no pure white backgrounds).
- **API Contract Hygiene:** All API errors return `{"error": {"code": str, "message": str, "details": Any?}}`. All JSON payloads use `camelCase` field names and validate strictly at route boundaries only.
- **Storage & Secrets:** Persist projects as JSON files in `data/projects/{projectId}.json`, temporary downloaded segments in `data/cache/`, rendered clips in `outputs/`, and OAuth tokens in `data/secrets/social_tokens.json` (gitignored via `.gitignore`; `access_token` / `refresh_token` are NEVER returned to the frontend).

## Source-Driven Citations

1. **`google-genai` Structured Output (`gemini-2.5-flash`):** Pass Pydantic `BaseModel` / `list[Model]` via `config={"response_mime_type": "application/json", "response_schema": ...}` and read `response.parsed`.
   - Source: `https://ai.google.dev/gemini-api/docs/structured-output`
2. **`yt-dlp` Heatmap & Section Slicing:** Use `YoutubeDL({'extract_flat': False}).extract_info(url, download=False)` to read `info_dict.get('heatmap')` (`start_time`, `end_time`, `value` 0–1), and `yt_dlp.utils.download_range_func(None, [(start, end)])` with `'force_keyframes_at_cuts': True` for frame-accurate segment downloads.
   - Source: `https://github.com/yt-dlp/yt-dlp`
3. **`faster-whisper` Word-Level GPU Transcription:** Initialize `WhisperModel(model_size, device="cuda", compute_type="int8_float16")` and call `model.transcribe(path, beam_size=5, word_timestamps=True)` to iterate `segment.words` (`start`, `end`, `word`, `probability`).
   - Source: `https://github.com/SYSTRAN/faster-whisper`
4. **YouTube IFrame Player API:** Embed via `YT.Player` and listen to `onError`; codes `101` and `150` indicate embedding is disabled by the owner/copyright holder and trigger a graceful UI fallback.
   - Source: `https://developers.google.com/youtube/iframe_api_reference`
5. **FastAPI Error Handling & Background Jobs:** Use `@app.exception_handler` for synchronous request errors (`HTTPException` / `RequestValidationError`), and handle exceptions inside `BackgroundTasks` with `try/except` updating server-side job status (never raise/return `JSONResponse` from background tasks).
   - Source: `https://fastapi.tiangolo.com/tutorial/handling-errors/` and `https://fastapi.tiangolo.com/tutorial/background-tasks/`
6. **YouTube Data API v3 (`videos.insert`):** Use Desktop OAuth (`InstalledAppFlow`), `MediaFileUpload(..., resumable=True)`, scope `https://www.googleapis.com/auth/youtube.upload`, and include `#Shorts` in title/description for vertical clips <=60s.
   - Source: `https://developers.google.com/youtube/v3/docs/videos/insert`
7. **TikTok Content Posting API v2:** Query `/v2/post/publish/creator_info/query/`, initialize `/v2/post/publish/video/init/` (`FILE_UPLOAD`, restricted to `SELF_ONLY` while unaudited) or `/v2/post/publish/inbox/video/init/` (Draft upload), then PUT raw chunks and poll `/v2/post/publish/status/fetch/`.
   - Source: `https://developers.tiktok.com/doc/content-posting-api-get-started`
8. **Meta Graph API (Facebook Reels & Instagram Reels):** Use Meta's Resumable Upload (`rupload.facebook.com`) for direct local MP4 binary upload without public HTTPS hosting, then poll container status and call `media_publish` (`instagram_business_content_publish`, `pages_manage_posts`).
   - Source: `https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/content-publishing` and `https://developers.facebook.com/docs/video-api/guides/reels-publishing`

## API Contract

Every error response returns:
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human-readable description",
    "details": {}
  }
}
```

| Method & Path | Status | Request / Params | Response Shape |
|---|---|---|---|
| `GET /api/health` | `200` | — | `{ "status": "ok", "ffmpegReady": bool, "nvencAvailable": bool, "cudaAvailable": bool, "geminiConfigured": bool }` |
| `POST /api/projects/analyze` | `201` | `{ "youtubeUrl": str, "geminiApiKey"?: str, "maxClips"?: int }` | `Project` (`id`, `youtubeUrl`, `videoId`, `title`, `durationSec`, `heatmap`, `clips`, `createdAt`, `updatedAt`) |
| `GET /api/projects` | `200` | `?page=1&pageSize=20` | `{ "data": [ProjectSummary], "pagination": { "page": int, "pageSize": int, "totalItems": int, "totalPages": int } }` |
| `GET /api/projects/{projectId}` | `200` / `404` | — | `Project` |
| `POST /api/projects/{projectId}/clips` | `201` | `{ "title"?: str, "startSec": float, "endSec": float, "hookText"?: str }` | `Clip` |
| `PATCH /api/projects/{projectId}/clips/{clipId}` | `200` | `{ "title"?: str, "startSec"?: float, "endSec"?: float, "hookText"?: str, "subtitles"?: [SubtitleCue] }` | `Clip` |
| `DELETE /api/projects/{projectId}/clips/{clipId}` | `204` | — | Idempotent delete (succeeds if already removed) |
| `POST /api/projects/{projectId}/clips/{clipId}/transcribe` | `202` | Header `Idempotency-Key` (optional but honored) | `{ "jobId": str, "status": "IN_PROGRESS" }` |
| `POST /api/projects/{projectId}/clips/{clipId}/export` | `202` | Header `Idempotency-Key` (optional but honored) | `{ "jobId": str, "status": "IN_PROGRESS" }` |
| `POST /api/projects/{projectId}/export-batch` | `202` | `{ "clipIds": [str] }` + Header `Idempotency-Key` | `{ "jobId": str, "status": "IN_PROGRESS" }` |
| `GET /api/jobs/{jobId}` | `200` / `404` | — | `{ "id": str, "type": str, "status": "IN_PROGRESS" \| "COMPLETED" \| "FAILED", "progress": int, "result"?: object, "error"?: object }` |
| `GET /api/outputs/{filename}` | `200` / `404` | — | Streams/downloads rendered MP4 from `outputs/` safely (path-traversal guarded) |
| `GET /api/social/accounts` | `200` | — | `{ "accounts": [{ "platform": "youtube"\|"tiktok"\|"facebook"\|"instagram", "connected": bool, "accountName"?: str, "expiresAt"?: str, "capabilities": { "supportsDirectPublic": bool, "supportsDraft": bool, "notes": str } }] }` |
| `POST /api/social/{platform}/connect` | `200` | `{ "redirectUri"?: str }` | `{ "authUrl": str, "state": str }` |
| `GET /api/social/{platform}/callback` | `200` / `400` | `?code=...&state=...` | Verifies CSRF `state`, exchanges OAuth code, persists tokens locally, returns HTML auto-closing popup |
| `DELETE /api/social/{platform}/disconnect` | `204` | — | Idempotent disconnect removing stored local tokens for `{platform}` |
| `POST /api/projects/{projectId}/clips/{clipId}/publish` | `202` | `{ "platforms": [str], "title": str, "caption": str, "hashtags": [str], "privacy": "PUBLIC"\|"PRIVATE"\|"DRAFT" }` + Header `Idempotency-Key` | `{ "jobId": str, "status": "IN_PROGRESS" }` (`result` maps each platform to `{ "status": "SUCCEEDED"\|"FAILED", "postId"?: str, "postUrl"?: str, "error"?: str }`) |

## Review Focus

1. **Missing YouTube Heatmap or Transcript:** Videos without `heatmap` or auto-captions must still create a project cleanly (`heatmap: []`, manual clip mode + heatmap-less Gemini fallback or empty candidate list) without raising `KeyError` or `500`.
2. **Embed-Disabled YouTube Videos (`101`/`150`):** Frontend `YT.Player` error listener must catch `101`/`150` and show a non-blocking banner with a direct YouTube link and manual timestamp editing rather than an unrecoverable blank box.
3. **Hook & Subtitle Special Characters / Diacritics / Wrapping:** Quotes, `%`, `:`, newlines, emojis, and Vietnamese diacritics in `hookText` or `.ass` subtitles must never break FFmpeg filtergraph syntax (use UTF-8 `textfile=` for `drawtext` and properly escaped/wrapped `.ass` dialogue lines).
4. **NVENC Unavailable on Host:** When `h264_nvenc` is missing or fails encoder initialization, renderer must seamlessly fall back to `libx264 -preset veryfast` and complete the export.
5. **Duplicate `Idempotency-Key` Requests:** Re-sending the same `Idempotency-Key` while a job is `IN_PROGRESS` returns `409 Conflict`; reusing the same key with a different payload returns `422 Unprocessable Entity`; replaying after completion returns the cached `202` job reference.
6. **Partial Multi-Platform Publish Failure:** If YouTube succeeds and TikTok fails (e.g., expired token or `SELF_ONLY` restriction), the background publish job must NOT abort remaining platforms; it must record per-platform `SUCCEEDED`/`FAILED` outcomes and surface actionable recovery messages.
7. **OAuth CSRF & Token Leakage:** `GET /api/social/{platform}/callback` must reject missing or mismatched `state` with `400`, and `GET /api/social/accounts` must never serialize `access_token` or `refresh_token`.

---

## File Map

- `requirements.txt` — Pinned runtime + test dependencies.
- `.env.example` — Environment template (`GEMINI_API_KEY`, `WHISPER_MODEL`, `PORT`).
- `app/__init__.py` — Package marker.
- `app/config.py` — Path resolution (`bin/ffmpeg.exe`, `data/`, `outputs/`), settings loader, hardware capability probes.
- `app/schemas.py` — Pydantic v2 camelCase models, `APIError`, `SubtitleCue`, `Clip`, `Project`, `Job`, request DTOs.
- `app/store.py` — Thread-safe JSON project store + atomic in-memory/SQLite-free unique `Idempotency-Key` + `Job` state registry.
- `app/main.py` — FastAPI app factory, unified exception handlers (`APIError` shape), static file mounts, health endpoint.
- `app/services/__init__.py` — Package marker.
- `app/services/youtube.py` — `yt-dlp` metadata, `Most Replayed` heatmap, transcript extraction, and `download_range_func` segment slicer.
- `app/services/highlights.py` — `google-genai` (`gemini-2.5-flash`) structured highlight scout + streamer hook generator.
- `app/services/transcriber.py` — `faster-whisper` (`cuda` `int8_float16` + CPU fallback) word-level cue builder.
- `app/services/subtitles.py` — `.ass` subtitle generator (word highlight / pop style, line wrapping, escaping).
- `app/services/renderer.py` — FFmpeg 1080×1920 compositor (blurred background + centered 16:9 + external top hook `textfile` + `.ass` burn + NVENC/x264 fallback).
- `app/routes/projects.py` — `/api/projects/*` handlers.
- `app/routes/clips.py` — `/api/projects/{projectId}/clips/*` handlers.
- `app/routes/jobs.py` — `/api/jobs/{jobId}` & `/api/outputs/{filename}` handlers.
- `app/services/publishers/__init__.py` — Package marker & publisher factory.
- `app/services/publishers/base.py` — `SocialPublisher` protocol, `PublishPayload`, `PublishOutcome`, `AccountCapabilities`.
- `app/services/publishers/token_store.py` — Local JSON token store (`data/secrets/social_tokens.json`) + CSRF `state` registry.
- `app/services/publishers/youtube.py` — YouTube Data API v3 (`videos.insert` resumable upload).
- `app/services/publishers/tiktok.py` — TikTok Content Posting API v2 (`FILE_UPLOAD` & `inbox/video/init` draft).
- `app/services/publishers/facebook.py` — Facebook Page Reels resumable upload (`rupload.facebook.com`).
- `app/services/publishers/instagram.py` — Instagram Business Reels resumable upload + container publish.
- `app/routes/social.py` — `/api/social/*` and `/api/projects/{projectId}/clips/{clipId}/publish` handlers.
- `web/index.html` — Single-page Studio & Landing entry layout.
- `web/css/tokens.css` — Copy of `design-system/clipforge/tokens.css`.
- `web/css/app.css` — OLED Dark Studio styling, 9:16 live preview frame, heatmap strip, subtitle table.
- `web/js/api.js` — Typed fetch wrapper with `Idempotency-Key` generation & `APIError` parsing.
- `web/js/player.js` — YouTube IFrame Player wrapper + `101`/`150` fallback + playhead sync.
- `web/js/editor.js` — 9:16 live Hook preview, `±1s`/`±5s` trim controls, inline subtitle editor.
- `web/js/social.js` — Social account connect drawer, per-clip multi-platform Publish modal & progress links.
- `web/js/app.js` — App state controller, analyze flow, job polling, single & batch export.
- `scripts/setup_ffmpeg.ps1` — One-time portable FFmpeg/FFprobe downloader into `bin/`.
- `start.bat` — 1-click Windows venv bootstrap + Uvicorn server + browser launch.
- `tests/test_api_contracts.py`, `tests/test_youtube.py`, `tests/test_highlights.py`, `tests/test_subtitles.py`, `tests/test_renderer.py`, `tests/test_routes.py`, `tests/test_social_contracts.py`, `tests/test_publishers_yt_tt.py`, `tests/test_publishers_meta.py`.

---

## Tasks

### Task 1: Project Scaffold, Config, Schemas, Store & Unified Error Shell

**Files:**
- Create: `requirements.txt`, `.env.example`, `app/__init__.py`, `app/config.py`, `app/schemas.py`, `app/store.py`, `app/main.py`
- Test: `tests/test_api_contracts.py`

**Interfaces:**
- Produces:
  - `Settings` & `get_settings() -> Settings` in `app/config.py`
  - `APIErrorResponse`, `Project`, `Clip`, `SubtitleCue`, `HeatmapPoint`, `JobState`, `AnalyzeProjectRequest`, `CreateClipRequest`, `UpdateClipRequest`, `BatchExportRequest` in `app/schemas.py`
  - `AppStore` (`create_project`, `get_project`, `list_projects`, `save_project`, `claim_idempotency`, `complete_idempotency`, `create_job`, `update_job`, `get_job`) in `app/store.py`
  - `create_app(store: AppStore | None = None, settings: Settings | None = None) -> FastAPI` in `app/main.py`

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient
from app.main import create_app

def test_health_and_404_error_envelope(tmp_path):
    app = create_app()
    client = TestClient(app)
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert set(["status", "ffmpegReady", "nvencAvailable", "cudaAvailable", "geminiConfigured"]).issubset(body.keys())

    missing = client.get("/api/projects/nonexistent-id")
    assert missing.status_code == 404
    err = missing.json()
    assert err["error"]["code"] == "NOT_FOUND"
    assert isinstance(err["error"]["message"], str)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_api_contracts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 3: Implement `requirements.txt`, `.env.example`, `app/config.py`, `app/schemas.py`, `app/store.py`, and `app/main.py`**

Create `requirements.txt` (`fastapi`, `uvicorn[standard]`, `pydantic>=2.7`, `yt-dlp`, `google-genai`, `faster-whisper`, `python-dotenv`, `pytest`, `httpx`), `.env.example`, `app/config.py` (resolving `bin/ffmpeg.exe` before `shutil.which("ffmpeg")`, ensuring `data/projects`, `data/cache`, and `outputs` exist), `app/schemas.py` (using `alias_generator=to_camel` + `populate_by_name=True` so Python uses snake_case and JSON emits camelCase), `app/store.py` (atomic lock around JSON read/write and `claim_idempotency(key, request_hash)` enforcing `409` for in-flight and `422` for payload hash mismatch), and `app/main.py` (registering `HTTPException`, `RequestValidationError`, and `AppError` handlers to always emit `{"error": {"code", "message", "details"}}`).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_api_contracts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add requirements.txt .env.example app/__init__.py app/config.py app/schemas.py app/store.py app/main.py tests/test_api_contracts.py
git commit -m "chore: scaffold FastAPI app shell, config, schemas, and store"
```

---

### Task 2: YouTube Metadata, Heatmap & Segment Downloader Service

**Files:**
- Create: `app/services/__init__.py`, `app/services/youtube.py`
- Test: `tests/test_youtube.py`

**Interfaces:**
- Consumes: `Settings` (`ffmpeg_path`, `cache_dir`) from `app/config.py`, `HeatmapPoint` from `app/schemas.py`
- Produces:
  - `VideoMetadata` dataclass (`video_id: str`, `title: str`, `duration_sec: float`, `heatmap: list[HeatmapPoint]`, `transcript_segments: list[dict]`)
  - `extract_youtube_id(url: str) -> str`
  - `fetch_video_context(url: str) -> VideoMetadata`
  - `download_clip_segment(url: str, start_sec: float, end_sec: float, output_path: Path, ffmpeg_path: str) -> Path`

- [ ] **Step 1: Write the failing tests (including Review Focus #1: missing heatmap/transcript)**

```python
import pytest
from app.services.youtube import extract_youtube_id, parse_heatmap_and_transcript

def test_extract_youtube_id_variants():
    assert extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://youtu.be/dQw4w9WgXcQ?t=42") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://www.youtube.com/live/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    with pytest.raises(ValueError):
        extract_youtube_id("https://example.com/not-youtube")

def test_missing_heatmap_and_transcript_fallback():
    heatmap, transcript = parse_heatmap_and_transcript({"id": "abc", "title": "VOD", "duration": 600})
    assert heatmap == []
    assert transcript == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_youtube.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services'`

- [ ] **Step 3: Implement `app/services/youtube.py`**

Use `yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "writesubtitles": True, "writeautomaticsub": True, "skip_download": True}).extract_info(url, download=False)` to extract `id`, `title`, `duration`, normalized `heatmap` (`start_time`, `end_time`, `value`), and fetch best available English/auto subtitle track (VTT/JSON3) parsed into `{startSec, endSec, text}` without raising if absent. Implement `download_clip_segment` using `yt_dlp.utils.download_range_func(None, [(start_sec, end_sec)])` with `'force_keyframes_at_cuts': True`, `'ffmpeg_location': str(Path(ffmpeg_path).parent)`, and `'format': 'bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b'`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_youtube.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/__init__.py app/services/youtube.py tests/test_youtube.py
git commit -m "feat: add yt-dlp metadata, heatmap, transcript, and segment downloader"
```

---

### Task 3: Gemini 2.5 Flash Streamer Highlight & Hook Service

**Files:**
- Create: `app/services/highlights.py`
- Test: `tests/test_highlights.py`

**Interfaces:**
- Consumes: `VideoMetadata` from `app/services/youtube.py`
- Produces:
  - `ClipSuggestion` (`title: str`, `start_sec: float`, `end_sec: float`, `viral_score: int`, `reason: str`, `hook_options: list[str]`)
  - `find_streamer_highlights(meta: VideoMetadata, api_key: str, max_clips: int = 8, client=None) -> list[ClipSuggestion]`

- [ ] **Step 1: Write the failing tests (including Review Focus #1: heatmap-only fallback when transcript empty, and duration clamping)**

```python
from types import SimpleNamespace
from app.services.highlights import find_streamer_highlights, HighlightResponse
from app.services.youtube import VideoMetadata
from app.schemas import HeatmapPoint

def test_find_streamer_highlights_clamps_and_parses(monkeypatch):
    meta = VideoMetadata(
        video_id="vid1",
        title="Speed loses it live",
        duration_sec=300.0,
        heatmap=[HeatmapPoint(start_sec=100, end_sec=120, value=0.98)],
        transcript_segments=[],
    )
    fake_parsed = HighlightResponse(clips=[
        {
            "title": "Rage moment",
            "startSec": 95.0,
            "endSec": 175.0,
            "viralScore": 95,
            "reason": "Peak replay spike",
            "hookOptions": ["He instantly regretted clicking that", "Chat broke him in 3 seconds", "Wait for the desk slam"],
        }
    ])
    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(parsed=fake_parsed))
    )
    results = find_streamer_highlights(meta, api_key="test-key", max_clips=5, client=fake_client)
    assert len(results) == 1
    assert 60.0 <= (results[0].end_sec - results[0].start_sec) <= 120.0
    assert len(results[0].hook_options) == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_highlights.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.highlights'`

- [ ] **Step 3: Implement `app/services/highlights.py`**

Use `google.genai.Client(api_key=api_key)` with `model="gemini-2.5-flash"`, `response_mime_type="application/json"`, and Pydantic `response_schema=HighlightResponse` (per `https://ai.google.dev/gemini-api/docs/structured-output`). Prompt instructs Gemini to prioritize `heatmap` peaks + transcript chaos/punchlines, pick segments between 60–120s (clamped cleanly to `[0, duration_sec]`), and generate 3 short (5–10 word) streamer-native hooks banning AI clichés (`"Bạn có biết"`, `"In this video"`, `"Did you know"`). When `api_key` is missing or transcript+heatmap are both empty, raise a clear typed `AppError("CONFIG_ERROR", ...)` or generate deterministic heatmap-peak windows if requested.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_highlights.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/highlights.py tests/test_highlights.py
git commit -m "feat: add Gemini 2.5 Flash streamer highlight scout and hook generator"
```

---

### Task 4: Local `faster-whisper` GPU Transcriber & `.ass` Subtitle Builder

**Files:**
- Create: `app/services/transcriber.py`, `app/services/subtitles.py`
- Test: `tests/test_subtitles.py`

**Interfaces:**
- Consumes: `SubtitleCue`, `WordTiming` from `app/schemas.py`, `Settings` from `app/config.py`
- Produces:
  - `transcribe_segment(media_path: Path, model_name: str = "medium", whisper_model=None) -> list[SubtitleCue]` in `app/services/transcriber.py`
  - `build_ass_subtitles(cues: list[SubtitleCue], output_ass_path: Path) -> Path` in `app/services/subtitles.py`

- [ ] **Step 1: Write the failing tests (including Review Focus #3: special chars, braces, Vietnamese diacritics, long line wrapping)**

```python
from app.schemas import SubtitleCue, WordTiming
from app.services.subtitles import build_ass_subtitles

def test_build_ass_escapes_braces_and_preserves_diacritics(tmp_path):
    cues = [
        SubtitleCue(
            id="c1",
            startSec=0.5,
            endSec=2.4,
            text="Anh ấy {thật sự} làm vậy luôn 100%!",
            words=[
                WordTiming(word="Anh", startSec=0.5, endSec=0.8),
                WordTiming(word="ấy", startSec=0.8, endSec=1.1),
            ],
        )
    ]
    out = tmp_path / "subs.ass"
    build_ass_subtitles(cues, out)
    content = out.read_text(encoding="utf-8-sig")
    assert "[Script Info]" in content
    assert "PlayResX: 1080" in content
    assert "PlayResY: 1920" in content
    assert "Dialogue:" in content
    assert "Anh" in content
    assert r"\{" in content or "(" in content  # raw unescaped '{' must not leak into ASS override tags
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_subtitles.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.subtitles'`

- [ ] **Step 3: Implement `app/services/transcriber.py` and `app/services/subtitles.py`**

- In `app/services/transcriber.py`: lazily cache `WhisperModel(model_name, device="cuda", compute_type="int8_float16")`, automatically falling back to `device="cpu", compute_type="int8"` on CUDA init error; run `transcribe(..., beam_size=5, word_timestamps=True)` and group words into readable 4–6 word `SubtitleCue` chunks (`startSec`, `endSec`, `text`, `words`).
- In `app/services/subtitles.py`: generate a 1080×1920 `.ass` script (UTF-8 with BOM for Windows `libass` compatibility), bold `Inter`/`Arial` style positioned in the lower third below the 16:9 frame (`MarginV=240`), highlighting active word chunks with color (`&H0000FFFF` / `&H00FFFFFF`) and escaping `{`, `}`, and newlines safely.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_subtitles.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/transcriber.py app/services/subtitles.py tests/test_subtitles.py
git commit -m "feat: add CUDA faster-whisper transcriber and 1080x1920 ASS subtitle builder"
```

---

### Task 5: FFmpeg 1080×1920 Streamer Shorts Renderer

**Files:**
- Create: `app/services/renderer.py`
- Test: `tests/test_renderer.py`

**Interfaces:**
- Consumes: `ffmpeg_path` from `app/config.py`, `SubtitleCue` from `app/schemas.py`, `build_ass_subtitles` from `app/services/subtitles.py`
- Produces:
  - `build_ffmpeg_command(input_path: Path, output_path: Path, hook_file: Path | None, ass_path: Path | None, encoder: str, ffmpeg_path: str) -> list[str]`
  - `render_streamer_short(input_path: Path, output_path: Path, hook_text: str, cues: list[SubtitleCue], ffmpeg_path: str, prefer_nvenc: bool = True, runner=subprocess.run) -> Path`

- [ ] **Step 1: Write the failing tests (Review Focus #3 hook `textfile=` escaping & #4 NVENC -> x264 fallback)**

```python
import subprocess
from pathlib import Path
from app.services.renderer import build_ffmpeg_command, render_streamer_short

def test_render_falls_back_from_nvenc_to_libx264(tmp_path):
    inp = tmp_path / "in.mp4"
    inp.write_bytes(b"fake")
    out = tmp_path / "out.mp4"
    calls = []

    def fake_runner(cmd, **kwargs):
        calls.append(cmd)
        if "h264_nvenc" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stderr="No NVENC capable devices found")
        out.write_bytes(b"rendered")
        return subprocess.CompletedProcess(cmd, 0, stderr="")

    result = render_streamer_short(
        inp, out, hook_text="100% real: 'no way!'", cues=[], ffmpeg_path="ffmpeg", prefer_nvenc=True, runner=fake_runner
    )
    assert result == out
    assert len(calls) == 2
    assert "h264_nvenc" in calls[0]
    assert "libx264" in calls[1]
    assert any("textfile=" in arg for arg in calls[0])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_renderer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.renderer'`

- [ ] **Step 3: Implement `app/services/renderer.py`**

Build the FFmpeg `-filter_complex` pipeline targeting `1080x1920`:
- `[0:v]split=2[bg][fg];`
- `[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=28,eq=brightness=-0.12[bg_blur];`
- `[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled];`
- `[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2[base];`
- If `hook_text` is non-empty, wrap lines (~26 chars/line), write UTF-8 `hook.txt`, escape Windows colons/backslashes in the `textfile=` path for FFmpeg filtergraph, and draw centered above the 16:9 box (`y=340` area with soft dark box behind text).
- If `ass_path` exists, apply `ass='<escaped_path>'` after `drawtext`.
- Try `h264_nvenc -preset p4 -cq 21` first; if exit code != 0, automatically retry with `libx264 -preset veryfast -crf 20`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_renderer.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/renderer.py tests/test_renderer.py
git commit -m "feat: add 1080x1920 FFmpeg streamer Short renderer with NVENC fallback"
```

---

### Task 6: REST API Routes & Atomic Idempotent Job Orchestration

**Files:**
- Create: `app/routes/__init__.py`, `app/routes/projects.py`, `app/routes/clips.py`, `app/routes/jobs.py`
- Modify: `app/main.py` (include routers)
- Test: `tests/test_routes.py`

**Interfaces:**
- Consumes: `AppStore` (`app/store.py`), `youtube.py`, `highlights.py`, `transcriber.py`, `renderer.py`
- Produces: All REST endpoints listed in the **API Contract** table.

- [ ] **Step 1: Write the failing tests (including Review Focus #5: Idempotency-Key 409 in-flight, 422 payload mismatch, replay, and paginated list + idempotent delete)**

```python
from fastapi.testclient import TestClient
from app.main import create_app

def test_clip_crud_pagination_and_idempotency(tmp_path, monkeypatch):
    app = create_app()
    client = TestClient(app)

    # Seed project via monkeypatched analyze
    monkeypatch.setattr("app.routes.projects.fetch_video_context", lambda url: ...)
    monkeypatch.setattr("app.routes.projects.find_streamer_highlights", lambda meta, **kw: [])
    res = client.post("/api/projects/analyze", json={"youtubeUrl": "https://youtu.be/dQw4w9WgXcQ"})
    assert res.status_code == 201
    pid = res.json()["id"]

    # Pagination
    listed = client.get("/api/projects?page=1&pageSize=10")
    assert listed.status_code == 200
    assert listed.json()["pagination"]["totalItems"] == 1

    # Add + patch + idempotent delete clip
    c_res = client.post(f"/api/projects/{pid}/clips", json={"startSec": 10, "endSec": 75, "hookText": "Watch this"})
    assert c_res.status_code == 201
    cid = c_res.json()["id"]
    assert client.delete(f"/api/projects/{pid}/clips/{cid}").status_code == 204
    assert client.delete(f"/api/projects/{pid}/clips/{cid}").status_code == 204
```

Expand `tests/test_routes.py` with a dedicated `test_idempotency_conflict_and_payload_mismatch` asserting `409` on an `IN_PROGRESS` key and `422` when reusing an `Idempotency-Key` with different `clipIds`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_routes.py -v`
Expected: FAIL with `404 Not Found` on `/api/projects/analyze`

- [ ] **Step 3: Implement `app/routes/projects.py`, `app/routes/clips.py`, `app/routes/jobs.py` and mount in `app/main.py`**

Wire all endpoints cleanly, keeping background work inside `try/except` blocks that update `store.update_job(...)` on success/failure. Enforce safe path resolution in `GET /api/outputs/{filename}` using `Path.resolve().is_relative_to(outputs_dir.resolve())`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_routes.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/routes/__init__.py app/routes/projects.py app/routes/clips.py app/routes/jobs.py app/main.py tests/test_routes.py
git commit -m "feat: implement project, clip, and idempotent job REST endpoints"
```

---

### Task 7: Web Studio UI (Landing Hero + Analyze + 9:16 Live Preview + Subtitle Editor)

**Files:**
- Create: `web/index.html`, `web/css/tokens.css`, `web/css/app.css`, `web/js/api.js`, `web/js/player.js`, `web/js/editor.js`, `web/js/app.js`
- Modify: `app/main.py` (serve `web/` at `/` and `/static`)
- Test: `tests/test_api_contracts.py` (assert `GET /` returns `200` HTML containing `#analyzeForm` and `#shortsPreview`)

**Interfaces:**
- Consumes: REST API endpoints from Task 6 + CSS tokens from `design-system/clipforge/tokens.css`
- Produces: Complete responsive OLED Dark Studio UI with:
  - Hero URL analyzer bar (`youtubeUrl`, optional `geminiApiKey` stored in `localStorage` if entered).
  - Left rail: Candidate clips + `+ Add Manual Clip` + `Most Replayed` heatmap bar visualization + batch selection checkboxes.
  - Center stage: Realistic **9:16 Shorts Preview Frame** showing live blurred backdrop look, top Hook overlay text bound directly to the Hook input, **YouTube IFrame Player** (`16:9` centered) with `101`/`150` embed-disabled fallback banner (Review Focus #2), and `±1s`/`±5s` `start`/`end` trim buttons + playhead jump.
  - Right inspector: 3 AI Hook chips + custom Hook textarea, **"Prepare Subtitles (Local GPU)"** button, inline editable Subtitle cue table (`startSec`, `endSec`, `text`), **"Export Clip"** & **"Export Selected Batch"** buttons with live job progress & download links.

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient
from app.main import create_app

def test_root_serves_studio_html():
    client = TestClient(create_app())
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "ClipForge" in res.text
    assert 'id="shortsPreview"' in res.text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_api_contracts.py::test_root_serves_studio_html -v`
Expected: FAIL with `404 Not Found`

- [ ] **Step 3: Implement `web/css/tokens.css`, `web/css/app.css`, `web/index.html`, `web/js/{api,player,editor,app}.js`, and static mount in `app/main.py`**

Ensure all icons are crisp inline SVGs (no emojis), all interactive controls have visible focus rings (`--color-ring`) and `cursor: pointer`, and `@media (prefers-reduced-motion: reduce)` is respected.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_api_contracts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add web/ app/main.py tests/test_api_contracts.py
git commit -m "feat: add OLED Dark Studio web UI with 9:16 preview and subtitle editor"
```

---

### Task 8: 1-Click Windows Launcher (`start.bat`), Portable FFmpeg Helper & Full Verification

**Files:**
- Create: `start.bat`, `scripts/setup_ffmpeg.ps1`, `README.md`
- Test: Full `pytest` suite + Uvicorn boot smoke check

**Interfaces:**
- Consumes: `requirements.txt`, `app/main.py`, `app/config.py`
- Produces: Double-clickable `start.bat` that creates/activates `.venv`, installs dependencies if needed, verifies `bin/ffmpeg.exe` (invoking `scripts/setup_ffmpeg.ps1` if absent), launches `uvicorn app.main:app --host 127.0.0.1 --port 8000`, and opens `http://127.0.0.1:8000` in the default browser.

- [ ] **Step 1: Create `scripts/setup_ffmpeg.ps1`, `start.bat`, and `README.md`**

`scripts/setup_ffmpeg.ps1` downloads the official Windows Essentials release zip (`gyan.dev` or `BtbN` release), verifies archive extraction, and copies `ffmpeg.exe` + `ffprobe.exe` into `bin/` cleanly. `start.bat` avoids opening duplicate windows when already running or cleanly activates `.venv` and starts `uvicorn`.

- [ ] **Step 2: Run the full automated test suite**

Run: `pytest -v`
Expected: All tests in `tests/` PASS with 0 failures and 0 skipped assertions.

- [ ] **Step 3: Run FastAPI startup smoke test**

Run: `python -c "from fastapi.testclient import TestClient; from app.main import create_app; c = TestClient(create_app()); print(c.get('/api/health').json())"`
Expected: Prints JSON with `"status": "ok"`.

- [ ] **Step 4: Commit**

```bash
git add start.bat scripts/setup_ffmpeg.ps1 README.md
git commit -m "chore: add 1-click Windows launcher and portable FFmpeg setup script"
```

---

## Phase 2: Social Media Connect & Auto-Publishing

### Task 9: Social Token Store, `SocialPublisher` Protocol & OAuth/Publish Routes

**Files:**
- Create: `.gitignore`, `app/services/publishers/__init__.py`, `app/services/publishers/base.py`, `app/services/publishers/token_store.py`, `app/routes/social.py`
- Modify: `app/config.py`, `app/schemas.py`, `app/main.py`
- Test: `tests/test_social_contracts.py`

**Interfaces:**
- Consumes: `AppStore` (`app/store.py`), `Settings` (`app/config.py`)
- Produces:
  - `SocialPlatform` (`"youtube" | "tiktok" | "facebook" | "instagram"`), `PublishRequest`, `PublishOutcome`, `SocialAccountStatus` in `app/schemas.py`
  - `SocialPublisher` Protocol (`build_auth_url`, `exchange_code`, `publish`) in `app/services/publishers/base.py`
  - `SocialTokenStore` (`save_tokens`, `get_tokens`, `delete_tokens`, `list_statuses`, `issue_state`, `consume_state`) in `app/services/publishers/token_store.py`
  - `/api/social/*` and `/api/projects/{projectId}/clips/{clipId}/publish` in `app/routes/social.py`

- [ ] **Step 1: Write the failing tests (Review Focus #6 partial failure isolation & #7 OAuth CSRF + token redaction)**

```python
from fastapi.testclient import TestClient
from app.main import create_app

def test_social_accounts_redacts_secrets_and_rejects_bad_csrf(tmp_path):
    app = create_app()
    client = TestClient(app)

    res = client.get("/api/social/accounts")
    assert res.status_code == 200
    assert len(res.json()["accounts"]) == 4
    assert "access_token" not in res.text
    assert "refresh_token" not in res.text

    bad_cb = client.get("/api/social/tiktok/callback?code=abc&state=forged-state")
    assert bad_cb.status_code == 400
    assert bad_cb.json()["error"]["code"] == "INVALID_OAUTH_STATE"
```

Add `test_publish_continues_after_single_platform_failure` asserting that if YouTube succeeds and TikTok raises an error, the job ends `COMPLETED` with `results["youtube"]["status"] == "SUCCEEDED"` and `results["tiktok"]["status"] == "FAILED"`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_social_contracts.py -v`
Expected: FAIL with `404 Not Found` on `/api/social/accounts`

- [ ] **Step 3: Implement `.gitignore`, `base.py`, `token_store.py`, `social.py`, and mount router in `app/main.py`**

Add `data/secrets/` to `.gitignore` and `.env.example` placeholders (`YOUTUBE_CLIENT_SECRETS_FILE`, `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `META_APP_ID`, `META_APP_SECRET`). Enforce `claim_idempotency` on `/publish`, execute each requested platform inside isolated `try/except`, and never include token fields in `SocialAccountStatus`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_social_contracts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add .gitignore .env.example app/config.py app/schemas.py app/main.py app/services/publishers/__init__.py app/services/publishers/base.py app/services/publishers/token_store.py app/routes/social.py tests/test_social_contracts.py
git commit -m "feat: add social token store, publisher protocol, and OAuth/publish routes"
```

---

### Task 10: YouTube Shorts & TikTok Publishers

**Files:**
- Create: `app/services/publishers/youtube.py`, `app/services/publishers/tiktok.py`
- Modify: `requirements.txt` (add `google-api-python-client`, `google-auth-oauthlib`)
- Test: `tests/test_publishers_yt_tt.py`

**Interfaces:**
- Consumes: `SocialPublisher`, `PublishPayload`, `PublishOutcome` from `app/services/publishers/base.py`
- Produces: `YouTubePublisher` (`youtube.py`) and `TikTokPublisher` (`tiktok.py`)

- [ ] **Step 1: Write the failing tests (YouTube `#Shorts` metadata + TikTok `FILE_UPLOAD` `SELF_ONLY`/Draft routing)**

```python
from pathlib import Path
from app.services.publishers.base import PublishPayload
from app.services.publishers.tiktok import TikTokPublisher

def test_tiktok_draft_uses_inbox_endpoint_and_puts_chunks(tmp_path):
    video = tmp_path / "short.mp4"
    video.write_bytes(b"0" * 1024)
    calls = []

    def fake_transport(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if "inbox/video/init" in url:
            return {"data": {"publish_id": "pub_123", "upload_url": "https://upload.tiktok.test/put"}}
        if "status/fetch" in url:
            return {"data": {"status": "PUBLISH_COMPLETE"}}
        return {}

    pub = TikTokPublisher(client_key="k", client_secret="s", request_fn=fake_transport)
    outcome = pub.publish(
        token_data={"access_token": "tok"},
        payload=PublishPayload(video_path=video, title="Speed rage", caption="Watch end", hashtags=["#ishowspeed"], privacy="DRAFT"),
    )
    assert outcome.status == "SUCCEEDED"
    assert outcome.post_id == "pub_123"
    assert any("inbox/video/init" in url for _, url, _ in calls)
    assert any(m == "PUT" for m, _, _ in calls)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_publishers_yt_tt.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.publishers.tiktok'`

- [ ] **Step 3: Implement `YouTubePublisher` and `TikTokPublisher`**

- `YouTubePublisher`: builds `google.oauth2.credentials.Credentials` from stored tokens (refreshing if needed), executes `youtube.videos().insert(part="snippet,status", body=..., media_body=MediaFileUpload(..., chunksize=8*1024*1024, resumable=True))` appending `#Shorts` if absent, returning `https://youtube.com/shorts/{video_id}`.
- `TikTokPublisher`: routes `privacy == "DRAFT"` to `/v2/post/publish/inbox/video/init/` and direct post to `/v2/post/publish/video/init/` (honoring `creator_info/query` and defaulting unaudited apps cleanly to `SELF_ONLY` with an explicit note rather than crashing silently), PUTs binary bytes with `Content-Range` & `Content-Length`, and polls `/v2/post/publish/status/fetch/`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_publishers_yt_tt.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add requirements.txt app/services/publishers/youtube.py app/services/publishers/tiktok.py tests/test_publishers_yt_tt.py
git commit -m "feat: add YouTube Shorts and TikTok Content Posting API publishers"
```

---

### Task 11: Facebook Reels & Instagram Reels Publishers

**Files:**
- Create: `app/services/publishers/facebook.py`, `app/services/publishers/instagram.py`
- Test: `tests/test_publishers_meta.py`

**Interfaces:**
- Consumes: `SocialPublisher`, `PublishPayload`, `PublishOutcome` from `app/services/publishers/base.py`
- Produces: `FacebookReelsPublisher` (`facebook.py`) and `InstagramReelsPublisher` (`instagram.py`)

- [ ] **Step 1: Write the failing tests (Meta `rupload.facebook.com` 3-step resumable upload & container polling)**

```python
from pathlib import Path
from app.services.publishers.base import PublishPayload
from app.services.publishers.instagram import InstagramReelsPublisher

def test_instagram_reels_resumable_upload_and_publish(tmp_path):
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"1" * 2048)
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url))
        if url.endswith("/media"):
            return {"id": "cont_1", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/cont_1"}
        if "rupload.facebook.com" in url:
            return {"success": True}
        if "fields=status_code" in url:
            return {"status_code": "FINISHED"}
        if url.endswith("/media_publish"):
            return {"id": "ig_media_99"}
        return {}

    pub = InstagramReelsPublisher(app_id="aid", app_secret="sec", request_fn=fake_request)
    outcome = pub.publish(
        token_data={"access_token": "tok", "ig_user_id": "17841400"},
        payload=PublishPayload(video_path=video, title="", caption="Insane clip", hashtags=["#gaming"], privacy="PUBLIC"),
    )
    assert outcome.status == "SUCCEEDED"
    assert outcome.post_id == "ig_media_99"
    assert any("rupload.facebook.com" in u for _, u in calls)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_publishers_meta.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.publishers.instagram'`

- [ ] **Step 3: Implement `FacebookReelsPublisher` and `InstagramReelsPublisher`**

- `FacebookReelsPublisher`: discovers user's Facebook Page (`me/accounts`), initializes Page Reels upload (`POST /{page_id}/video_reels` with `upload_phase=start`), streams local binary to `rupload.facebook.com/video-upload/v21.0/{video_id}` (`Offset: 0`, `File_size`), and calls `upload_phase=finish` with `video_state=PUBLISHED` and description.
- `InstagramReelsPublisher`: discovers linked `instagram_business_account`, creates container (`media_type=REELS`, `upload_type=resumable`), uploads local binary to the returned `uri` (`rupload.facebook.com`), polls `status_code=FINISHED`, and calls `POST /{ig_user_id}/media_publish`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_publishers_meta.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/publishers/facebook.py app/services/publishers/instagram.py tests/test_publishers_meta.py
git commit -m "feat: add Facebook Page Reels and Instagram Business Reels publishers"
```

---

### Task 12: Social Connect & Auto-Publish UI Drawer

**Files:**
- Create: `web/js/social.js`
- Modify: `web/index.html`, `web/css/app.css`, `web/js/app.js`
- Test: `tests/test_api_contracts.py` (assert `GET /` renders `#socialAccountsPanel` and `#publishModal`)

**Interfaces:**
- Consumes: `/api/social/accounts`, `/api/social/{platform}/connect`, `/api/social/{platform}/disconnect`, `/api/projects/{projectId}/clips/{clipId}/publish`, `/api/jobs/{jobId}`
- Produces: Top-bar "Connected Accounts" drawer (showing OAuth status + capability badges like `TikTok: Draft/Private until Audit`), and per-clip **Publish** modal pre-filled with the clip's Hook + hashtags, platform checkboxes, privacy selector (`PUBLIC` / `PRIVATE` / `DRAFT`), and live per-platform status links.

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient
from app.main import create_app

def test_studio_html_includes_social_connect_and_publish_ui():
    client = TestClient(create_app())
    res = client.get("/")
    assert res.status_code == 200
    assert 'id="socialAccountsPanel"' in res.text
    assert 'id="publishModal"' in res.text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_api_contracts.py::test_studio_html_includes_social_connect_and_publish_ui -v`
Expected: FAIL with `AssertionError`

- [ ] **Step 3: Implement `web/js/social.js` and wire into `web/index.html`, `web/css/app.css`, and `web/js/app.js`**

Follow `design-system/clipforge/tokens.css` (OLED Dark Studio, SVG platform icons only, visible focus rings, `cursor: pointer`). Clicking **Connect** opens the OAuth `authUrl` popup and refreshes `/api/social/accounts` on completion.

- [ ] **Step 4: Run full test suite to verify everything passes**

Run: `pytest -v`
Expected: All tests in `tests/` PASS.

- [ ] **Step 5: Commit**

```bash
git add web/ tests/test_api_contracts.py
git commit -m "feat: add social account connection drawer and multi-platform publish UI"
```
