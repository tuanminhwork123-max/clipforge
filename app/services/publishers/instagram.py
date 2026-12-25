from __future__ import annotations

import time
from typing import Any, Callable

from app.schemas import AccountCapabilities, PublishOutcome, SocialPlatform
from app.services.publishers.base import PublishPayload
from app.services.publishers.facebook import (
    META_GRAPH_BASE,
    _format_caption,
    _meta_build_auth_url,
    _meta_default_request,
    _meta_exchange_and_fetch_pages,
    _meta_request,
    _meta_rupload_binary,
    _read_video_bytes,
    _redact_secrets,
)

INSTAGRAM_SCOPES = "instagram_basic,instagram_content_publish,pages_show_list"


class InstagramReelsPublisher:
    """Instagram Business Reels publisher via Meta Graph API v21.0 resumable upload."""

    platform: SocialPlatform = "instagram"

    def __init__(
        self,
        app_id: str = "",
        app_secret: str = "",
        request_fn: Callable[..., dict[str, Any]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_polls: int = 20,
        poll_interval_sec: float = 2.0,
    ) -> None:
        self.app_id = app_id.strip()
        self.app_secret = app_secret.strip()
        self._request = request_fn or _meta_default_request
        self._sleep = sleep_fn
        self._max_polls = max_polls
        self._poll_interval_sec = poll_interval_sec

    def capabilities(self) -> AccountCapabilities:
        return AccountCapabilities(
            supports_direct_public=True,
            supports_draft=False,
            notes="Publishes Reels to a linked Instagram Business Account; draft/private modes publish live.",
        )

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        return _meta_build_auth_url(
            self.app_id,
            self.app_secret,
            INSTAGRAM_SCOPES,
            state,
            redirect_uri,
            "Instagram",
        )

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        user_access_token, expires_at, pages = _meta_exchange_and_fetch_pages(
            self._request,
            self.app_id,
            self.app_secret,
            code,
            redirect_uri,
            "Instagram",
        )
        for page in pages:
            ig_acct = page.get("instagram_business_account")
            if isinstance(ig_acct, dict) and ig_acct.get("id"):
                ig_user_id = str(ig_acct["id"])
                account_name = ig_acct.get("username") or page.get("name") or ig_user_id
                return {
                    "access_token": user_access_token,
                    "ig_user_id": ig_user_id,
                    "expires_at": expires_at,
                    "account_name": str(account_name),
                }
        raise RuntimeError(
            "No linked Instagram Business Account was found on any managed Facebook Page."
        )

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        ig_user_id = token_data.get("ig_user_id")
        access_token = token_data.get("access_token")
        if not ig_user_id or not access_token:
            raise RuntimeError("Instagram ig_user_id or access_token is missing.")

        video_bytes = _read_video_bytes(payload.video_path)
        ig_user_id_str = str(ig_user_id)
        access_token_str = str(access_token)
        secrets = (access_token_str, self.app_secret)

        create_resp = _meta_request(
            self._request,
            "POST",
            f"{META_GRAPH_BASE}/{ig_user_id_str}/media",
            context="Instagram Reels container creation failed",
            secrets=secrets,
            data={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": _format_caption(payload),
                "access_token": access_token_str,
            },
        )
        container_id = create_resp.get("id")
        if not container_id:
            raise RuntimeError("Instagram media container creation did not return id.")
        container_id_str = str(container_id)
        upload_uri = (
            create_resp.get("uri")
            or f"https://rupload.facebook.com/ig-api-upload/v21.0/{container_id_str}"
        )

        _meta_rupload_binary(
            self._request,
            str(upload_uri),
            access_token_str,
            video_bytes,
            "Instagram Reels",
        )

        status_url = f"{META_GRAPH_BASE}/{container_id_str}"
        for poll_idx in range(self._max_polls):
            status_resp = _meta_request(
                self._request,
                "GET",
                status_url,
                context="Instagram Reels status check failed",
                secrets=secrets,
                params={
                    "fields": "status_code,status",
                    "access_token": access_token_str,
                },
            )
            status_code = str(status_resp.get("status_code") or "").upper()
            if status_code == "FINISHED":
                break
            if status_code in ("ERROR", "EXPIRED"):
                detail = status_resp.get("status") or status_code
                raise RuntimeError(
                    _redact_secrets(
                        f"Instagram Reels container failed ({status_code}): {detail}",
                        *secrets,
                    )
                )
            if poll_idx < self._max_polls - 1:
                self._sleep(self._poll_interval_sec)
        else:
            raise RuntimeError(
                "Instagram Reels container processing timed out waiting for FINISHED."
            )

        publish_resp = _meta_request(
            self._request,
            "POST",
            f"{META_GRAPH_BASE}/{ig_user_id_str}/media_publish",
            context="Instagram Reels publish failed",
            secrets=secrets,
            data={
                "creation_id": container_id_str,
                "access_token": access_token_str,
            },
        )
        media_id = publish_resp.get("id")
        if not media_id:
            raise RuntimeError("Instagram media_publish did not return media id.")

        return PublishOutcome(status="SUCCEEDED", post_id=str(media_id))
