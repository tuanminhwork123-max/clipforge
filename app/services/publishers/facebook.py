from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from app.schemas import AccountCapabilities, AppError, PublishOutcome, SocialPlatform
from app.services.publishers.base import PublishPayload

META_AUTH_URL = "https://www.facebook.com/v21.0/dialog/oauth"
META_GRAPH_BASE = "https://graph.facebook.com/v21.0"
META_TOKEN_URL = f"{META_GRAPH_BASE}/oauth/access_token"
META_ACCOUNTS_URL = f"{META_GRAPH_BASE}/me/accounts"
META_ACCOUNTS_FIELDS = "id,name,access_token,instagram_business_account{id,username}"
FACEBOOK_SCOPES = "pages_show_list,pages_read_engagement,pages_manage_posts"


def _redact_secrets(text: str, *secrets: str) -> str:
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def _compute_expires_at(expires_in: Any) -> str | None:
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        return (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()
    return None


def _meta_default_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    timeout = kwargs.pop("timeout", 60.0)
    try:
        resp = httpx.request(method, url, timeout=timeout, **kwargs)
    except httpx.HTTPError as exc:
        safe_url = url.split("?", 1)[0]
        raise RuntimeError(
            f"Meta API network error at {safe_url}: {type(exc).__name__}"
        ) from exc

    if resp.status_code >= 400:
        err_detail = f"HTTP {resp.status_code}"
        try:
            body = resp.json()
            if isinstance(body, dict):
                err_obj = body.get("error")
                if isinstance(err_obj, dict) and err_obj.get("message"):
                    err_detail = f"{err_detail} ({err_obj['message']})"
                elif body.get("error_description") or err_obj:
                    err_detail = f"{err_detail} ({body.get('error_description') or err_obj})"
        except Exception:
            pass
        raise RuntimeError(f"Meta API request failed: {err_detail}")
    return resp.json() if resp.content else {}


def _meta_check_payload(
    payload: Any, context: str, *secrets: str
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RuntimeError(f"{context}: unexpected response from Meta API.")
    err = payload.get("error")
    if err:
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or err.get("code") or "Unknown Meta API error"
        else:
            msg = str(err)
        raise RuntimeError(_redact_secrets(f"{context}: {msg}", *secrets))
    return payload


def _meta_request(
    request_fn: Callable[..., dict[str, Any]],
    method: str,
    url: str,
    *,
    context: str,
    secrets: tuple[str, ...] = (),
    **kwargs: Any,
) -> dict[str, Any]:
    try:
        resp = request_fn(method, url, **kwargs)
    except AppError:
        raise
    except Exception as exc:
        raise RuntimeError(_redact_secrets(str(exc), *secrets)) from exc
    return _meta_check_payload(resp, context, *secrets)


def _meta_require_configured(app_id: str, app_secret: str, label: str) -> None:
    if not app_id or not app_secret:
        raise AppError(
            503,
            "PLATFORM_NOT_CONFIGURED",
            f"{label} OAuth app credentials are not configured.",
        )


def _meta_build_auth_url(
    app_id: str,
    app_secret: str,
    scopes: str,
    state: str,
    redirect_uri: str,
    label: str,
) -> str:
    _meta_require_configured(app_id, app_secret, label)
    params = urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": scopes,
            "response_type": "code",
        }
    )
    return f"{META_AUTH_URL}?{params}"


def _meta_exchange_and_fetch_pages(
    request_fn: Callable[..., dict[str, Any]],
    app_id: str,
    app_secret: str,
    code: str,
    redirect_uri: str,
    label: str,
) -> tuple[str, str | None, list[dict[str, Any]]]:
    _meta_require_configured(app_id, app_secret, label)
    token_resp = _meta_request(
        request_fn,
        "GET",
        META_TOKEN_URL,
        context=f"{label} token exchange failed",
        secrets=(app_secret,),
        params={
            "client_id": app_id,
            "client_secret": app_secret,
            "redirect_uri": redirect_uri,
            "code": code,
        },
    )
    user_access_token = token_resp.get("access_token")
    if not user_access_token:
        raise RuntimeError(f"{label} token exchange did not return access_token.")

    accounts_resp = _meta_request(
        request_fn,
        "GET",
        META_ACCOUNTS_URL,
        context=f"{label} account discovery failed",
        secrets=(app_secret, str(user_access_token)),
        params={
            "fields": META_ACCOUNTS_FIELDS,
            "access_token": user_access_token,
        },
    )
    raw_pages = accounts_resp.get("data") or []
    pages = [page for page in raw_pages if isinstance(page, dict)]
    return str(user_access_token), _compute_expires_at(token_resp.get("expires_in")), pages


def _read_video_bytes(video_path: Path) -> bytes:
    if not video_path.is_file():
        raise RuntimeError(f"Video file not found: {video_path}")
    video_bytes = video_path.read_bytes()
    if len(video_bytes) == 0:
        raise RuntimeError("Video file is empty.")
    return video_bytes


def _format_caption(payload: PublishPayload) -> str:
    title = payload.title.strip()
    description = payload.description.strip()
    if title and description:
        return f"{title}\n\n{description}"
    return title or description


def _meta_rupload_binary(
    request_fn: Callable[..., dict[str, Any]],
    upload_url: str,
    access_token: str,
    video_bytes: bytes,
    label: str,
) -> None:
    upload_resp = _meta_request(
        request_fn,
        "POST",
        upload_url,
        context=f"{label} binary upload failed",
        secrets=(access_token,),
        headers={
            "Authorization": f"OAuth {access_token}",
            "offset": "0",
            "file_size": str(len(video_bytes)),
            "Content-Type": "application/octet-stream",
        },
        content=video_bytes,
    )
    if upload_resp.get("success") is False:
        raise RuntimeError(f"{label} binary upload was rejected by Meta rupload.")


class FacebookReelsPublisher:
    """Facebook Page Reels publisher via Meta Graph API v21.0 resumable upload."""

    platform: SocialPlatform = "facebook"

    def __init__(
        self,
        app_id: str = "",
        app_secret: str = "",
        request_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.app_id = app_id.strip()
        self.app_secret = app_secret.strip()
        self._request = request_fn or _meta_default_request

    def capabilities(self) -> AccountCapabilities:
        return AccountCapabilities(
            supports_direct_public=True,
            supports_draft=True,
            notes="Publishes Reels to your first managed Facebook Page; PRIVATE publishes as PUBLISHED.",
        )

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        return _meta_build_auth_url(
            self.app_id,
            self.app_secret,
            FACEBOOK_SCOPES,
            state,
            redirect_uri,
            "Facebook",
        )

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        _, expires_at, pages = _meta_exchange_and_fetch_pages(
            self._request,
            self.app_id,
            self.app_secret,
            code,
            redirect_uri,
            "Facebook",
        )
        for page in pages:
            page_id = page.get("id")
            page_access_token = page.get("access_token")
            if page_id and page_access_token:
                page_name = page.get("name")
                return {
                    "access_token": str(page_access_token),
                    "page_access_token": str(page_access_token),
                    "page_id": str(page_id),
                    "expires_at": expires_at,
                    "account_name": str(page_name) if page_name else str(page_id),
                }
        raise RuntimeError(
            "No managed Facebook Page with publishing access was found for this account."
        )

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        page_id = token_data.get("page_id")
        access_token = token_data.get("page_access_token") or token_data.get("access_token")
        if not page_id or not access_token:
            raise RuntimeError("Facebook page_id or access_token is missing.")

        video_bytes = _read_video_bytes(payload.video_path)
        page_id_str = str(page_id)
        access_token_str = str(access_token)
        reels_url = f"{META_GRAPH_BASE}/{page_id_str}/video_reels"

        start_resp = _meta_request(
            self._request,
            "POST",
            reels_url,
            context="Facebook Reels start failed",
            secrets=(access_token_str, self.app_secret),
            data={
                "upload_phase": "start",
                "access_token": access_token_str,
            },
        )
        video_id = start_resp.get("video_id")
        if not video_id:
            raise RuntimeError("Facebook Reels start did not return video_id.")
        video_id_str = str(video_id)
        upload_url = (
            start_resp.get("upload_url")
            or f"https://rupload.facebook.com/video-upload/v21.0/{video_id_str}"
        )

        _meta_rupload_binary(
            self._request,
            str(upload_url),
            access_token_str,
            video_bytes,
            "Facebook Reels",
        )

        video_state = "DRAFT" if payload.privacy == "DRAFT" else "PUBLISHED"
        finish_resp = _meta_request(
            self._request,
            "POST",
            reels_url,
            context="Facebook Reels finish failed",
            secrets=(access_token_str, self.app_secret),
            data={
                "upload_phase": "finish",
                "video_id": video_id_str,
                "video_state": video_state,
                "description": _format_caption(payload),
                "access_token": access_token_str,
            },
        )
        if finish_resp.get("success") is False:
            raise RuntimeError("Facebook Reels publish finish returned success=false.")

        post_id = str(finish_resp.get("post_id") or video_id_str)
        return PublishOutcome(
            status="SUCCEEDED",
            post_id=post_id,
            post_url=f"https://www.facebook.com/reel/{video_id_str}",
        )
