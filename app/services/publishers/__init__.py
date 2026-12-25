from __future__ import annotations

from app.config import Settings
from app.schemas import SocialPlatform
from app.services.publishers.base import (
    SOCIAL_PLATFORMS,
    PublishPayload,
    SocialPublisher,
)
from app.services.publishers.facebook import FacebookReelsPublisher
from app.services.publishers.instagram import InstagramReelsPublisher
from app.services.publishers.tiktok import TikTokPublisher
from app.services.publishers.youtube import YouTubePublisher


def get_publishers(settings: Settings) -> dict[SocialPlatform, SocialPublisher]:
    """Build the SocialPublisher registry for all supported social platforms."""
    return {
        "youtube": YouTubePublisher(
            client_id=settings.youtube_client_id,
            client_secret=settings.youtube_client_secret,
        ),
        "tiktok": TikTokPublisher(
            client_key=settings.tiktok_client_key,
            client_secret=settings.tiktok_client_secret,
        ),
        "facebook": FacebookReelsPublisher(
            app_id=settings.meta_app_id,
            app_secret=settings.meta_app_secret,
        ),
        "instagram": InstagramReelsPublisher(
            app_id=settings.meta_app_id,
            app_secret=settings.meta_app_secret,
        ),
    }


__all__ = [
    "FacebookReelsPublisher",
    "InstagramReelsPublisher",
    "PublishPayload",
    "SOCIAL_PLATFORMS",
    "SocialPublisher",
    "TikTokPublisher",
    "YouTubePublisher",
    "get_publishers",
]
