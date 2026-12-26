from __future__ import annotations

import math
from typing import Any

from google import genai
from pydantic import ValidationError

from app.schemas import AppError, CamelModel
from app.services.publishers.base import redact_secrets
from app.services.youtube import VideoMetadata


class ClipSuggestion(CamelModel):
    """AI-identified highlight clip range and streamer-native hook options."""

    title: str
    start_sec: float
    end_sec: float
    viral_score: int
    reason: str
    hook_options: list[str]


class HighlightResponse(CamelModel):
    """Structured Gemini response wrapping candidate viral clips."""

    clips: list[ClipSuggestion]


def _format_heatmap(meta: VideoMetadata) -> str:
    if not meta.heatmap:
        return "No Most Replayed heatmap data available; rely on transcript energy, punchlines, and reactions."

    points = meta.heatmap
    if len(points) > 200:
        points = sorted(points, key=lambda pt: pt.value, reverse=True)[:200]
        points = sorted(points, key=lambda pt: pt.start_sec)

    lines = [f"- {pt.start_sec:.1f}s-{pt.end_sec:.1f}s: {pt.value:.2f}" for pt in points]
    return "\n".join(lines)


def _format_transcript(segments: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        try:
            start = max(0.0, float(seg.get("startSec", seg.get("start_sec", 0.0)) or 0.0))
            end = max(start, float(seg.get("endSec", seg.get("end_sec", start)) or start))
        except (TypeError, ValueError):
            continue
        lines.append(f"[{start:.1f}s-{end:.1f}s] {text}")
    return lines


def _build_prompt(meta: VideoMetadata, max_clips: int, transcript_lines: list[str]) -> str:
    duration_label = f"{meta.duration_sec:.1f}s" if meta.duration_sec > 0 else "unknown"
    heatmap_block = _format_heatmap(meta)
    transcript_block = (
        "\n".join(transcript_lines)
        if transcript_lines
        else "No transcript available; rely on Most Replayed heatmap peaks and pacing."
    )

    return (
        f"You are a viral short-form clip scout for livestreamers.\n"
        f"Analyze the stream below and select up to {max_clips} high-retention vertical clips.\n\n"
        f"Video Title: {meta.title}\n"
        f"Video ID: {meta.video_id}\n"
        f"Duration: {duration_label}\n\n"
        "Rules:\n"
        "- Prioritize YouTube Most Replayed heatmap peaks combined with transcript chaos, hype reactions, laughter, rage, or punchlines.\n"
        "- Target 60-120s segments (staying strictly inside [0, duration] when duration is known).\n"
        "- Write ALL titles, reasons, and hookOptions strictly in natural English (never Arabic or other languages).\n"
        "- For each clip, write 3 short (5-10 words each) streamer-native hookOptions that trigger instant curiosity.\n"
        '- Strictly BAN AI clichés in hookOptions such as "Bạn có biết", "In this video", and "Did you know".\n'
        "- Score each clip viralScore from 0 to 100 and explain the peak/punchline concisely in reason.\n\n"
        f"Most Replayed Heatmap:\n{heatmap_block}\n\n"
        f"Transcript:\n{transcript_block}\n"
    )


def find_streamer_highlights(
    meta: VideoMetadata,
    api_key: str,
    max_clips: int = 8,
    client: Any = None,
) -> list[ClipSuggestion]:
    """Scan stream heatmap + transcript with Gemini 3.5 Flash Lite and return clamped clip suggestions."""
    transcript_lines = _format_transcript(meta.transcript_segments)
    if max_clips <= 0 or (not meta.heatmap and not transcript_lines):
        return []

    secret_key = api_key.strip() if isinstance(api_key, str) else ""
    if client is None:
        if not secret_key:
            raise AppError(
                400,
                "CONFIG_ERROR",
                "Gemini API key is required for highlight detection",
            )
        try:
            client = genai.Client(api_key=secret_key)
        except Exception as exc:
            safe_err = redact_secrets(str(exc), secret_key)
            raise AppError(
                502,
                "HIGHLIGHT_GENERATION_ERROR",
                f"Failed to initialize Gemini client: {safe_err}",
            ) from exc

    prompt = _build_prompt(meta, max_clips, transcript_lines)

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": HighlightResponse,
            },
        )
    except AppError:
        raise
    except Exception as exc:
        safe_err = redact_secrets(str(exc), secret_key)
        raise AppError(
            502,
            "HIGHLIGHT_GENERATION_ERROR",
            f"Gemini highlight generation failed: {safe_err}",
        ) from exc

    parsed_raw = getattr(response, "parsed", None)
    if parsed_raw is None:
        raise AppError(
            502,
            "HIGHLIGHT_GENERATION_ERROR",
            "Gemini returned an empty structured response",
        )

    try:
        parsed = (
            parsed_raw
            if isinstance(parsed_raw, HighlightResponse)
            else HighlightResponse.model_validate(parsed_raw)
        )
    except ValidationError as exc:
        raise AppError(
            502,
            "HIGHLIGHT_GENERATION_ERROR",
            f"Gemini returned an invalid highlight schema: {exc}",
        ) from exc

    duration = (
        float(meta.duration_sec)
        if math.isfinite(meta.duration_sec) and meta.duration_sec > 0
        else 0.0
    )
    cleaned: list[ClipSuggestion] = []
    for clip in parsed.clips:
        if not (math.isfinite(clip.start_sec) and math.isfinite(clip.end_sec)):
            continue
        start_sec = max(0.0, float(clip.start_sec))
        end_sec = max(0.0, float(clip.end_sec))
        if duration > 0.0:
            start_sec = min(start_sec, duration)
            end_sec = min(end_sec, duration)
        if end_sec <= start_sec:
            continue

        hooks = [h.strip() for h in clip.hook_options if isinstance(h, str) and h.strip()]
        cleaned.append(
            ClipSuggestion(
                title=clip.title.strip() or "Untitled Clip",
                start_sec=round(start_sec, 3),
                end_sec=round(end_sec, 3),
                viral_score=max(0, min(100, int(clip.viral_score))),
                reason=clip.reason.strip(),
                hook_options=hooks,
            )
        )
        if len(cleaned) >= max_clips:
            break

    return cleaned
