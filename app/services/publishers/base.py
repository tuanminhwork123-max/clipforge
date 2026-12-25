from __future__ import annotations

from dataclasses import dataclass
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
