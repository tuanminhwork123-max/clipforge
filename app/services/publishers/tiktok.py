from __future__ import annotations

import time
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from app.schemas import AccountCapabilities, AppError, PublishOutcome, SocialPlatform
from app.services.publishers.base import PublishPayload, compute_expires_at, redact_secrets

TIKTOK_AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_CREATOR_INFO_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
TIKTOK_DIRECT_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_INBOX_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
TIKTOK_STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
TIKTOK_SCOPES = "user.info.basic,video.publish,video.upload"


def _default_request_fn(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    timeout = kwargs.pop("timeout", 60.0)
    safe_url = url.split("?", 1)[0]
    try:
        resp = httpx.request(method, url, timeout=timeout, **kwargs)
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"TikTok API network error at {safe_url}: {type(exc).__name__}"
        ) from exc
    if resp.status_code >= 400:
        err_detail = f"HTTP {resp.status_code}"
        try:
            body = resp.json()
            if isinstance(body, dict):
                err_obj = body.get("error")
                if isinstance(err_obj, dict) and err_obj.get("code"):
                    err_detail = f"{err_detail} ({err_obj.get('code')}: {err_obj.get('message', '')})"
                elif body.get("error_description") or err_obj:
                    err_detail = f"{err_detail} ({body.get('error_description') or err_obj})"
        except Exception:
            pass
        raise RuntimeError(f"TikTok API request failed: {err_detail}")
    return resp.json() if resp.content else {}


def _check_tiktok_payload(payload: dict[str, Any], *secrets: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected response from TikTok API.")
    err = payload.get("error")
    if isinstance(err, str) and err:
        desc = payload.get("error_description") or err
        raise RuntimeError(redact_secrets(f"TikTok OAuth error: {desc}", *secrets))
    if isinstance(err, dict):
        code = err.get("code")
        if code not in (None, "", "ok"):
            msg = err.get("message") or code
            raise RuntimeError(redact_secrets(f"TikTok API error ({code}): {msg}", *secrets))
    return payload


class TikTokPublisher:
    """TikTok Content Posting API v2 (FILE_UPLOAD & inbox draft) and OAuth v2 adapter."""

    platform: SocialPlatform = "tiktok"

    def __init__(
        self,
        client_key: str = "",
        client_secret: str = "",
        request_fn: Callable[..., dict[str, Any]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_polls: int = 20,
        poll_interval_sec: float = 2.0,
    ) -> None:
        self.client_key = client_key.strip()
        self.client_secret = client_secret.strip()
        self._request = request_fn or _default_request_fn
        self._sleep = sleep_fn
        self._max_polls = max_polls
        self._poll_interval_sec = poll_interval_sec

    def _require_configured(self) -> None:
        if not self.client_key or not self.client_secret:
            raise AppError(
                503,
                "PLATFORM_NOT_CONFIGURED",
                "TikTok OAuth client credentials are not configured.",
            )

    def capabilities(self) -> AccountCapabilities:
        return AccountCapabilities(
            supports_direct_public=True,
            supports_draft=True,
            notes="Unaudited apps default direct posts to SELF_ONLY; drafts go to user inbox.",
        )

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        self._require_configured()
        params = urlencode(
            {
                "client_key": self.client_key,
                "scope": TIKTOK_SCOPES,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"{TIKTOK_AUTH_URL}?{params}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        self._require_configured()
        try:
            raw_resp = self._request(
                "POST",
                TIKTOK_TOKEN_URL,
                data={
                    "client_key": self.client_key,
                    "client_secret": self.client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except AppError:
            raise
        except Exception as exc:
            raise RuntimeError(redact_secrets(str(exc), self.client_secret)) from exc
        payload = _check_tiktok_payload(raw_resp, self.client_secret)
        token_body = payload.get("data") if isinstance(payload.get("data"), dict) and "access_token" not in payload else payload
        access_token = token_body.get("access_token")
        if not access_token:
            raise RuntimeError("TikTok token exchange did not return access_token.")

        account_name = token_body.get("display_name") or token_body.get("open_id")
        return {
            "access_token": access_token,
            "refresh_token": token_body.get("refresh_token"),
            "expires_at": compute_expires_at(token_body.get("expires_in")),
            "account_name": str(account_name) if account_name else None,
        }

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        access_token = token_data.get("access_token")
        if not access_token:
            raise RuntimeError("TikTok access_token is missing.")
        if not payload.video_path.is_file():
            raise RuntimeError(f"Video file not found: {payload.video_path}")

        video_bytes = payload.video_path.read_bytes()
        video_size = len(video_bytes)
        if video_size == 0:
            raise RuntimeError("Video file is empty.")

        auth_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        source_info = {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": video_size,
            "total_chunk_count": 1,
        }

        if payload.privacy == "DRAFT":
            init_resp = _check_tiktok_payload(
                self._request(
                    "POST",
                    TIKTOK_INBOX_INIT_URL,
                    headers=auth_headers,
                    json={"source_info": source_info},
                )
            )
            expected_statuses = {"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"}
        else:
            creator_resp = _check_tiktok_payload(
                self._request(
                    "POST",
                    TIKTOK_CREATOR_INFO_URL,
                    headers=auth_headers,
                    json={},
                )
            )
            options = creator_resp.get("data", {}).get("privacy_level_options") or ["SELF_ONLY"]
            privacy_level = (
                "PUBLIC_TO_EVERYONE"
                if payload.privacy == "PUBLIC" and "PUBLIC_TO_EVERYONE" in options
                else "SELF_ONLY"
            )
            caption = f"{payload.title} {payload.description}".strip()[:2200]
            init_resp = _check_tiktok_payload(
                self._request(
                    "POST",
                    TIKTOK_DIRECT_INIT_URL,
                    headers=auth_headers,
                    json={
                        "post_info": {
                            "title": caption,
                            "privacy_level": privacy_level,
                            "disable_duet": False,
                            "disable_comment": False,
                            "disable_stitch": False,
                        },
                        "source_info": source_info,
                    },
                )
            )
            expected_statuses = {"PUBLISH_COMPLETE"}

        init_data = init_resp.get("data", {})
        publish_id = init_data.get("publish_id")
        upload_url = init_data.get("upload_url")
        if not publish_id or not upload_url:
            raise RuntimeError("TikTok publish init did not return publish_id and upload_url.")

        self._request(
            "PUT",
            upload_url,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(video_size),
                "Content-Range": f"bytes 0-{video_size - 1}/{video_size}",
            },
            content=video_bytes,
        )

        for _ in range(self._max_polls):
            status_resp = _check_tiktok_payload(
                self._request(
                    "POST",
                    TIKTOK_STATUS_URL,
                    headers=auth_headers,
                    json={"publish_id": publish_id},
                )
            )
            status_data = status_resp.get("data", {})
            status = status_data.get("status")
            if status in expected_statuses:
                public_ids = status_data.get("publicaly_available_post_id") or []
                post_id = str(public_ids[0]) if public_ids else str(publish_id)
                return PublishOutcome(status="SUCCEEDED", post_id=post_id)
            if status == "FAILED":
                reason = status_data.get("fail_reason") or "Unknown TikTok failure"
                raise RuntimeError(f"TikTok publish failed: {reason}")
            self._sleep(self._poll_interval_sec)

        raise RuntimeError("TikTok publish timed out waiting for completion.")
