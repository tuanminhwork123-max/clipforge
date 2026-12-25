from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Response
from fastapi.responses import HTMLResponse

from app.config import Settings
from app.routes import (
    get_publishers_dep,
    get_settings_dep,
    get_store,
    get_token_store,
)
from app.routes.clips import (
    _enqueue_job,
    _find_clip,
    _request_hash,
    _require_project,
    _run_job,
)
from app.schemas import (
    AppError,
    PublishOutcome,
    PublishRequest,
    SocialAccountsResponse,
    SocialConnectRequest,
    SocialConnectResponse,
    SocialPlatform,
)
from app.services.publishers.base import PublishPayload, SocialPublisher
from app.services.publishers.token_store import SocialTokenStore
from app.store import AppStore

router = APIRouter(prefix="/api", tags=["social"])


def _require_publisher(
    publishers: dict[SocialPlatform, SocialPublisher],
    platform: SocialPlatform,
) -> SocialPublisher:
    publisher = publishers.get(platform)
    if publisher is None:
        raise AppError(
            503,
            "PLATFORM_NOT_CONFIGURED",
            f"Publisher for '{platform}' is not available.",
        )
    return publisher


def _validate_local_redirect_uri(redirect_uri: str) -> str:
    parsed = urlparse(redirect_uri)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise AppError(
            400,
            "INVALID_REDIRECT_URI",
            "redirectUri must start with http://127.0.0.1 or http://localhost.",
        )
    return redirect_uri


@router.get("/social/accounts", response_model=SocialAccountsResponse)
def list_social_accounts(
    token_store: SocialTokenStore = Depends(get_token_store),
    publishers: dict[SocialPlatform, SocialPublisher] = Depends(get_publishers_dep),
) -> SocialAccountsResponse:
    """Return connection status and capabilities for all supported social platforms."""
    return SocialAccountsResponse(accounts=token_store.list_statuses(publishers))


@router.post("/social/{platform}/connect", response_model=SocialConnectResponse)
def connect_social_account(
    platform: SocialPlatform,
    payload: SocialConnectRequest | None = None,
    settings: Settings = Depends(get_settings_dep),
    token_store: SocialTokenStore = Depends(get_token_store),
    publishers: dict[SocialPlatform, SocialPublisher] = Depends(get_publishers_dep),
) -> SocialConnectResponse:
    """Initiate OAuth authorization for a social platform with a one-time CSRF state."""
    publisher = _require_publisher(publishers, platform)
    if payload is not None and payload.redirect_uri is not None:
        redirect_uri = _validate_local_redirect_uri(payload.redirect_uri)
    else:
        redirect_uri = f"{settings.oauth_base_url.rstrip('/')}/api/social/{platform}/callback"

    state = token_store.issue_state(platform, redirect_uri)
    auth_url = publisher.build_auth_url(state, redirect_uri)
    return SocialConnectResponse(auth_url=auth_url, state=state)


@router.get("/social/{platform}/callback", response_class=HTMLResponse)
def oauth_callback(
    platform: SocialPlatform,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    token_store: SocialTokenStore = Depends(get_token_store),
    publishers: dict[SocialPlatform, SocialPublisher] = Depends(get_publishers_dep),
) -> HTMLResponse:
    """Handle OAuth callback, verify CSRF state once, store tokens, and notify opener."""
    redirect_uri = token_store.consume_state(state, platform)
    if error:
        raise AppError(400, "OAUTH_ERROR", f"OAuth authorization failed: {error}")
    if not code:
        raise AppError(400, "MISSING_OAUTH_CODE", "Missing authorization code.")

    publisher = _require_publisher(publishers, platform)
    token_data = publisher.exchange_code(code, redirect_uri)
    token_store.save_tokens(platform, token_data)

    message = {
        "type": "clipforge:oauth-complete",
        "platform": platform,
        "connected": True,
        "accountName": token_data.get("account_name") or token_data.get("accountName"),
    }
    safe_json = json.dumps(message).replace("</", "<\\/")
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>ClipForge Social Connected</title></head>"
        "<body><p>Account connected. You can close this window.</p>"
        f"<script>if(window.opener){{window.opener.postMessage({safe_json},'*');}}"
        "window.close();</script></body></html>"
    )
    return HTMLResponse(content=html, status_code=200)


@router.delete("/social/{platform}/disconnect", status_code=204)
def disconnect_social_account(
    platform: SocialPlatform,
    token_store: SocialTokenStore = Depends(get_token_store),
) -> Response:
    """Idempotently remove stored OAuth tokens for a social platform."""
    token_store.delete_tokens(platform)
    return Response(status_code=204)


@router.post("/projects/{project_id}/clips/{clip_id}/publish", status_code=202)
def publish_clip(
    project_id: str,
    clip_id: str,
    payload: PublishRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    store: AppStore = Depends(get_store),
    settings: Settings = Depends(get_settings_dep),
    token_store: SocialTokenStore = Depends(get_token_store),
    publishers: dict[SocialPlatform, SocialPublisher] = Depends(get_publishers_dep),
) -> dict[str, str]:
    """Queue a multi-platform publish job with per-platform failure isolation."""
    project = _require_project(store, project_id)
    _, clip = _find_clip(project, clip_id)

    if not clip.output_filename:
        raise AppError(
            400,
            "CLIP_NOT_EXPORTED",
            "Clip must be exported before publishing.",
        )
    video_path = settings.outputs_dir / clip.output_filename
    if not video_path.is_file():
        raise AppError(
            400,
            "CLIP_NOT_EXPORTED",
            "Exported clip video file is missing.",
        )

    platforms = list(dict.fromkeys(payload.platforms))
    req_hash = _request_hash(
        "publish",
        project_id,
        {
            "clipId": clip_id,
            "platforms": platforms,
            "title": payload.title,
            "description": payload.description,
            "privacy": payload.privacy,
        },
    )

    def worker(job_id: str) -> None:
        def work() -> dict[str, Any]:
            publish_payload = PublishPayload(
                video_path=video_path,
                title=payload.title,
                description=payload.description,
                privacy=payload.privacy,
            )
            platform_results: dict[str, dict[str, Any]] = {}
            total = len(platforms)

            for idx, platform in enumerate(platforms):
                try:
                    publisher = publishers.get(platform)
                    if publisher is None:
                        raise RuntimeError(f"No publisher registered for '{platform}'.")
                    token_data = token_store.get_tokens(platform)
                    if not token_data:
                        raise RuntimeError(f"Platform '{platform}' is not connected.")
                    outcome = publisher.publish(token_data, publish_payload)
                    platform_results[platform] = outcome.model_dump(
                        by_alias=True, exclude_none=True
                    )
                except Exception as exc:
                    platform_results[platform] = PublishOutcome(
                        status="FAILED",
                        error=str(exc),
                    ).model_dump(by_alias=True, exclude_none=True)

                store.update_job(job_id, progress=int(((idx + 1) / total) * 95))

            return {"clipId": clip_id, "platforms": platform_results}

        _run_job(store, job_id, idempotency_key, work)

    return _enqueue_job(
        store,
        background_tasks,
        "publish",
        idempotency_key,
        req_hash,
        worker,
    )
