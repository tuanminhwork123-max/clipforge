from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Request

from app.config import Settings
from app.schemas import SocialPlatform
from app.services.publishers.base import SocialPublisher
from app.services.publishers.token_store import SocialTokenStore
from app.store import AppStore


def get_store(request: Request) -> AppStore:
    """FastAPI dependency returning the active AppStore from app state."""
    return request.app.state.store


def get_settings_dep(request: Request) -> Settings:
    """FastAPI dependency returning the active Settings from app state."""
    return request.app.state.settings


def get_token_store(request: Request) -> SocialTokenStore:
    """FastAPI dependency returning the active SocialTokenStore from app state."""
    return request.app.state.token_store


def get_publishers_dep(request: Request) -> dict[SocialPlatform, SocialPublisher]:
    """FastAPI dependency returning the active SocialPublisher registry."""
    return request.app.state.publishers


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()
