from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.schemas import AccountCapabilities, PrivacyMode, PublishOutcome, SocialPlatform

SOCIAL_PLATFORMS: tuple[SocialPlatform, ...] = (
    "youtube",
    "tiktok",
    "facebook",
    "instagram",
)


@dataclass(frozen=True)
class PublishPayload:
    """Normalized media and metadata passed to a SocialPublisher."""

    video_path: Path
    title: str
    description: str
    privacy: PrivacyMode


@runtime_checkable
class SocialPublisher(Protocol):
    """Contract implemented by each social platform OAuth and upload adapter."""

    platform: SocialPlatform

    def capabilities(self) -> AccountCapabilities: ...

    def build_auth_url(self, state: str, redirect_uri: str) -> str: ...

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]: ...

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome: ...


def compute_expires_at(expires_in: Any) -> str | None:
    """Convert a positive relative lifetime in seconds into an ISO-8601 UTC timestamp."""
    if isinstance(expires_in, bool):
        return None
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        return (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()
    return None


def redact_secrets(text: str, *secrets: str) -> str:
    """Scrub secret strings from text before surfacing errors or logs."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned
