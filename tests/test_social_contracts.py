from __future__ import annotations

from pathlib import Path
import threading
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.schemas import (
    AccountCapabilities,
    AppError,
    Clip,
    HeatmapPoint,
    Project,
    PublishOutcome,
    SocialPlatform,
)
from app.services.publishers.base import PublishPayload
from app.services.publishers.token_store import SocialTokenStore
from app.store import AppStore


class FakePublisher:
    """In-memory SocialPublisher implementation for contract and isolation tests."""

    def __init__(
        self,
        platform: SocialPlatform,
        *,
        supports_direct_public: bool = True,
        supports_draft: bool = True,
        notes: str = "",
        publish_fn: Any = None,
        exchange_payload: dict[str, Any] | None = None,
    ) -> None:
        self.platform = platform
        self._caps = AccountCapabilities(
            supports_direct_public=supports_direct_public,
            supports_draft=supports_draft,
            notes=notes,
        )
        self._publish_fn = publish_fn
        self._exchange_payload = exchange_payload or {
            "access_token": f"SECRET_{platform.upper()}_ACCESS",
            "refresh_token": f"SECRET_{platform.upper()}_REFRESH",
            "account_name": f"{platform.title()}Creator",
            "expires_at": "2026-12-31T00:00:00Z",
        }

    def capabilities(self) -> AccountCapabilities:
        return self._caps

    def build_auth_url(self, state: str, redirect_uri: str) -> str:
        return f"https://auth.{self.platform}.example/authorize?state={state}&redirect_uri={redirect_uri}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        return dict(self._exchange_payload)

    def publish(
        self, token_data: dict[str, Any], payload: PublishPayload
    ) -> PublishOutcome:
        if self._publish_fn is not None:
            return self._publish_fn(token_data, payload)
        return PublishOutcome(
            status="SUCCEEDED",
            post_id=f"{self.platform}-post-123",
            post_url=f"https://{self.platform}.example/watch/123",
        )


def _make_settings(tmp_path: Path) -> Settings:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        outputs_dir=tmp_path / "outputs",
        ffmpeg_path=None,
        ffprobe_path=None,
        gemini_api_key="",
        whisper_model="medium",
        port=8000,
    )
    settings.ensure_dirs()
    return settings


def _make_project(
    project_id: str = "proj-social",
    clip_id: str = "clip-social",
    output_filename: str | None = None,
) -> Project:
    return Project(
        id=project_id,
        youtube_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        video_id="dQw4w9WgXcQ",
        title="ClipForge Social Test",
        duration_sec=300.0,
        heatmap=[HeatmapPoint(start_sec=10.0, end_sec=20.0, value=0.9)],
        clips=[
            Clip(
                id=clip_id,
                title="Crazy Clutch",
                start_sec=10.0,
                end_sec=40.0,
                viral_score=95,
                reason="Big reaction",
                hook_options=["WAIT FOR IT"],
                hook_text="WAIT FOR IT",
                subtitles=[],
                output_filename=output_filename,
            )
        ],
        created_at="2026-12-25T10:00:00+00:00",
        updated_at="2026-12-25T10:00:00+00:00",
    )


def _make_publishers(**overrides: FakePublisher) -> dict[SocialPlatform, FakePublisher]:
    pubs: dict[SocialPlatform, FakePublisher] = {
        "youtube": FakePublisher("youtube", notes="Unverified projects may lock uploads private"),
        "tiktok": FakePublisher(
            "tiktok",
            supports_direct_public=False,
            supports_draft=True,
            notes="Unaudited apps post to private/inbox only",
        ),
        "facebook": FakePublisher("facebook", supports_draft=False),
        "instagram": FakePublisher("instagram", supports_draft=False),
    }
    pubs.update(overrides)
    return pubs


def test_social_accounts_redacts_tokens_and_lists_all_four_platforms(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    token_store = SocialTokenStore(settings.secrets_dir)
    token_store.save_tokens(
        "youtube",
        {
            "access_token": "SECRET_ACCESS",
            "refresh_token": "SECRET_REFRESH",
            "account_name": "SpeedClips",
            "expires_at": "2026-12-31T00:00:00Z",
        },
    )

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(),
    )
    client = TestClient(app)

    res = client.get("/api/social/accounts")
    assert res.status_code == 200
    assert "SECRET_ACCESS" not in res.text
    assert "SECRET_REFRESH" not in res.text
    assert "access_token" not in res.text
    assert "refresh_token" not in res.text

    body = res.json()
    accounts = {acct["platform"]: acct for acct in body["accounts"]}
    assert set(accounts.keys()) == {"youtube", "tiktok", "facebook", "instagram"}

    yt = accounts["youtube"]
    assert yt["connected"] is True
    assert yt["accountName"] == "SpeedClips"
    assert yt["expiresAt"] == "2026-12-31T00:00:00Z"
    assert yt["capabilities"]["supportsDirectPublic"] is True
    assert yt["capabilities"]["supportsDraft"] is True
    assert "private" in yt["capabilities"]["notes"].lower()

    tt = accounts["tiktok"]
    assert tt["connected"] is False
    assert tt["accountName"] is None
    assert tt["capabilities"]["supportsDirectPublic"] is False
    assert tt["capabilities"]["supportsDraft"] is True

    assert (settings.secrets_dir / "social_tokens.json").is_file()


def test_oauth_connect_csrf_state_one_time_callback_and_disconnect(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    token_store = SocialTokenStore(settings.secrets_dir)
    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(),
    )
    client = TestClient(app)

    # Rejects open-redirect redirectUri
    bad_redirect = client.post(
        "/api/social/tiktok/connect",
        json={"redirectUri": "https://evil.example/steal"},
    )
    assert bad_redirect.status_code == 400
    assert bad_redirect.json()["error"]["code"] == "INVALID_REDIRECT_URI"

    bad_host = client.post(
        "/api/social/tiktok/connect",
        json={"redirectUri": "http://localhost.evil.com/callback"},
    )
    assert bad_host.status_code == 400
    assert bad_host.json()["error"]["code"] == "INVALID_REDIRECT_URI"

    # Rejects unsupported platform
    invalid_platform = client.post("/api/social/myspace/connect")
    assert invalid_platform.status_code == 422
    assert invalid_platform.json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid connect issues state & authUrl
    connect_res = client.post("/api/social/tiktok/connect")
    assert connect_res.status_code == 200
    connect_body = connect_res.json()
    state = connect_body["state"]
    assert state
    assert state in connect_body["authUrl"]

    # Forged state rejected
    forged = client.get("/api/social/tiktok/callback?code=oauth_code_123&state=forged")
    assert forged.status_code == 400
    assert forged.json()["error"]["code"] == "INVALID_OAUTH_STATE"

    # Cross-platform state rejected (and invalidated)
    yt_state = client.post("/api/social/youtube/connect").json()["state"]
    cross_platform = client.get(
        f"/api/social/tiktok/callback?code=oauth_code_123&state={yt_state}"
    )
    assert cross_platform.status_code == 400
    assert cross_platform.json()["error"]["code"] == "INVALID_OAUTH_STATE"

    # Valid state succeeds ONCE and returns safe HTML postMessage without leaking tokens/code
    cb_res = client.get(
        f"/api/social/tiktok/callback?code=oauth_code_123&state={state}"
    )
    assert cb_res.status_code == 200
    assert "text/html" in cb_res.headers["content-type"]
    assert "window.opener" in cb_res.text
    assert "postMessage" in cb_res.text
    assert "oauth_code_123" not in cb_res.text
    assert "SECRET_TIKTOK_ACCESS" not in cb_res.text
    assert "SECRET_TIKTOK_REFRESH" not in cb_res.text
    assert "access_token" not in cb_res.text
    assert "refresh_token" not in cb_res.text

    saved = token_store.get_tokens("tiktok")
    assert saved is not None
    assert saved["access_token"] == "SECRET_TIKTOK_ACCESS"

    # Replaying same state fails with 400 INVALID_OAUTH_STATE
    replay = client.get(
        f"/api/social/tiktok/callback?code=oauth_code_123&state={state}"
    )
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "INVALID_OAUTH_STATE"

    # Disconnect is 204 and idempotent
    disc1 = client.delete("/api/social/tiktok/disconnect")
    assert disc1.status_code == 204
    assert token_store.get_tokens("tiktok") is None

    disc2 = client.delete("/api/social/tiktok/disconnect")
    assert disc2.status_code == 204


def test_publish_requires_exported_clip_file(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    token_store = SocialTokenStore(settings.secrets_dir)

    # Case 1: output_filename is None
    store.create_project(_make_project("proj-no-out", "clip-1", output_filename=None))
    # Case 2: output_filename set but file missing on disk
    store.create_project(
        _make_project("proj-missing-file", "clip-1", output_filename="missing.mp4")
    )

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(),
    )
    client = TestClient(app)

    payload = {
        "platforms": ["youtube"],
        "title": "Insane Clutch",
        "description": "Stream highlight",
        "privacy": "PUBLIC",
    }

    r1 = client.post("/api/projects/proj-no-out/clips/clip-1/publish", json=payload)
    assert r1.status_code == 400
    assert r1.json()["error"]["code"] == "CLIP_NOT_EXPORTED"

    r2 = client.post("/api/projects/proj-missing-file/clips/clip-1/publish", json=payload)
    assert r2.status_code == 400
    assert r2.json()["error"]["code"] == "CLIP_NOT_EXPORTED"


def test_publish_isolates_per_platform_failures_and_completes_job(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    token_store = SocialTokenStore(settings.secrets_dir)

    output_name = "proj-1_clip-1.mp4"
    (settings.outputs_dir / output_name).write_bytes(b"fake-mp4")
    store.create_project(_make_project("proj-1", "clip-1", output_filename=output_name))

    token_store.save_tokens("youtube", {"access_token": "yt-tok", "account_name": "YT"})
    token_store.save_tokens("tiktok", {"access_token": "tt-tok", "account_name": "TT"})

    def fail_tiktok(_token_data: dict[str, Any], _payload: PublishPayload) -> PublishOutcome:
        raise RuntimeError("unaudited_client_can_only_post_to_private_accounts")

    publishers = _make_publishers(
        tiktok=FakePublisher("tiktok", publish_fn=fail_tiktok),
    )

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=publishers,
    )
    client = TestClient(app)

    res = client.post(
        "/api/projects/proj-1/clips/clip-1/publish",
        json={
            "platforms": ["youtube", "tiktok"],
            "title": "Ace Clutch #Shorts",
            "description": "Ranked stream",
            "privacy": "PUBLIC",
        },
    )
    assert res.status_code == 202
    job_id = res.json()["jobId"]

    job_res = client.get(f"/api/jobs/{job_id}")
    assert job_res.status_code == 200
    job = job_res.json()
    assert job["status"] == "COMPLETED"
    assert job["progress"] == 100
    assert job["result"]["platforms"]["youtube"] == {
        "status": "SUCCEEDED",
        "postId": "youtube-post-123",
        "postUrl": "https://youtube.example/watch/123",
    }
    assert job["result"]["platforms"]["tiktok"]["status"] == "FAILED"
    assert (
        "unaudited_client_can_only_post_to_private_accounts"
        in job["result"]["platforms"]["tiktok"]["error"]
    )


def test_publish_idempotency_key_conflict_mismatch_and_replay(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    token_store = SocialTokenStore(settings.secrets_dir)

    output_name = "proj-idem_clip-1.mp4"
    (settings.outputs_dir / output_name).write_bytes(b"fake-mp4")
    store.create_project(_make_project("proj-idem", "clip-1", output_filename=output_name))
    token_store.save_tokens("youtube", {"access_token": "yt-tok", "account_name": "YT"})

    gate = threading.Event()

    def slow_publish(_token_data: dict[str, Any], _payload: PublishPayload) -> PublishOutcome:
        gate.wait(timeout=2.0)
        return PublishOutcome(
            status="SUCCEEDED",
            post_id="yt-1",
            post_url="https://youtube.example/shorts/yt-1",
        )

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(youtube=FakePublisher("youtube", publish_fn=slow_publish)),
    )

    body_a = {
        "platforms": ["youtube"],
        "title": "Clip A",
        "description": "Desc",
        "privacy": "PUBLIC",
    }
    body_b = {
        "platforms": ["youtube"],
        "title": "Clip B",
        "description": "Desc",
        "privacy": "PUBLIC",
    }

    # Test 1: Completed replay & 422 payload mismatch via TestClient
    gate.set()
    client = TestClient(app)
    r1 = client.post(
        "/api/projects/proj-idem/clips/clip-1/publish",
        headers={"Idempotency-Key": "pub-key-1"},
        json=body_a,
    )
    assert r1.status_code == 202
    job_id = r1.json()["jobId"]

    r_replay = client.post(
        "/api/projects/proj-idem/clips/clip-1/publish",
        headers={"Idempotency-Key": "pub-key-1"},
        json=body_a,
    )
    assert r_replay.status_code == 202
    assert r_replay.json()["jobId"] == job_id

    r_mismatch = client.post(
        "/api/projects/proj-idem/clips/clip-1/publish",
        headers={"Idempotency-Key": "pub-key-1"},
        json=body_b,
    )
    assert r_mismatch.status_code == 422
    assert r_mismatch.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    # Test 2: 409 IDEMPOTENCY_IN_PROGRESS when claimed in-flight
    from app.routes.clips import _request_hash

    req_hash = _request_hash(
        "publish",
        "proj-idem",
        {"clipId": "clip-1", **body_a},
    )
    store.claim_idempotency("pub-key-inflight", req_hash)
    r_conflict = client.post(
        "/api/projects/proj-idem/clips/clip-1/publish",
        headers={"Idempotency-Key": "pub-key-inflight"},
        json=body_a,
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_IN_PROGRESS"


def test_default_publishers_expired_state_and_disconnected_platform_isolation(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    store = AppStore(settings.data_dir)
    # Default publishers (unconfigured) work for status listing and return 503 on connect
    default_app = create_app(store=store, settings=settings)
    default_client = TestClient(default_app)

    acct_res = default_client.get("/api/social/accounts")
    assert acct_res.status_code == 200
    assert len(acct_res.json()["accounts"]) == 4

    conn_res = default_client.post("/api/social/youtube/connect")
    assert conn_res.status_code == 503
    assert conn_res.json()["error"]["code"] == "PLATFORM_NOT_CONFIGURED"

    # Expired CSRF state rejected with 400 INVALID_OAUTH_STATE
    short_ttl_store = SocialTokenStore(settings.secrets_dir, state_ttl_sec=-1.0)
    expired_state = short_ttl_store.issue_state(
        "youtube", "http://127.0.0.1:8000/api/social/youtube/callback"
    )
    with pytest.raises(AppError) as exc_info:
        short_ttl_store.consume_state(expired_state, "youtube")
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "INVALID_OAUTH_STATE"

    # Disconnected platform in multi-platform publish fails in isolation
    output_name = "proj-disc_clip-1.mp4"
    (settings.outputs_dir / output_name).write_bytes(b"fake-mp4")
    store.create_project(_make_project("proj-disc", "clip-1", output_filename=output_name))
    token_store = SocialTokenStore(settings.secrets_dir)
    token_store.save_tokens("youtube", {"access_token": "yt-tok", "account_name": "YT"})

    # Also check XSS-safe escaping of </script> in callback accountName
    xss_pub = FakePublisher(
        "instagram",
        exchange_payload={
            "access_token": "ig-secret",
            "account_name": "</script><script>alert(1)</script>",
        },
    )
    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(instagram=xss_pub),
    )
    client = TestClient(app)

    ig_conn = client.post(
        "/api/social/instagram/connect",
        json={"redirectUri": "http://127.0.0.1:8000/api/social/instagram/callback"},
    )
    assert ig_conn.status_code == 200
    ig_cb = client.get(
        f"/api/social/instagram/callback?code=c1&state={ig_conn.json()['state']}"
    )
    assert ig_cb.status_code == 200
    assert "</script><script>" not in ig_cb.text
    assert "\\u003c/script\\u003e" in ig_cb.text
    assert ", '*'" not in ig_cb.text and ",'*'" not in ig_cb.text
    assert "http://127.0.0.1:8000" in ig_cb.text
    assert "ig-secret" not in ig_cb.text

    pub_res = client.post(
        "/api/projects/proj-disc/clips/clip-1/publish",
        json={
            "platforms": ["youtube", "facebook"],
            "title": "Highlight",
            "description": "",
            "privacy": "PRIVATE",
        },
    )
    assert pub_res.status_code == 202
    job = client.get(f"/api/jobs/{pub_res.json()['jobId']}").json()
    assert job["status"] == "COMPLETED"
    assert job["result"]["platforms"]["youtube"]["status"] == "SUCCEEDED"
    assert job["result"]["platforms"]["facebook"]["status"] == "FAILED"
    assert "not connected" in job["result"]["platforms"]["facebook"]["error"].lower()


def test_dpapi_token_encryption_strict_redirect_and_oauth_callback_error_html(
    tmp_path: Path,
) -> None:
    import sys

    store = AppStore(tmp_path / "data")
    settings = _make_settings(tmp_path)
    token_store = SocialTokenStore(settings.secrets_dir)
    token_store.save_tokens(
        "youtube",
        {
            "access_token": "DPAPI_SECRET_ACCESS",
            "refresh_token": "DPAPI_SECRET_REFRESH",
            "account_name": "EncryptedChannel",
        },
    )

    raw_disk = token_store.tokens_path.read_text(encoding="utf-8")
    if sys.platform == "win32":
        assert "DPAPI_SECRET_ACCESS" not in raw_disk
        assert "DPAPI_SECRET_REFRESH" not in raw_disk
        assert '"enc": "dpapi"' in raw_disk
    loaded = token_store.get_tokens("youtube")
    assert loaded is not None
    assert loaded["access_token"] == "DPAPI_SECRET_ACCESS"

    class FailingExchangePub(FakePublisher):
        def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
            raise RuntimeError("No linked <Instagram> Business Account")

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(instagram=FailingExchangePub("instagram")),
    )
    client = TestClient(app)

    bad_port = client.post(
        "/api/social/instagram/connect",
        json={"redirectUri": "http://127.0.0.1:5173/api/social/instagram/callback"},
    )
    assert bad_port.status_code == 400
    assert bad_port.json()["error"]["code"] == "INVALID_REDIRECT_URI"

    bad_path = client.post(
        "/api/social/instagram/connect",
        json={"redirectUri": "http://127.0.0.1:8000/wrong/path"},
    )
    assert bad_path.status_code == 400
    assert bad_path.json()["error"]["code"] == "INVALID_REDIRECT_URI"

    conn = client.post("/api/social/instagram/connect")
    assert conn.status_code == 200
    cb = client.get(
        f"/api/social/instagram/callback?code=c1&state={conn.json()['state']}"
    )
    assert cb.status_code == 400
    assert "text/html" in cb.headers["content-type"]
    assert "No linked &lt;Instagram&gt; Business Account" in cb.text
    assert "clipforge:oauth-error" in cb.text


def test_multi_account_migration_add_delete_and_publish_by_account_ids(
    tmp_path: Path,
) -> None:
    store = AppStore(tmp_path / "data")
    settings = _make_settings(tmp_path)
    settings.ensure_dirs()
    out_name = "proj-multi_clip-1.mp4"
    (settings.outputs_dir / out_name).write_bytes(b"mp4-bytes")
    store.create_project(_make_project("proj-multi", "clip-1", output_filename=out_name))

    # Pre-seed legacy v1 flat social_tokens.json before SocialTokenStore reads it
    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    legacy_path = settings.secrets_dir / "social_tokens.json"
    legacy_path.write_text(
        '{"youtube": {"access_token": "legacy-yt-secret", "refresh_token": "legacy-ref", "account_name": "Main YT"}}',
        encoding="utf-8",
    )

    token_store = SocialTokenStore(settings.secrets_dir)

    class MultiAccountYTPublisher(FakePublisher):
        def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
            return {
                "access_token": f"tok-{code}",
                "refresh_token": f"ref-{code}",
                "account_name": "Second YT Channel",
            }

        def publish(
            self, token_data: dict[str, Any], payload: PublishPayload
        ) -> PublishOutcome:
            if token_data.get("access_token") == "tok-fail_code":
                raise RuntimeError("Quota exceeded on second channel")
            return PublishOutcome(
                status="SUCCEEDED",
                post_id=f"post-{token_data.get('account_name')}",
                post_url="https://youtube.com/shorts/multi1",
            )

    app = create_app(
        store=store,
        settings=settings,
        token_store=token_store,
        publishers=_make_publishers(youtube=MultiAccountYTPublisher("youtube")),
    )
    client = TestClient(app)

    # 1. Soft migration preserves legacy YT account with accountId and omits secrets
    accts1 = client.get("/api/social/accounts").json()["accounts"]
    yt1 = [a for a in accts1 if a["platform"] == "youtube" and a["connected"]]
    assert len(yt1) == 1
    assert yt1[0]["accountId"]
    assert yt1[0]["accountName"] == "Main YT"
    assert "legacy-yt-secret" not in str(accts1)

    # 2. Connect a 2nd YouTube account with optional label without overwriting 1st
    c2 = client.post(
        "/api/social/youtube/connect",
        json={"label": "Shorts Channel"},
    )
    assert c2.status_code == 200
    cb2 = client.get(
        f"/api/social/youtube/callback?code=fail_code&state={c2.json()['state']}"
    )
    assert cb2.status_code == 200
    assert "clipforge:oauth-complete" in cb2.text

    accts2 = client.get("/api/social/accounts").json()["accounts"]
    yt2 = [a for a in accts2 if a["platform"] == "youtube" and a["connected"]]
    assert len(yt2) == 2
    ids = {a["accountId"]: a for a in yt2}
    assert len(ids) == 2
    second_acct = next(a for a in yt2 if a["label"] == "Shorts Channel")
    first_acct = next(a for a in yt2 if a["accountId"] != second_acct["accountId"])

    # 3. Publish targeting both accountIds isolates failure on second_acct
    pub_res = client.post(
        "/api/projects/proj-multi/clips/clip-1/publish",
        json={
            "accountIds": [first_acct["accountId"], second_acct["accountId"]],
            "title": "Dual Channel Drop",
            "description": "",
            "privacy": "PRIVATE",
        },
    )
    assert pub_res.status_code == 202
    job = client.get(f"/api/jobs/{pub_res.json()['jobId']}").json()
    assert job["status"] == "COMPLETED"
    assert job["result"]["accounts"][first_acct["accountId"]]["status"] == "SUCCEEDED"
    assert job["result"]["accounts"][second_acct["accountId"]]["status"] == "FAILED"
    assert "Quota exceeded" in job["result"]["accounts"][second_acct["accountId"]]["error"]

    # 4. Delete only 1st account by accountId; 2nd account stays connected
    del_res = client.delete(f"/api/social/accounts/{first_acct['accountId']}")
    assert del_res.status_code == 204
    accts3 = client.get("/api/social/accounts").json()["accounts"]
    yt3 = [a for a in accts3 if a["platform"] == "youtube" and a["connected"]]
    assert [a["accountId"] for a in yt3] == [second_acct["accountId"]]

