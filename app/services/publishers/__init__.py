from __future__ import annotations

from typing import Any

from app.config import Settings
from app.schemas import (
    AccountCapabilities,
    AppError,
    PublishOutcome,
    SocialPlatform,
)
from app.services.publishers.base import (
    SOCIAL_PLATFORMS,
    PublishPayload,
    SocialPublisher,
)


class _UnconfiguredPublisher:
    """Fallback publisher returned until platform OAuth/upload adapters are wired."""

    def __init__(self, platform: SocialPlatform) -> None:
        self.platform = platform

    def capabilities(self) -> AccountCapabilities:
        return AccountCapabilities(
            supports_direct_public=False,
            supports_draft=False,
            notes=f"{self.platform} publisher is not configured.",
        )

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        raise AppError(
            503,
            "PLATFORM_NOT_CONFIGURED",
            f"OAuth client credentials are not configured for '{self.platform}'.",
        )

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        raise AppError(
            503,
            "PLATFORM_NOT_CONFIGURED",
            f"OAuth client credentials are not configured for '{self.platform}'.",
        )

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        raise RuntimeError(f"Publisher for '{self.platform}' is not configured.")


def get_publishers(settings: Settings) -> dict[SocialPlatform, SocialPublisher]:
    """Build the SocialPublisher registry for all supported social platforms."""
    _ = settings
    return {platform: _UnconfiguredPublisher(platform) for platform in SOCIAL_PLATFORMS}


__all__ = [
    "PublishPayload",
    "SOCIAL_PLATFORMS",
    "SocialPublisher",
    "get_publishers",
]
