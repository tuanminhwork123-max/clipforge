from __future__ import annotations

from collections.abc import Callable
import math
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Literal, TypeVar
import uuid

from app.schemas import AppError, JobState, Project, ProjectSummary

T = TypeVar("T")


class AppStore:
    """Thread-safe JSON project persistence, job state registry, and idempotency lock."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.projects_dir = data_dir / "projects"
        self._lock = threading.RLock()
        self._jobs: dict[str, JobState] = {}
        self._idempotency: dict[str, dict[str, Any]] = {}

    def _project_path(self, project_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            raise AppError(400, "INVALID_ID", "Invalid project identifier")
        return self.projects_dir / f"{project_id}.json"

    def _write_project_atomic(self, project: Project) -> Project:
        path = self._project_path(project.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = project.model_dump_json(by_alias=True, indent=2)

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp.write(payload)
                tmp.flush()
                tmp_path = tmp.name
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
        return project

    def create_project(self, project: Project) -> Project:
        with self._lock:
            return self._write_project_atomic(project)

    def save_project(self, project: Project) -> Project:
        with self._lock:
            return self._write_project_atomic(project)

    def update_project(
        self, project_id: str, mutator: Callable[[Project], T]
    ) -> tuple[Project, T]:
        """Atomically read, mutate, and persist a project under self._lock."""
        with self._lock:
            path = self._project_path(project_id)
            if not path.is_file():
                raise AppError(404, "NOT_FOUND", f"Project '{project_id}' not found")
            project = Project.model_validate_json(path.read_text(encoding="utf-8"))
            result = mutator(project)
            saved = self._write_project_atomic(project)
            return saved, result

    def get_project(self, project_id: str) -> Project | None:
        with self._lock:
            path = self._project_path(project_id)
            if not path.is_file():
                return None
            return Project.model_validate_json(path.read_text(encoding="utf-8"))

    def delete_project(self, project_id: str) -> bool:
        """Delete a persisted project JSON file idempotently."""
        with self._lock:
            path = self._project_path(project_id)
            if not path.is_file():
                return False
            path.unlink()
            return True

    def list_projects(
        self, page: int = 1, page_size: int = 20
    ) -> tuple[list[ProjectSummary], int]:
        with self._lock:
            if not self.projects_dir.is_dir():
                return [], 0

            projects: list[Project] = []
            for path in self.projects_dir.glob("*.json"):
                projects.append(
                    Project.model_validate_json(path.read_text(encoding="utf-8"))
                )

            projects.sort(key=lambda p: (p.updated_at, p.created_at), reverse=True)
            total_items = len(projects)
            start = (page - 1) * page_size
            end = start + page_size
            summaries = [
                ProjectSummary(
                    id=p.id,
                    name=p.name or p.title,
                    youtube_url=p.youtube_url,
                    video_id=p.video_id,
                    title=p.name or p.title,
                    duration_sec=p.duration_sec,
                    source_count=len(p.sources),
                    clip_count=len(p.clips),
                    created_at=p.created_at,
                    updated_at=p.updated_at,
                )
                for p in projects[start:end]
            ]
            return summaries, total_items

    @staticmethod
    def total_pages(total_items: int, page_size: int) -> int:
        return max(1, math.ceil(total_items / page_size)) if total_items else 0

    def claim_idempotency(
        self, key: str | None, request_hash: str
    ) -> dict[str, Any] | None:
        """Atomically claim an Idempotency-Key or return/raise on duplicate."""
        if not key:
            return None

        with self._lock:
            entry = self._idempotency.get(key)
            if entry is not None:
                if entry["request_hash"] != request_hash:
                    raise AppError(
                        422,
                        "IDEMPOTENCY_KEY_REUSED",
                        "Idempotency-Key was already used with a different request payload.",
                    )
                if entry["status"] == "IN_PROGRESS":
                    raise AppError(
                        409,
                        "IDEMPOTENCY_IN_PROGRESS",
                        "A request with this Idempotency-Key is already in progress.",
                    )
                return dict(entry["response"])

            self._idempotency[key] = {
                "request_hash": request_hash,
                "status": "IN_PROGRESS",
                "response": None,
            }
            return None

    def complete_idempotency(
        self,
        key: str | None,
        job_id: str,
        response: dict[str, Any] | None = None,
    ) -> None:
        """Record the completed job reference for future idempotent replays."""
        if not key:
            return

        with self._lock:
            entry = self._idempotency.get(key)
            if entry is None:
                return
            entry["status"] = "COMPLETED"
            entry["response"] = response or {"jobId": job_id, "status": "IN_PROGRESS"}

    def fail_idempotency(self, key: str | None) -> None:
        """Release an in-flight idempotency claim when job creation fails."""
        if not key:
            return

        with self._lock:
            self._idempotency.pop(key, None)

    def create_job(self, job_type: str) -> JobState:
        with self._lock:
            job = JobState(id=uuid.uuid4().hex, type=job_type)
            self._jobs[job.id] = job
            return job.model_copy(deep=True)

    def update_job(
        self,
        job_id: str,
        *,
        status: Literal["IN_PROGRESS", "COMPLETED", "FAILED"] | None = None,
        progress: int | None = None,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> JobState:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise AppError(404, "NOT_FOUND", f"Job '{job_id}' not found")

            updates: dict[str, Any] = {}
            if status is not None:
                updates["status"] = status
            if progress is not None:
                updates["progress"] = progress
            if result is not None:
                updates["result"] = result
            if error is not None:
                updates["error"] = error

            updated = job.model_copy(update=updates)
            self._jobs[job_id] = updated
            return updated.model_copy(deep=True)

    def get_job(self, job_id: str) -> JobState | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job is not None else None
