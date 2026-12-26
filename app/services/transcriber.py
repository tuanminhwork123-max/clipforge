from __future__ import annotations

from pathlib import Path
import subprocess
import threading
from typing import Any

from faster_whisper import WhisperModel
import numpy as np

from app.schemas import AppError, SubtitleCue, WordTiming

_MODEL_CACHE: dict[str, tuple[Any, str]] = {}
_MODEL_LOCK = threading.Lock()

_MAX_WORDS_PER_CUE = 6
_PAUSE_BREAK_SEC = 0.6
_SENTENCE_ENDINGS = {".", "!", "?"}


def _get_whisper_model(model_name: str, *, force_cpu: bool = False) -> tuple[Any, str]:
    """Lazily initialize and cache a faster-whisper model (CUDA first, CPU fallback)."""
    with _MODEL_LOCK:
        if not force_cpu:
            cached = _MODEL_CACHE.get(model_name)
            if cached is not None:
                return cached

        if not force_cpu:
            try:
                model = WhisperModel(model_name, device="cuda", compute_type="int8_float16")
                entry = (model, "cuda")
                _MODEL_CACHE[model_name] = entry
                return entry
            except Exception:
                pass

        try:
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
            entry = (model, "cpu")
            _MODEL_CACHE[model_name] = entry
            return entry
        except Exception as exc:
            raise AppError(
                500,
                "TRANSCRIPTION_ERROR",
                f"Failed to load Whisper model '{model_name}': {exc}",
            ) from exc


def _decode_audio_with_ffmpeg(path: Path, ffmpeg_path: str) -> np.ndarray:
    """Decode media audio to 16kHz mono float32 PCM via FFmpeg, bypassing PyAV."""
    proc = subprocess.run(
        [
            ffmpeg_path,
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        stderr_msg = (
            proc.stderr.decode("utf-8", errors="replace").strip()
            if isinstance(proc.stderr, (bytes, bytearray))
            else str(proc.stderr or "").strip()
        )
        raise AppError(
            500,
            "TRANSCRIPTION_ERROR",
            f"FFmpeg audio decode failed for {path.name}: {stderr_msg[-300:] or 'empty audio'}",
        )
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _is_cuda_runtime_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("cublas", "cudnn", "cuda", "nvrtc"))


def _is_sentence_end(word: str) -> bool:
    stripped = word.rstrip("\"'”’)")
    return bool(stripped) and stripped[-1] in _SENTENCE_ENDINGS


def _flush_word_chunk(chunk: list[WordTiming], cues: list[SubtitleCue]) -> None:
    if not chunk:
        return
    start_sec = chunk[0].start_sec
    end_sec = max(start_sec, chunk[-1].end_sec)
    cues.append(
        SubtitleCue(
            id=f"cue-{len(cues) + 1}",
            start_sec=start_sec,
            end_sec=end_sec,
            text=" ".join(w.word for w in chunk),
            words=list(chunk),
        )
    )
    chunk.clear()


def transcribe_segment(
    media_path: Path,
    model_name: str = "medium",
    whisper_model: Any = None,
    ffmpeg_path: str | None = None,
) -> list[SubtitleCue]:
    """Transcribe a media clip locally and group word timings into readable SubtitleCue chunks."""
    path = Path(media_path)
    if not path.is_file():
        raise AppError(404, "MEDIA_NOT_FOUND", f"Media file not found: {path}")

    audio_input: Any = (
        _decode_audio_with_ffmpeg(path, ffmpeg_path) if ffmpeg_path else str(path)
    )

    if whisper_model is not None:
        model, device_used = whisper_model, "injected"
    else:
        model, device_used = _get_whisper_model(model_name)

    try:
        segments, _info = model.transcribe(
            audio_input, language="en", beam_size=5, word_timestamps=True
        )
        segment_list = list(segments)
    except AppError:
        raise
    except Exception as exc:
        if whisper_model is None and device_used == "cuda" and _is_cuda_runtime_error(exc):
            cpu_model, _ = _get_whisper_model(model_name, force_cpu=True)
            try:
                segments, _info = cpu_model.transcribe(
                    audio_input, language="en", beam_size=5, word_timestamps=True
                )
                segment_list = list(segments)
            except Exception as cpu_exc:
                raise AppError(
                    500,
                    "TRANSCRIPTION_ERROR",
                    f"Transcription failed for {path.name}: {cpu_exc}",
                ) from cpu_exc
        else:
            raise AppError(
                500,
                "TRANSCRIPTION_ERROR",
                f"Transcription failed for {path.name}: {exc}",
            ) from exc

    cues: list[SubtitleCue] = []
    for seg in segment_list:
        raw_words = getattr(seg, "words", None) or []
        word_timings: list[WordTiming] = []
        for raw in raw_words:
            text = str(getattr(raw, "word", "")).strip()
            if not text:
                continue
            w_start = max(0.0, float(getattr(raw, "start", 0.0) or 0.0))
            w_end = max(w_start, float(getattr(raw, "end", w_start) or w_start))
            prob = getattr(raw, "probability", None)
            word_timings.append(
                WordTiming(
                    word=text,
                    start_sec=round(w_start, 3),
                    end_sec=round(w_end, 3),
                    probability=float(prob) if prob is not None else None,
                )
            )

        if not word_timings:
            seg_text = str(getattr(seg, "text", "")).strip()
            if seg_text:
                seg_start = max(0.0, float(getattr(seg, "start", 0.0) or 0.0))
                seg_end = max(seg_start, float(getattr(seg, "end", seg_start) or seg_start))
                cues.append(
                    SubtitleCue(
                        id=f"cue-{len(cues) + 1}",
                        start_sec=round(seg_start, 3),
                        end_sec=round(seg_end, 3),
                        text=seg_text,
                        words=[],
                    )
                )
            continue

        chunk: list[WordTiming] = []
        for wt in word_timings:
            if chunk and (
                len(chunk) >= _MAX_WORDS_PER_CUE
                or (wt.start_sec - chunk[-1].end_sec) > _PAUSE_BREAK_SEC
            ):
                _flush_word_chunk(chunk, cues)
            chunk.append(wt)
            if _is_sentence_end(wt.word):
                _flush_word_chunk(chunk, cues)
        _flush_word_chunk(chunk, cues)

    return cues
