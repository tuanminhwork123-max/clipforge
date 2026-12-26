from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.config import Settings
from app.routes import get_settings_dep, get_store
from app.schemas import AppError, JobState
from app.store import AppStore

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=JobState)
def get_job(
    job_id: str,
    store: AppStore = Depends(get_store),
) -> JobState:
    """Return the current state of an asynchronous background job."""
    job = store.get_job(job_id)
    if job is None:
        raise AppError(404, "NOT_FOUND", f"Job '{job_id}' not found")
    return job


@router.get("/outputs/{filename}")
def get_output_file(
    filename: str,
    settings: Settings = Depends(get_settings_dep),
) -> FileResponse:
    """Stream a rendered MP4 output file safely from outputs_dir."""
    if not filename or ".." in filename or any(ch in filename for ch in ("/", "\\", "\x00", ":")):
        raise AppError(400, "INVALID_FILENAME", "Invalid output filename")

    outputs_root = settings.outputs_dir.resolve()
    target = (outputs_root / filename).resolve()
    if not target.is_relative_to(outputs_root) or target == outputs_root:
        raise AppError(400, "INVALID_FILENAME", "Invalid output filename")

    if not target.is_file():
        raise AppError(404, "NOT_FOUND", f"Output '{filename}' not found")

    return FileResponse(
        path=target,
        media_type="video/mp4",
        filename=filename,
        headers={"Cache-Control": "no-store"},
    )
