from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any, Callable
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Response

from app.config import Settings
from app.routes import get_settings_dep, get_store, utc_now_iso
from app.schemas import (
    AppError,
    BatchExportRequest,
    Clip,
    CreateClipRequest,
    Project,
    UpdateClipRequest,
    VideoSource,
)
from app.services.renderer import render_streamer_short
from app.services.transcriber import transcribe_segment
from app.services.youtube import download_clip_segment
from app.store import AppStore

router = APIRouter(prefix="/api/projects", tags=["clips"])

_SEGMENT_LOCKS: dict[str, threading.Lock] = {}
_SEGMENT_LOCKS_GUARD = threading.Lock()


def _segment_lock(key: str) -> threading.Lock:
    with _SEGMENT_LOCKS_GUARD:
        lock = _SEGMENT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SEGMENT_LOCKS[key] = lock
        return lock


def _require_project(store: AppStore, project_id: str) -> Project:
    project = store.get_project(project_id)
    if project is None:
        raise AppError(404, "NOT_FOUND", f"Project '{project_id}' not found")
    return project


def _find_clip_with_source(
    project: Project, clip_id: str
) -> tuple[VideoSource | None, int | None, int, Clip]:
    for src_idx, src in enumerate(project.sources):
        for clip_idx, clip in enumerate(src.clips):
            if clip.id == clip_id:
                return src, src_idx, clip_idx, clip
    for idx, clip in enumerate(project.clips):
        if clip.id == clip_id:
            return None, None, idx, clip
    raise AppError(404, "NOT_FOUND", f"Clip '{clip_id}' not found in project '{project.id}'")


def _find_clip(project: Project, clip_id: str) -> tuple[int, Clip]:
    _, _, clip_idx, clip = _find_clip_with_source(project, clip_id)
    return clip_idx, clip


def _request_hash(route_tag: str, project_id: str, payload: Any) -> str:
    canonical = json.dumps(
        {"route": route_tag, "projectId": project_id, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ensure_segment(
    project: Project,
    clip: Clip,
    settings: Settings,
    youtube_url: str | None = None,
) -> Path:
    segment_path = settings.cache_dir / f"{project.id}_{clip.id}.mp4"
    if segment_path.is_file():
        return segment_path

    with _segment_lock(str(segment_path.resolve())):
        if segment_path.is_file():
            return segment_path

        segment_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = segment_path.with_name(
            f"{segment_path.stem}.{uuid.uuid4().hex[:8]}.part.mp4"
        )
        try:
            cookie_kwargs: dict[str, str] = {}
            if getattr(settings, "ytdlp_cookies_file", ""):
                cookie_kwargs["cookies_file"] = settings.ytdlp_cookies_file
            if getattr(settings, "ytdlp_cookies_from_browser", ""):
                cookie_kwargs["cookies_from_browser"] = settings.ytdlp_cookies_from_browser
            download_clip_segment(
                youtube_url or project.youtube_url,
                clip.start_sec,
                clip.end_sec,
                tmp_path,
                settings.ffmpeg_path,
                **cookie_kwargs,
            )
            os.replace(tmp_path, segment_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return segment_path


def _run_job(
    store: AppStore,
    job_id: str,
    idempotency_key: str | None,
    work: Callable[[], dict[str, Any]],
) -> None:
    try:
        result = work()
        store.update_job(job_id, status="COMPLETED", progress=100, result=result)
        store.complete_idempotency(
            idempotency_key,
            job_id,
            {"jobId": job_id, "status": "IN_PROGRESS"},
        )
    except AppError as exc:
        store.update_job(
            job_id,
            status="FAILED",
            error={"code": exc.code, "message": exc.message},
        )
        store.fail_idempotency(idempotency_key)
    except Exception as exc:
        store.update_job(
            job_id,
            status="FAILED",
            error={"code": "JOB_ERROR", "message": str(exc)},
        )
        store.fail_idempotency(idempotency_key)


def _enqueue_job(
    store: AppStore,
    background_tasks: BackgroundTasks,
    job_type: str,
    idempotency_key: str | None,
    req_hash: str,
    worker: Callable[[str], None],
) -> dict[str, str]:
    cached = store.claim_idempotency(idempotency_key, req_hash)
    if cached is not None:
        return cached

    job = store.create_job(job_type)
    try:
        background_tasks.add_task(worker, job.id)
    except Exception:
        store.fail_idempotency(idempotency_key)
        raise
    return {"jobId": job.id, "status": "IN_PROGRESS"}


@router.post("/{project_id}/clips", status_code=201, response_model=Clip)
def create_clip(
    project_id: str,
    payload: CreateClipRequest,
    store: AppStore = Depends(get_store),
) -> Clip:
    """Create a manual clip range on an existing project video source."""

    def mutator(project: Project) -> Clip:
        if not project.sources:
            raise AppError(
                400,
                "NO_VIDEO_SOURCE",
                "Project has no video sources yet. Add a YouTube video first.",
            )
        target_src: VideoSource | None = None
        if payload.source_id:
            target_src = next(
                (s for s in project.sources if s.id == payload.source_id), None
            )
            if target_src is None:
                raise AppError(
                    404,
                    "NOT_FOUND",
                    f"Video source '{payload.source_id}' not found in project '{project.id}'",
                )
        else:
            target_src = project.sources[0]

        title = (
            payload.title.strip()
            if payload.title and payload.title.strip()
            else f"Clip {len(target_src.clips) + 1}"
        )
        clip = Clip(
            id=uuid.uuid4().hex[:12],
            title=title,
            start_sec=payload.start_sec,
            end_sec=payload.end_sec,
            hook_text=payload.hook_text or "",
            frame_ratio=payload.frame_ratio or "16:9",
        )
        target_src.clips.append(clip)
        project.sync_from_sources()
        project.updated_at = utc_now_iso()
        return clip

    _, created = store.update_project(project_id, mutator)
    return created


@router.patch("/{project_id}/clips/{clip_id}", response_model=Clip)
def update_clip(
    project_id: str,
    clip_id: str,
    payload: UpdateClipRequest,
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> Clip:
    """Update a clip's title, boundaries, hook text, or subtitle cues."""

    def mutator(project: Project) -> tuple[Clip, bool]:
        _, src_idx, clip_idx, clip = _find_clip_with_source(project, clip_id)
        new_start = payload.start_sec if payload.start_sec is not None else clip.start_sec
        new_end = payload.end_sec if payload.end_sec is not None else clip.end_sec
        if new_end <= new_start:
            raise AppError(422, "VALIDATION_ERROR", "endSec must be greater than startSec")

        updates = {
            field: value
            for field in (
                "title",
                "start_sec",
                "end_sec",
                "hook_text",
                "frame_ratio",
                "subtitles",
            )
            if (value := getattr(payload, field)) is not None
        }
        range_changed = (new_start, new_end) != (clip.start_sec, clip.end_sec)
        if (
            range_changed
            or "hook_text" in updates
            or "frame_ratio" in updates
            or "subtitles" in updates
        ):
            updates["output_filename"] = None
        updated_clip = clip.model_copy(update=updates)
        if src_idx is not None:
            project.sources[src_idx].clips[clip_idx] = updated_clip
        else:
            project.clips[clip_idx] = updated_clip
        project.sync_from_sources()
        project.updated_at = utc_now_iso()
        return updated_clip, range_changed

    _, (updated_clip, range_changed) = store.update_project(project_id, mutator)
    if range_changed:
        segment_path = settings.cache_dir / f"{project_id}_{clip_id}.mp4"
        with _segment_lock(str(segment_path.resolve())):
            segment_path.unlink(missing_ok=True)
    return updated_clip


@router.delete("/{project_id}/clips/{clip_id}", status_code=204)
def delete_clip(
    project_id: str,
    clip_id: str,
    store: AppStore = Depends(get_store),
) -> Response:
    """Idempotently remove a clip from an existing project."""

    def mutator(project: Project) -> None:
        changed = False
        for src in project.sources:
            kept = [clip for clip in src.clips if clip.id != clip_id]
            if len(kept) != len(src.clips):
                src.clips = kept
                changed = True
        if changed:
            project.sync_from_sources()
            project.updated_at = utc_now_iso()

    store.update_project(project_id, mutator)
    return Response(status_code=204)


@router.post("/{project_id}/clips/{clip_id}/transcribe", status_code=202)
def transcribe_clip(
    project_id: str,
    clip_id: str,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    """Queue a background Whisper transcription job for a clip."""
    project = _require_project(store, project_id)
    _find_clip_with_source(project, clip_id)

    def worker(job_id: str) -> None:
        def work() -> dict[str, Any]:
            store.update_job(job_id, progress=10)
            proj = _require_project(store, project_id)
            src, _, _, clip = _find_clip_with_source(proj, clip_id)
            segment_path = _ensure_segment(
                proj,
                clip,
                settings,
                youtube_url=src.youtube_url if src is not None else None,
            )

            store.update_job(job_id, progress=40)
            extra_kwargs = (
                {"ffmpeg_path": settings.ffmpeg_path} if settings.ffmpeg_path else {}
            )
            cues = transcribe_segment(
                segment_path,
                model_name=settings.whisper_model,
                **extra_kwargs,
            )

            def mutator(latest: Project) -> None:
                _, latest_src_idx, latest_clip_idx, latest_clip = _find_clip_with_source(
                    latest, clip_id
                )
                updated_clip = latest_clip.model_copy(update={"subtitles": cues})
                if latest_src_idx is not None:
                    latest.sources[latest_src_idx].clips[latest_clip_idx] = updated_clip
                else:
                    latest.clips[latest_clip_idx] = updated_clip
                latest.sync_from_sources()
                latest.updated_at = utc_now_iso()

            store.update_project(project_id, mutator)

            return {
                "clipId": clip_id,
                "subtitleCount": len(cues),
                "subtitles": [cue.model_dump(by_alias=True) for cue in cues],
            }

        _run_job(store, job_id, idempotency_key, work)

    return _enqueue_job(
        store,
        background_tasks,
        "transcribe",
        idempotency_key,
        _request_hash("transcribe", project_id, clip_id),
        worker,
    )


def _render_single_clip(
    store: AppStore,
    settings: Settings,
    project_id: str,
    clip_id: str,
) -> str:
    proj = _require_project(store, project_id)
    src, _, _, clip = _find_clip_with_source(proj, clip_id)
    segment_path = _ensure_segment(
        proj,
        clip,
        settings,
        youtube_url=src.youtube_url if src is not None else None,
    )

    output_filename = f"{proj.id}_{clip.id}.mp4"
    output_path = settings.outputs_dir / output_filename
    tmp_output_path = settings.outputs_dir / f"{proj.id}_{clip.id}.part.mp4"
    with _segment_lock(f"out:{output_path.resolve()}"):
        try:
            render_kwargs: dict[str, Any] = {}
            if clip.frame_ratio != "16:9":
                render_kwargs["frame_ratio"] = clip.frame_ratio
            render_streamer_short(
                input_path=segment_path,
                output_path=tmp_output_path,
                hook_text=clip.hook_text,
                cues=clip.subtitles,
                ffmpeg_path=settings.ffmpeg_path,
                prefer_nvenc=settings.nvenc_available,
                **render_kwargs,
            )
            settings.outputs_dir.mkdir(parents=True, exist_ok=True)
            tmp_output_path.replace(output_path)
        except Exception:
            if tmp_output_path.exists():
                tmp_output_path.unlink(missing_ok=True)
            raise

    def mutator(latest: Project) -> None:
        _, latest_src_idx, latest_clip_idx, latest_clip = _find_clip_with_source(
            latest, clip_id
        )
        updated_clip = latest_clip.model_copy(
            update={"output_filename": output_filename}
        )
        if latest_src_idx is not None:
            latest.sources[latest_src_idx].clips[latest_clip_idx] = updated_clip
        else:
            latest.clips[latest_clip_idx] = updated_clip
        latest.sync_from_sources()
        latest.updated_at = utc_now_iso()

    store.update_project(project_id, mutator)
    return output_filename


@router.post("/{project_id}/clips/{clip_id}/export", status_code=202)
def export_clip(
    project_id: str,
    clip_id: str,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    """Queue a background FFmpeg vertical Short export job for a single clip."""
    project = _require_project(store, project_id)
    _find_clip(project, clip_id)

    def worker(job_id: str) -> None:
        def work() -> dict[str, Any]:
            store.update_job(job_id, progress=10)
            output_filename = _render_single_clip(store, settings, project_id, clip_id)
            return {"clipId": clip_id, "outputFilename": output_filename}

        _run_job(store, job_id, idempotency_key, work)

    return _enqueue_job(
        store,
        background_tasks,
        "export",
        idempotency_key,
        _request_hash("export", project_id, clip_id),
        worker,
    )


@router.post("/{project_id}/export-batch", status_code=202)
def export_batch(
    project_id: str,
    payload: BatchExportRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    """Queue a background batch render job for multiple clips in a project."""
    project = _require_project(store, project_id)
    clip_ids = list(dict.fromkeys(payload.clip_ids))
    for cid in clip_ids:
        _find_clip(project, cid)

    def worker(job_id: str) -> None:
        def work() -> dict[str, Any]:
            outputs: list[dict[str, str]] = []
            total = len(clip_ids)
            for idx, cid in enumerate(clip_ids):
                output_filename = _render_single_clip(store, settings, project_id, cid)
                outputs.append({"clipId": cid, "outputFilename": output_filename})
                store.update_job(job_id, progress=int(((idx + 1) / total) * 95))
            return {"outputs": outputs}

        _run_job(store, job_id, idempotency_key, work)

    return _enqueue_job(
        store,
        background_tasks,
        "export-batch",
        idempotency_key,
        _request_hash("export-batch", project_id, sorted(clip_ids)),
        worker,
    )
