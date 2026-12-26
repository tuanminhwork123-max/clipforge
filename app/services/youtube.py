from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

import yt_dlp
from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
from yt_dlp.utils import download_range_func

from app.schemas import AppError, HeatmapPoint


_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
_PATH_PREFIXES = ("live", "shorts", "embed", "v")
_VTT_TIMESTAMP_RE = re.compile(
    r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_VTT_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class VideoMetadata:
    """Extracted YouTube video context without downloading the full VOD."""

    video_id: str
    title: str
    duration_sec: float
    heatmap: list[HeatmapPoint] = field(default_factory=list)
    transcript_segments: list[dict[str, Any]] = field(default_factory=list)


def extract_youtube_id(url: str) -> str:
    """Extract and validate an 11-character YouTube video ID from a URL."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Invalid YouTube URL")

    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Invalid YouTube URL")

    host = parsed.hostname.lower()
    parts = [part for part in parsed.path.split("/") if part]
    candidate: str | None = None

    if host == "youtu.be":
        if parts:
            candidate = parts[0]
    elif host in _YOUTUBE_HOSTS:
        if parsed.path.rstrip("/") in {"/watch", ""}:
            candidate = parse_qs(parsed.query).get("v", [None])[0]
        elif len(parts) >= 2 and parts[0] in _PATH_PREFIXES:
            candidate = parts[1]

    if not candidate or not _YOUTUBE_ID_RE.fullmatch(candidate):
        raise ValueError("Invalid YouTube URL")
    return candidate


_MAX_SUBTITLE_BYTES = 5 * 1024 * 1024


def _default_subtitle_fetcher(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Invalid subtitle URL")
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=15) as resp:
        return resp.read(_MAX_SUBTITLE_BYTES).decode("utf-8", errors="replace")


def _select_subtitle_track(info_dict: dict[str, Any]) -> dict[str, Any] | None:
    """Choose the best English subtitle track, preferring manual JSON3 over auto VTT."""
    for source_key in ("subtitles", "automatic_captions"):
        tracks_by_lang = info_dict.get(source_key)
        if not isinstance(tracks_by_lang, dict) or not tracks_by_lang:
            continue

        lang_candidates = [
            lang
            for lang in ("en", "en-US", "en-GB", "en-orig")
            if lang in tracks_by_lang
        ]
        lang_candidates.extend(
            lang
            for lang in tracks_by_lang
            if (lang.lower() == "en" or lang.lower().startswith("en-"))
            and lang not in lang_candidates
        )
        if not lang_candidates:
            continue

        for ext in ("json3", "vtt"):
            for lang in lang_candidates:
                tracks = tracks_by_lang.get(lang)
                if not isinstance(tracks, list):
                    continue
                for track in tracks:
                    if (
                        isinstance(track, dict)
                        and track.get("ext") == ext
                        and (track.get("url") or track.get("data"))
                    ):
                        return track
    return None


def _parse_json3_subtitles(raw: str) -> list[dict[str, Any]]:
    payload = json.loads(raw)
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        return []

    segments: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        text = " ".join(
            "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict)).split()
        )
        if not text:
            continue
        t_start_ms = float(event.get("tStartMs") or 0)
        d_dur_ms = max(0.0, float(event.get("dDurationMs") or 0))
        start_sec = max(0.0, round(t_start_ms / 1000.0, 3))
        end_sec = max(start_sec, round((t_start_ms + d_dur_ms) / 1000.0, 3))
        segments.append({"startSec": start_sec, "endSec": end_sec, "text": text})
    return segments


def _vtt_time_to_sec(hours: str | None, mins: str, secs: str, millis: str) -> float:
    h = int(hours) if hours is not None else 0
    return round(h * 3600 + int(mins) * 60 + int(secs) + int(millis) / 1000.0, 3)


def _parse_vtt_subtitles(raw: str) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        match = _VTT_TIMESTAMP_RE.search(lines[i])
        if not match:
            i += 1
            continue

        start_sec = _vtt_time_to_sec(match.group(1), match.group(2), match.group(3), match.group(4))
        end_sec = max(
            start_sec,
            _vtt_time_to_sec(match.group(5), match.group(6), match.group(7), match.group(8)),
        )
        i += 1
        cue_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            cleaned = html.unescape(_VTT_TAG_RE.sub("", lines[i])).strip()
            if cleaned:
                cue_lines.append(cleaned)
            i += 1

        text = " ".join(" ".join(cue_lines).split())
        if text and (not segments or segments[-1]["text"] != text):
            segments.append({"startSec": start_sec, "endSec": end_sec, "text": text})
    return segments


def parse_heatmap_and_transcript(
    info_dict: dict[str, Any],
    subtitle_fetcher: Callable[[str], str] | None = None,
) -> tuple[list[HeatmapPoint], list[dict[str, Any]]]:
    """Parse yt-dlp heatmap buckets and best available subtitles without raising on missing data."""
    heatmap: list[HeatmapPoint] = []
    raw_heatmap = info_dict.get("heatmap")
    if isinstance(raw_heatmap, list):
        for item in raw_heatmap:
            if not isinstance(item, dict):
                continue
            try:
                start_raw = float(item.get("start_time") or 0.0)
                end_raw = float(
                    item.get("end_time") if item.get("end_time") is not None else start_raw
                )
                value_raw = float(item.get("value") or 0.0)
            except (TypeError, ValueError):
                continue
            if not (
                math.isfinite(start_raw)
                and math.isfinite(end_raw)
                and math.isfinite(value_raw)
            ):
                continue
            start_sec = max(0.0, start_raw)
            end_sec = max(start_sec, end_raw)
            value = max(0.0, min(1.0, value_raw))
            heatmap.append(HeatmapPoint(start_sec=start_sec, end_sec=end_sec, value=value))

    transcript: list[dict[str, Any]] = []
    track = _select_subtitle_track(info_dict)
    if track is not None:
        fetcher = subtitle_fetcher or _default_subtitle_fetcher
        try:
            raw_text = str(track["data"]) if track.get("data") is not None else fetcher(str(track["url"]))
            if track.get("ext") == "json3":
                transcript = _parse_json3_subtitles(raw_text)
            elif track.get("ext") == "vtt":
                transcript = _parse_vtt_subtitles(raw_text)
        except Exception:
            transcript = []

    return heatmap, transcript


@contextmanager
def _scoped_cookie_opts(
    ydl_opts: dict[str, Any],
    cookies_file: str = "",
    cookies_from_browser: str = "",
) -> Iterator[None]:
    """Copy cookiefile to a temp path for yt-dlp so the source file is never overwritten."""
    file_val = cookies_file.strip()
    if file_val:
        cookie_path = Path(file_val).expanduser()
        if not cookie_path.is_file():
            raise AppError(
                400,
                "CONFIG_ERROR",
                f"YTDLP_COOKIES_FILE not found: {cookie_path}",
            )
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tmp:
                tmp_path = tmp.name
            shutil.copyfile(cookie_path, tmp_path)
            ydl_opts["cookiefile"] = tmp_path
            yield
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)
        return

    browser_val = cookies_from_browser.strip()
    if browser_val:
        parts = tuple(p for p in (seg.strip() for seg in browser_val.split(":")) if p)
        if parts:
            ydl_opts["cookiesfrombrowser"] = parts
    yield


def fetch_video_context(
    url: str,
    ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
    *,
    cookies_file: str = "",
    cookies_from_browser: str = "",
) -> VideoMetadata:
    """Fetch video metadata, Most Replayed heatmap, and subtitles via yt-dlp without downloading."""
    try:
        video_id = extract_youtube_id(url)
    except ValueError as exc:
        raise AppError(400, "INVALID_YOUTUBE_URL", str(exc)) from exc

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ignore_no_formats_error": True,
        "js_runtimes": {"node": {}, "deno": {}},
        "remote_components": ["ejs:github"],
        "writesubtitles": True,
        "writeautomaticsub": True,
        "skip_download": True,
    }
    factory = ydl_factory or yt_dlp.YoutubeDL

    try:
        with _scoped_cookie_opts(
            ydl_opts,
            cookies_file=cookies_file,
            cookies_from_browser=cookies_from_browser,
        ):
            with factory(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            502,
            "YOUTUBE_METADATA_ERROR",
            f"Failed to fetch YouTube metadata: {exc}",
        ) from exc

    if not isinstance(info, dict):
        raise AppError(502, "YOUTUBE_METADATA_ERROR", "YouTube metadata extraction returned no data")

    heatmap, transcript = parse_heatmap_and_transcript(info)
    return VideoMetadata(
        video_id=str(info.get("id") or video_id),
        title=str(info.get("title") or "Untitled Video"),
        duration_sec=max(0.0, float(info.get("duration") or 0.0)),
        heatmap=heatmap,
        transcript_segments=transcript,
    )


def _ensure_ffmpeg_in_path(ffmpeg_path: str | None) -> str | None:
    """Ensure portable ffmpeg directory is on PATH because yt-dlp's FFmpegFD.available() checks PATH."""
    if not ffmpeg_path or not str(ffmpeg_path).strip():
        return None
    bin_dir = str(Path(ffmpeg_path).parent)
    if not bin_dir:
        return None
    current_path = os.environ.get("PATH", "")
    entries = [p for p in current_path.split(os.pathsep) if p]
    if not any(os.path.normcase(p) == os.path.normcase(bin_dir) for p in entries):
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{current_path}" if current_path else bin_dir
    return bin_dir


def download_clip_segment(
    url: str,
    start_sec: float,
    end_sec: float,
    output_path: Path,
    ffmpeg_path: str | None,
    ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
    *,
    cookies_file: str = "",
    cookies_from_browser: str = "",
) -> Path:
    """Download a frame-accurate YouTube clip segment using yt-dlp download_range_func."""
    try:
        extract_youtube_id(url)
    except ValueError as exc:
        raise AppError(400, "INVALID_YOUTUBE_URL", str(exc)) from exc

    if (
        not math.isfinite(start_sec)
        or not math.isfinite(end_sec)
        or start_sec < 0
        or end_sec <= start_sec
    ):
        raise AppError(
            400,
            "INVALID_CLIP_RANGE",
            "endSec must be greater than startSec and startSec must be >= 0",
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "js_runtimes": {"node": {}, "deno": {}},
        "remote_components": ["ejs:github"],
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "outtmpl": str(output_path),
        "merge_output_format": "mp4",
        "overwrites": True,
        "download_ranges": download_range_func(None, [(start_sec, end_sec)]),
        "force_keyframes_at_cuts": True,
    }
    bin_dir = _ensure_ffmpeg_in_path(ffmpeg_path)
    if bin_dir:
        ydl_opts["ffmpeg_location"] = bin_dir

    factory = ydl_factory or yt_dlp.YoutubeDL
    ffmpeg_ctx_token = (
        FFmpegPostProcessor._ffmpeg_location.set(bin_dir) if bin_dir else None
    )
    try:
        with _scoped_cookie_opts(
            ydl_opts,
            cookies_file=cookies_file,
            cookies_from_browser=cookies_from_browser,
        ):
            with factory(ydl_opts) as ydl:
                ydl.download([url])
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            502,
            "YOUTUBE_DOWNLOAD_ERROR",
            f"Failed to download clip segment: {exc}",
        ) from exc
    finally:
        if ffmpeg_ctx_token is not None:
            FFmpegPostProcessor._ffmpeg_location.reset(ffmpeg_ctx_token)

    if not output_path.exists():
        raise AppError(
            502,
            "YOUTUBE_DOWNLOAD_ERROR",
            "Clip segment download completed without producing output file",
        )
    return output_path
