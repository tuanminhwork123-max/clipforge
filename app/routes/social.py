from __future__ import annotations

import html as html_lib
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


def _validate_local_redirect_uri(
    redirect_uri: str, platform: SocialPlatform, settings: Settings
) -> str:
    parsed = urlparse(redirect_uri)
    expected_base = urlparse(settings.oauth_base_url)
    expected_port = expected_base.port or (80 if expected_base.scheme == "http" else 443)
    parsed_port = parsed.port or (80 if parsed.scheme == "http" else 443)
    expected_path = f"/api/social/{platform}/callback"
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed_port != expected_port
        or parsed.path != expected_path
        or parsed.query
        or parsed.fragment
    ):
        raise AppError(
            400,
            "INVALID_REDIRECT_URI",
            f"redirectUri must be a local URL matching {expected_path} on port {expected_port}.",
        )
    return redirect_uri


def _safe_json_for_script(payload: dict[str, Any]) -> str:
    return (
        json.dumps(payload)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _callback_html_response(
    *,
    status_code: int,
    title: str,
    body_text: str,
    message: dict[str, Any],
    target_origin: str,
) -> HTMLResponse:
    safe_title = html_lib.escape(title)
    safe_body = html_lib.escape(body_text)
    safe_json = _safe_json_for_script(message)
    safe_origin = _safe_json_for_script({"o": target_origin})[6:-1]  # quoted string literal
    page = (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{safe_title}</title></head>"
        f"<body><p>{safe_body}</p>"
        f"<script>if(window.opener){{window.opener.postMessage({safe_json},{safe_origin});}}"
        "window.close();</script></body></html>"
    )
    return HTMLResponse(content=page, status_code=status_code)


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
        redirect_uri = _validate_local_redirect_uri(
            payload.redirect_uri, platform, settings
        )
    else:
        redirect_uri = f"{settings.oauth_base_url.rstrip('/')}/api/social/{platform}/callback"

    label = payload.label if payload is not None else None
    state = token_store.issue_state(platform, redirect_uri, label=label)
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
    redirect_uri, label = token_store.consume_state_with_meta(state, platform)
    parsed_redir = urlparse(redirect_uri)
    target_origin = f"{parsed_redir.scheme}://{parsed_redir.netloc}"

    if error:
        err_msg = f"OAuth authorization failed: {error}"
        return _callback_html_response(
            status_code=400,
            title="ClipForge Social Error",
            body_text=err_msg,
            message={
                "type": "clipforge:oauth-error",
                "platform": platform,
                "error": err_msg,
            },
            target_origin=target_origin,
        )
    if not code:
        err_msg = "Missing authorization code."
        return _callback_html_response(
            status_code=400,
            title="ClipForge Social Error",
            body_text=err_msg,
            message={
                "type": "clipforge:oauth-error",
                "platform": platform,
                "error": err_msg,
            },
            target_origin=target_origin,
        )

    try:
        publisher = _require_publisher(publishers, platform)
        token_data = publisher.exchange_code(code, redirect_uri)
        account_id = token_store.save_account(platform, token_data, label=label)
    except Exception as exc:
        err_msg = str(exc) or "Social OAuth token exchange failed."
        return _callback_html_response(
            status_code=400,
            title="ClipForge Social Error",
            body_text=err_msg,
            message={
                "type": "clipforge:oauth-error",
                "platform": platform,
                "error": err_msg,
            },
            target_origin=target_origin,
        )

    message = {
        "type": "clipforge:oauth-complete",
        "platform": platform,
        "accountId": account_id,
        "connected": True,
        "accountName": token_data.get("account_name") or token_data.get("accountName"),
    }
    return _callback_html_response(
        status_code=200,
        title="ClipForge Social Connected",
        body_text="Account connected. You can close this window.",
        message=message,
        target_origin=target_origin,
    )


@router.delete("/social/accounts/{account_id}", status_code=204)
def disconnect_social_account_by_id(
    account_id: str,
    token_store: SocialTokenStore = Depends(get_token_store),
) -> Response:
    """Idempotently remove a specific connected social account by accountId."""
    token_store.delete_account(account_id)
    return Response(status_code=204)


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
    account_ids = list(dict.fromkeys(payload.account_ids))
    hash_payload: dict[str, Any] = {
        "clipId": clip_id,
        "platforms": platforms,
        "title": payload.title,
        "description": payload.description,
        "privacy": payload.privacy,
    }
    if account_ids:
        hash_payload["accountIds"] = account_ids
    req_hash = _request_hash("publish", project_id, hash_payload)

    def worker(job_id: str) -> None:
        def work() -> dict[str, Any]:
            publish_payload = PublishPayload(
                video_path=video_path,
                title=payload.title,
                description=payload.description,
                privacy=payload.privacy,
            )
            platform_results: dict[str, dict[str, Any]] = {}
            account_results: dict[str, dict[str, Any]] = {}

            if account_ids:
                total = len(account_ids)
                for idx, account_id in enumerate(account_ids):
                    acct = token_store.get_account(account_id)
                    platform_name = str(acct.get("platform") or "unknown") if acct else "unknown"
                    try:
                        if not acct:
                            raise RuntimeError(f"Account '{account_id}' is not connected.")
                        publisher = publishers.get(acct["platform"])
                        if publisher is None:
                            raise RuntimeError(f"No publisher registered for '{platform_name}'.")
                        outcome = publisher.publish(acct, publish_payload)
                        serialized = outcome.model_dump(by_alias=True, exclude_none=True)
                        serialized["platform"] = platform_name
                        serialized["accountName"] = acct.get("account_name") or acct.get("accountName")
                        serialized["label"] = acct.get("label")
                        account_results[account_id] = serialized
                        platform_results[platform_name] = serialized
                    except Exception as exc:
                        serialized = PublishOutcome(
                            status="FAILED",
                            error=str(exc),
                        ).model_dump(by_alias=True, exclude_none=True)
                        serialized["platform"] = platform_name
                        if acct:
                            serialized["accountName"] = acct.get("account_name") or acct.get("accountName")
                            serialized["label"] = acct.get("label")
                        account_results[account_id] = serialized
                        platform_results[platform_name] = serialized

                    store.update_job(job_id, progress=int(((idx + 1) / total) * 95))

                return {
                    "clipId": clip_id,
                    "accounts": account_results,
                    "platforms": platform_results,
                }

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
