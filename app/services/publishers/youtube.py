from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlencode

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import httpx

from app.schemas import AccountCapabilities, AppError, PrivacyMode, PublishOutcome, SocialPlatform
from app.services.publishers.base import PublishPayload, compute_expires_at, redact_secrets

YOUTUBE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
YOUTUBE_SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload "
    "https://www.googleapis.com/auth/youtube.readonly"
)
_CHUNK_SIZE = 8 * 1024 * 1024
_PRIVACY_MAP: dict[PrivacyMode, str] = {
    "DRAFT": "private",
    "PRIVATE": "private",
    "PUBLIC": "public",
}


def _default_request_fn(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    timeout = kwargs.pop("timeout", 30.0)
    safe_url = url.split("?", 1)[0]
    try:
        resp = httpx.request(method, url, timeout=timeout, **kwargs)
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"YouTube API network error at {safe_url}: {type(exc).__name__}"
        ) from exc
    if resp.status_code >= 400:
        raise RuntimeError(f"YouTube API HTTP {resp.status_code} at {safe_url}")
    return resp.json() if resp.content else {}


class YouTubePublisher:
    """YouTube Data API v3 Shorts publisher and Google OAuth 2.0 adapter."""

    platform: SocialPlatform = "youtube"

    def __init__(
        self,
        client_id: str = "",
        client_secret: str = "",
        request_fn: Callable[..., dict[str, Any]] | None = None,
        service_factory: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self._request = request_fn or _default_request_fn
        self._service_factory = service_factory

    def _require_configured(self) -> None:
        if not self.client_id or not self.client_secret:
            raise AppError(
                503,
                "PLATFORM_NOT_CONFIGURED",
                "YouTube OAuth client credentials are not configured.",
            )

    def capabilities(self) -> AccountCapabilities:
        return AccountCapabilities(
            supports_direct_public=True,
            supports_draft=True,
            notes="Unverified Google OAuth apps may lock uploads as private.",
        )

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        self._require_configured()
        params = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": YOUTUBE_SCOPES,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"{YOUTUBE_AUTH_URL}?{params}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        self._require_configured()
        try:
            token_resp = self._request(
                "POST",
                YOUTUBE_TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
            )
        except AppError:
            raise
        except Exception as exc:
            raise RuntimeError(redact_secrets(str(exc), self.client_secret)) from exc
        access_token = token_resp.get("access_token")
        if token_resp.get("error") or not access_token:
            err = token_resp.get("error_description") or token_resp.get("error") or "Missing access_token"
            raise RuntimeError(
                redact_secrets(f"YouTube token exchange failed: {err}", self.client_secret)
            )

        account_name: str | None = None
        try:
            channel_resp = self._request(
                "GET",
                YOUTUBE_CHANNELS_URL,
                params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            items = channel_resp.get("items") or []
            if items and isinstance(items[0], dict):
                title = items[0].get("snippet", {}).get("title")
                if title:
                    account_name = str(title)
        except Exception:
            account_name = None

        return {
            "access_token": access_token,
            "refresh_token": token_resp.get("refresh_token"),
            "expires_at": compute_expires_at(token_resp.get("expires_in")),
            "account_name": account_name,
        }

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        access_token = token_data.get("access_token")
        if not access_token:
            raise RuntimeError("YouTube access_token is missing.")
        if not payload.video_path.is_file():
            raise RuntimeError(f"Video file not found: {payload.video_path}")

        title = payload.title.strip()
        if "#shorts" not in title.lower() and "#shorts" not in payload.description.lower():
            title = f"{title} #Shorts"

        if self._service_factory is not None:
            youtube = self._service_factory(token_data)
        else:
            creds = Credentials(
                token=access_token,
                refresh_token=token_data.get("refresh_token"),
                token_uri=YOUTUBE_TOKEN_URL,
                client_id=self.client_id or None,
                client_secret=self.client_secret or None,
            )
            youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

        media = MediaFileUpload(
            str(payload.video_path),
            mimetype="video/mp4",
            chunksize=_CHUNK_SIZE,
            resumable=True,
        )
        body = {
            "snippet": {
                "title": title,
                "description": payload.description,
                "categoryId": "22",
            },
            "status": {
                "privacyStatus": _PRIVACY_MAP[payload.privacy],
                "selfDeclaredMadeForKids": False,
            },
        }
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response: dict[str, Any] | None = None
        while response is None:
            _, response = request.next_chunk()

        video_id = response.get("id") if isinstance(response, dict) else None
        if not video_id:
            raise RuntimeError("YouTube upload did not return a video id.")

        return PublishOutcome(
            status="SUCCEEDED",
            post_id=str(video_id),
            post_url=f"https://youtube.com/shorts/{video_id}",
        )
