from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response

from app.config import Settings
from app.routes import get_settings_dep, get_store, utc_now_iso
from app.schemas import (
    AnalyzeProjectRequest,
    AppError,
    Clip,
    CreateProjectRequest,
    PaginatedProjectsResponse,
    PaginationMeta,
    Project,
    VideoSource,
)
from app.services.highlights import find_streamer_highlights
from app.services.youtube import fetch_video_context
from app.store import AppStore

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _build_video_source(
    payload: AnalyzeProjectRequest, settings: Settings
) -> VideoSource:
    cookie_kwargs: dict[str, str] = {}
    if getattr(settings, "ytdlp_cookies_file", ""):
        cookie_kwargs["cookies_file"] = settings.ytdlp_cookies_file
    if getattr(settings, "ytdlp_cookies_from_browser", ""):
        cookie_kwargs["cookies_from_browser"] = settings.ytdlp_cookies_from_browser
    meta = fetch_video_context(payload.youtube_url, **cookie_kwargs)
    api_key = (payload.gemini_api_key or "").strip() or settings.gemini_api_key
    suggestions = find_streamer_highlights(
        meta,
        api_key=api_key,
        max_clips=payload.max_clips,
    )
    clips = [
        Clip(
            id=uuid.uuid4().hex[:12],
            title=item.title,
            start_sec=item.start_sec,
            end_sec=item.end_sec,
            viral_score=item.viral_score,
            reason=item.reason,
            hook_options=list(item.hook_options),
            hook_text=item.hook_options[0] if item.hook_options else "",
        )
        for item in suggestions
    ]
    return VideoSource(
        id=uuid.uuid4().hex[:12],
        youtube_url=payload.youtube_url,
        video_id=meta.video_id,
        title=meta.title,
        duration_sec=meta.duration_sec,
        heatmap=meta.heatmap,
        clips=clips,
    )


@router.post("", status_code=201, response_model=Project)
def create_project(
    payload: CreateProjectRequest,
    store: AppStore = Depends(get_store),
) -> Project:
    """Create a named workspace Project ready to hold multiple video links."""
    name = payload.name.strip()
    if not name:
        raise AppError(422, "VALIDATION_ERROR", "Project name must not be empty")
    now = utc_now_iso()
    project = Project(
        id=uuid.uuid4().hex[:12],
        name=name,
        title=name,
        sources=[],
        created_at=now,
        updated_at=now,
    )
    return store.create_project(project)


@router.post("/analyze", status_code=201, response_model=Project)
def analyze_project(
    payload: AnalyzeProjectRequest,
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> Project:
    """Fetch YouTube metadata/transcript, detect highlights, and persist a new Project."""
    source = _build_video_source(payload, settings)
    now = utc_now_iso()
    project = Project(
        id=uuid.uuid4().hex[:12],
        name=source.title,
        title=source.title,
        sources=[source],
        created_at=now,
        updated_at=now,
    )
    return store.create_project(project)


@router.post("/{project_id}/sources/analyze", status_code=201, response_model=Project)
def analyze_project_source(
    project_id: str,
    payload: AnalyzeProjectRequest,
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> Project:
    """Analyze a new YouTube URL and append it as a VideoSource on an existing Project."""
    existing = store.get_project(project_id)
    if existing is None:
        raise AppError(404, "NOT_FOUND", f"Project '{project_id}' not found")

    source = _build_video_source(payload, settings)

    def mutator(project: Project) -> None:
        project.sources.append(source)
        project.sync_from_sources()
        project.updated_at = utc_now_iso()

    updated, _ = store.update_project(project_id, mutator)
    return updated


@router.delete("/{project_id}/sources/{source_id}", status_code=204)
def delete_project_source(
    project_id: str,
    source_id: str,
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    """Idempotently remove a VideoSource from a Project and clean its temporary segment cache."""

    def mutator(project: Project) -> list[str]:
        removed_clip_ids: list[str] = []
        kept_sources: list[VideoSource] = []
        for src in project.sources:
            if src.id == source_id:
                removed_clip_ids.extend(clip.id for clip in src.clips)
            else:
                kept_sources.append(src)
        if len(kept_sources) != len(project.sources):
            project.sources = kept_sources
            project.sync_from_sources()
            project.updated_at = utc_now_iso()
        return removed_clip_ids

    _, removed_clip_ids = store.update_project(project_id, mutator)
    for clip_id in removed_clip_ids:
        cached = settings.cache_dir / f"{project_id}_{clip_id}.mp4"
        cached.unlink(missing_ok=True)
    return Response(status_code=204)


@router.get("", response_model=PaginatedProjectsResponse)
def list_projects(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, alias="pageSize", ge=1, le=100),
    store: AppStore = Depends(get_store),
) -> PaginatedProjectsResponse:
    """Return a paginated summary list of saved projects."""
    summaries, total_items = store.list_projects(page=page, page_size=page_size)
    return PaginatedProjectsResponse(
        data=summaries,
        pagination=PaginationMeta(
            page=page,
            page_size=page_size,
            total_items=total_items,
            total_pages=store.total_pages(total_items, page_size),
        ),
    )


@router.get("/{project_id}", response_model=Project)
def get_project(
    project_id: str,
    store: AppStore = Depends(get_store),
) -> Project:
    """Fetch a single saved project by ID."""
    project = store.get_project(project_id)
    if project is None:
        raise AppError(404, "NOT_FOUND", f"Project '{project_id}' not found")
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    """Idempotently delete a project and its temporary segment cache while keeping rendered outputs."""
    store.delete_project(project_id)
    if settings.cache_dir.is_dir():
        for cached_file in settings.cache_dir.glob(f"{project_id}_*.mp4"):
            cached_file.unlink(missing_ok=True)
    return Response(status_code=204)
