from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import textwrap
from typing import Any

from app.schemas import AppError, FrameRatio, SubtitleCue
from app.services.subtitles import build_ass_subtitles

_HOOK_WRAP_WIDTH = 26

_FRAME_LAYOUTS: dict[FrameRatio, tuple[int, int]] = {
    "16:9": (460, 380),
    "1:1": (240, 230),
    "9:16": (260, 320),
}

_ENCODER_ARGS: dict[str, list[str]] = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"],
}


def _escape_filter_path(path: Path) -> str:
    """Escape a filesystem path for single-quoted FFmpeg filtergraph arguments."""
    return (
        str(path)
        .replace("\\", "/")
        .replace(":", r"\:")
        .replace("'", r"'\''")
    )


def _wrap_hook_text(text: str, width: int = _HOOK_WRAP_WIDTH) -> str:
    """Wrap hook text cleanly for top-canvas drawtext rendering."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    wrapped: list[str] = []
    for paragraph in normalized.split("\n"):
        stripped = paragraph.strip()
        if not stripped:
            continue
        wrapped.extend(
            textwrap.wrap(
                stripped,
                width=width,
                break_long_words=True,
                break_on_hyphens=False,
            )
        )
    return "\n".join(wrapped)


def build_ffmpeg_command(
    input_path: Path,
    output_path: Path,
    hook_file: Path | None,
    ass_path: Path | None,
    encoder: str,
    ffmpeg_path: str,
    frame_ratio: FrameRatio = "16:9",
) -> list[str]:
    """Build an FFmpeg 1080x1920 streamer Short command with optional hook and ASS subtitles."""
    encoder_args = _ENCODER_ARGS.get(encoder)
    if encoder_args is None:
        raise ValueError(f"Unsupported video encoder: {encoder}")

    layout = _FRAME_LAYOUTS.get(frame_ratio)
    if layout is None:
        raise ValueError(f"Unsupported frame ratio: {frame_ratio}")
    hook_y, _ = layout

    post_filters: list[str] = []
    if hook_file is not None:
        escaped_hook = _escape_filter_path(hook_file)
        post_filters.append(
            f"drawtext=textfile='{escaped_hook}':expansion=none:fontcolor=white:fontsize=56:line_spacing=12:x=(w-text_w)/2:y={hook_y}-text_h/2:box=1:boxcolor=black@0.55:boxborderw=22"
        )
    if ass_path is not None:
        escaped_ass = _escape_filter_path(ass_path)
        post_filters.append(f"ass='{escaped_ass}'")

    if frame_ratio == "9:16":
        if post_filters:
            filter_complex = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920[base];"
                f"[base]{','.join(post_filters)}[outv]"
            )
        else:
            filter_complex = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920[outv]"
            )
    else:
        fg_filter = (
            "[fg]crop='min(iw,ih)':'min(iw,ih)',scale=1080:1080[fg_scaled]"
            if frame_ratio == "1:1"
            else "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled]"
        )
        base_stages = [
            "[0:v]split=2[bg][fg]",
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=28,eq=brightness=-0.12[bg_blur]",
            fg_filter,
        ]
        if post_filters:
            overlay_stage = (
                "[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2[base];"
                f"[base]{','.join(post_filters)}[outv]"
            )
        else:
            overlay_stage = "[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2[outv]"
        filter_complex = ";".join([*base_stages, overlay_stage])

    return [
        ffmpeg_path,
        "-y",
        "-i",
        str(input_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[outv]",
        "-map",
        "0:a?",
        *encoder_args,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def render_streamer_short(
    input_path: Path,
    output_path: Path,
    hook_text: str,
    cues: list[SubtitleCue],
    ffmpeg_path: str | None,
    prefer_nvenc: bool = True,
    frame_ratio: FrameRatio = "16:9",
    runner: Any = subprocess.run,
) -> Path:
    """Render a 1080x1920 Streamer Short with NVENC-to-libx264 fallback."""
    src = Path(input_path)
    if not src.is_file():
        raise AppError(404, "MEDIA_NOT_FOUND", f"Input media file not found: {src}")

    if not ffmpeg_path or not str(ffmpeg_path).strip():
        raise AppError(500, "RENDER_ERROR", "FFmpeg binary path is not configured")

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    encoders = ("h264_nvenc", "libx264") if prefer_nvenc else ("libx264",)
    last_error = "Unknown render failure"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        hook_file: Path | None = None
        if hook_text and hook_text.strip():
            hook_file = tmp_root / "hook.txt"
            hook_file.write_text(_wrap_hook_text(hook_text), encoding="utf-8")

        _, sub_margin_v = _FRAME_LAYOUTS.get(frame_ratio, _FRAME_LAYOUTS["16:9"])
        ass_path = (
            build_ass_subtitles(cues, tmp_root / "subs.ass", margin_v=sub_margin_v)
            if cues
            else None
        )

        for encoder in encoders:
            cmd = build_ffmpeg_command(
                input_path=src,
                output_path=dst,
                hook_file=hook_file,
                ass_path=ass_path,
                encoder=encoder,
                ffmpeg_path=str(ffmpeg_path),
                frame_ratio=frame_ratio,
            )
            try:
                proc = runner(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                last_error = str(exc)[-500:]
                continue

            if proc.returncode == 0:
                return dst

            stderr = getattr(proc, "stderr", "") or ""
            stdout = getattr(proc, "stdout", "") or ""
            raw_error = (stderr or stdout or f"FFmpeg exited with code {proc.returncode}").strip()
            last_error = raw_error[-500:]

    raise AppError(500, "RENDER_ERROR", f"FFmpeg render failed: {last_error}")
