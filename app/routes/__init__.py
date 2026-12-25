from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Request

from app.config import Settings
from app.store import AppStore


def get_store(request: Request) -> AppStore:
    """FastAPI dependency returning the active AppStore from app state."""
    return request.app.state.store


def get_settings_dep(request: Request) -> Settings:
    """FastAPI dependency returning the active Settings from app state."""
    return request.app.state.settings


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()
