from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import Settings
from app.schemas import AppError, PublishOutcome
from app.services.publishers import get_publishers
from app.services.publishers.base import PublishPayload, SocialPublisher
from app.services.publishers.tiktok import TikTokPublisher
from app.services.publishers.youtube import YouTubePublisher


def _make_video_file(tmp_path: Path, data: bytes = b"mp4-binary-payload") -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(data)
    return path


def test_youtube_build_auth_url_and_missing_credentials() -> None:
    unconfigured = YouTubePublisher(client_id="", client_secret="")
    with pytest.raises(AppError) as exc_info:
        unconfigured.build_auth_url("state-1", "http://127.0.0.1:8000/callback")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "PLATFORM_NOT_CONFIGURED"

    with pytest.raises(AppError) as exc_info2:
        unconfigured.exchange_code("code-1", "http://127.0.0.1:8000/callback")
    assert exc_info2.value.status_code == 503
    assert exc_info2.value.code == "PLATFORM_NOT_CONFIGURED"

    pub = YouTubePublisher(client_id="yt-client-id", client_secret="yt-secret")
    assert isinstance(pub, SocialPublisher)
    caps = pub.capabilities()
    assert caps.supports_direct_public is True
    assert caps.supports_draft is True

    auth_url = pub.build_auth_url("csrf-xyz", "http://127.0.0.1:8000/api/social/youtube/callback")
    parsed = urlparse(auth_url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["yt-client-id"]
    assert qs["state"] == ["csrf-xyz"]
    assert qs["redirect_uri"] == ["http://127.0.0.1:8000/api/social/youtube/callback"]
    assert qs["response_type"] == ["code"]
    assert qs["access_type"] == ["offline"]
    assert qs["prompt"] == ["consent"]
    scopes = qs["scope"][0].split()
    assert "https://www.googleapis.com/auth/youtube.upload" in scopes
    assert "https://www.googleapis.com/auth/youtube.readonly" in scopes


def test_youtube_exchange_code_fetches_tokens_and_channel_title() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        calls.append((method, url, kwargs))
        if url == "https://oauth2.googleapis.com/token":
            return {
                "access_token": "yt-access-123",
                "refresh_token": "yt-refresh-456",
                "expires_in": 3600,
                "token_type": "Bearer",
            }
        if url == "https://www.googleapis.com/youtube/v3/channels":
            return {"items": [{"snippet": {"title": "ClipForge Channel"}}]}
        raise AssertionError(f"Unexpected URL: {url}")

    pub = YouTubePublisher(
        client_id="yt-id",
        client_secret="yt-secret-val",
        request_fn=fake_request,
    )
    tokens = pub.exchange_code("auth-code-9", "http://127.0.0.1:8000/cb")

    assert tokens["access_token"] == "yt-access-123"
    assert tokens["refresh_token"] == "yt-refresh-456"
    assert tokens["account_name"] == "ClipForge Channel"
    assert tokens["expires_at"] is not None

    assert calls[0][0] == "POST"
    assert calls[0][1] == "https://oauth2.googleapis.com/token"
    assert calls[0][2]["data"]["code"] == "auth-code-9"
    assert calls[0][2]["data"]["grant_type"] == "authorization_code"
    assert calls[1][0] == "GET"
    assert calls[1][2]["headers"]["Authorization"] == "Bearer yt-access-123"


def test_youtube_exchange_code_error_does_not_leak_secret() -> None:
    def failing_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        return {"error": "invalid_grant", "error_description": "Code expired"}

    pub = YouTubePublisher(
        client_id="yt-id",
        client_secret="SUPER_SECRET_VALUE",
        request_fn=failing_request,
    )
    with pytest.raises(RuntimeError) as exc_info:
        pub.exchange_code("bad-code", "http://127.0.0.1:8000/cb")
    assert "SUPER_SECRET_VALUE" not in str(exc_info.value)


def test_youtube_publish_shorts_tag_privacy_mapping_and_resumable_chunks(
    tmp_path: Path,
) -> None:
    video_path = _make_video_file(tmp_path)
    recorded_inserts: list[dict[str, Any]] = []

    class FakeInsertRequest:
        def __init__(self, video_id: str) -> None:
            self._calls = 0
            self._video_id = video_id

        def next_chunk(self) -> tuple[Any, dict[str, Any] | None]:
            self._calls += 1
            if self._calls < 2:
                return (object(), None)
            return (object(), {"id": self._video_id})

    class FakeVideosResource:
        def insert(self, **kwargs: Any) -> FakeInsertRequest:
            recorded_inserts.append(kwargs)
            return FakeInsertRequest(f"yt-vid-{len(recorded_inserts)}")

    class FakeYouTubeService:
        def videos(self) -> FakeVideosResource:
            return FakeVideosResource()

    pub = YouTubePublisher(
        client_id="yt-id",
        client_secret="yt-secret",
        service_factory=lambda _token_data: FakeYouTubeService(),
    )

    # 1. Appends #Shorts when absent; DRAFT -> private
    out1 = pub.publish(
        {"access_token": "tok-1"},
        PublishPayload(
            video_path=video_path,
            title="Insane Clutch",
            description="Ranked highlight",
            privacy="DRAFT",
        ),
    )
    assert out1 == PublishOutcome(
        status="SUCCEEDED",
        post_id="yt-vid-1",
        post_url="https://youtube.com/shorts/yt-vid-1",
    )
    assert recorded_inserts[0]["part"] == "snippet,status"
    assert recorded_inserts[0]["body"]["snippet"]["title"] == "Insane Clutch #Shorts"
    assert recorded_inserts[0]["body"]["status"]["privacyStatus"] == "private"
    assert recorded_inserts[0]["media_body"].resumable() is True
    assert recorded_inserts[0]["media_body"].chunksize() == 8 * 1024 * 1024
    assert recorded_inserts[0]["media_body"].mimetype() == "video/mp4"

    # 2. Does not duplicate #Shorts if already in title (case-insensitive)
    pub.publish(
        {"access_token": "tok-1"},
        PublishPayload(
            video_path=video_path,
            title="Ace Play #shorts",
            description="No dup",
            privacy="PUBLIC",
        ),
    )
    assert recorded_inserts[1]["body"]["snippet"]["title"] == "Ace Play #shorts"
    assert recorded_inserts[1]["body"]["status"]["privacyStatus"] == "public"

    # 3. Does not duplicate #Shorts if already in description; PRIVATE -> private
    pub.publish(
        {"access_token": "tok-1"},
        PublishPayload(
            video_path=video_path,
            title="Clean Flick",
            description="Watch till end #Shorts",
            privacy="PRIVATE",
        ),
    )
    assert recorded_inserts[2]["body"]["snippet"]["title"] == "Clean Flick"
    assert recorded_inserts[2]["body"]["status"]["privacyStatus"] == "private"


def test_youtube_publish_validates_token_and_video_path(tmp_path: Path) -> None:
    video_path = _make_video_file(tmp_path)
    pub = YouTubePublisher(client_id="yt-id", client_secret="yt-secret")

    with pytest.raises(RuntimeError, match="access_token"):
        pub.publish(
            {},
            PublishPayload(
                video_path=video_path,
                title="Test",
                description="",
                privacy="PRIVATE",
            ),
        )

    with pytest.raises(RuntimeError, match="not found|missing"):
        pub.publish(
            {"access_token": "tok-1"},
            PublishPayload(
                video_path=tmp_path / "does_not_exist.mp4",
                title="Test",
                description="",
                privacy="PRIVATE",
            ),
        )


def test_tiktok_build_auth_url_and_missing_credentials() -> None:
    unconfigured = TikTokPublisher(client_key="", client_secret="")
    with pytest.raises(AppError) as exc_info:
        unconfigured.build_auth_url("st-1", "http://127.0.0.1:8000/cb")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "PLATFORM_NOT_CONFIGURED"

    with pytest.raises(AppError) as exc_info2:
        unconfigured.exchange_code("cd-1", "http://127.0.0.1:8000/cb")
    assert exc_info2.value.status_code == 503
    assert exc_info2.value.code == "PLATFORM_NOT_CONFIGURED"

    pub = TikTokPublisher(client_key="tt-key", client_secret="tt-secret")
    assert isinstance(pub, SocialPublisher)

    auth_url = pub.build_auth_url("csrf-tt", "http://127.0.0.1:8000/api/social/tiktok/callback")
    parsed = urlparse(auth_url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://www.tiktok.com/v2/auth/authorize/"
    qs = parse_qs(parsed.query)
    assert qs["client_key"] == ["tt-key"]
    assert qs["state"] == ["csrf-tt"]
    assert qs["redirect_uri"] == ["http://127.0.0.1:8000/api/social/tiktok/callback"]
    assert qs["response_type"] == ["code"]
    scopes = qs["scope"][0].split(",")
    assert "video.publish" in scopes
    assert "video.upload" in scopes
    assert "user.info.basic" in scopes


def test_tiktok_exchange_code_and_error_handling() -> None:
    def ok_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        assert method == "POST"
        assert url == "https://open.tiktokapis.com/v2/oauth/token/"
        assert kwargs["data"]["client_key"] == "tt-key"
        assert kwargs["data"]["grant_type"] == "authorization_code"
        return {
            "access_token": "tt-access-1",
            "refresh_token": "tt-refresh-1",
            "expires_in": 86400,
            "open_id": "open-user-42",
        }

    pub = TikTokPublisher(
        client_key="tt-key",
        client_secret="tt-secret-val",
        request_fn=ok_request,
    )
    tokens = pub.exchange_code("tt-code-1", "http://127.0.0.1:8000/cb")
    assert tokens["access_token"] == "tt-access-1"
    assert tokens["refresh_token"] == "tt-refresh-1"
    assert tokens["expires_at"] is not None

    def err_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "error": "invalid_request",
            "error_description": "Authorization code expired",
        }

    pub_err = TikTokPublisher(
        client_key="tt-key",
        client_secret="TOP_SECRET_TT",
        request_fn=err_request,
    )
    with pytest.raises(RuntimeError, match="Authorization code expired") as exc_info:
        pub_err.exchange_code("bad", "http://127.0.0.1:8000/cb")
    assert "TOP_SECRET_TT" not in str(exc_info.value)


def test_tiktok_publish_draft_inbox_flow(tmp_path: Path) -> None:
    raw_bytes = b"0123456789abcdef"
    video_path = _make_video_file(tmp_path, raw_bytes)
    calls: list[tuple[str, str, dict[str, Any]]] = []
    poll_count = 0

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal poll_count
        calls.append((method, url, kwargs))
        if url == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/":
            return {
                "data": {
                    "publish_id": "pub-inbox-1",
                    "upload_url": "https://upload.tiktokapis.example/part1",
                },
                "error": {"code": "ok", "message": ""},
            }
        if url == "https://upload.tiktokapis.example/part1":
            return {}
        if url == "https://open.tiktokapis.com/v2/post/publish/status/fetch/":
            poll_count += 1
            if poll_count == 1:
                return {
                    "data": {"status": "PROCESSING_UPLOAD"},
                    "error": {"code": "ok", "message": ""},
                }
            return {
                "data": {"status": "SEND_TO_USER_INBOX"},
                "error": {"code": "ok", "message": ""},
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = TikTokPublisher(
        client_key="tt-key",
        client_secret="tt-secret",
        request_fn=fake_request,
        sleep_fn=lambda _sec: None,
    )
    outcome = pub.publish(
        {"access_token": "tt-tok"},
        PublishPayload(
            video_path=video_path,
            title="Draft Short",
            description="Test desc",
            privacy="DRAFT",
        ),
    )

    assert outcome.status == "SUCCEEDED"
    assert outcome.post_id == "pub-inbox-1"

    assert calls[0][1] == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
    assert calls[0][2]["json"]["source_info"] == {
        "source": "FILE_UPLOAD",
        "video_size": len(raw_bytes),
        "chunk_size": len(raw_bytes),
        "total_chunk_count": 1,
    }
    assert calls[1][0] == "PUT"
    assert calls[1][1] == "https://upload.tiktokapis.example/part1"
    assert calls[1][2]["headers"]["Content-Type"] == "video/mp4"
    assert calls[1][2]["headers"]["Content-Length"] == str(len(raw_bytes))
    assert calls[1][2]["headers"]["Content-Range"] == f"bytes 0-{len(raw_bytes) - 1}/{len(raw_bytes)}"
    assert calls[1][2]["content"] == raw_bytes


@pytest.mark.parametrize(
    ("privacy_options", "requested_privacy", "expected_privacy_level"),
    [
        (["SELF_ONLY"], "PUBLIC", "SELF_ONLY"),
        (None, "PUBLIC", "SELF_ONLY"),
        (["PUBLIC_TO_EVERYONE", "SELF_ONLY"], "PUBLIC", "PUBLIC_TO_EVERYONE"),
        (["PUBLIC_TO_EVERYONE", "SELF_ONLY"], "PRIVATE", "SELF_ONLY"),
    ],
)
def test_tiktok_publish_direct_privacy_fallback(
    tmp_path: Path,
    privacy_options: list[str] | None,
    requested_privacy: str,
    expected_privacy_level: str,
) -> None:
    video_path = _make_video_file(tmp_path, b"video-data")
    captured_init: dict[str, Any] = {}

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://open.tiktokapis.com/v2/post/publish/creator_info/query/":
            data = {"privacy_level_options": privacy_options} if privacy_options is not None else {}
            return {
                "data": data,
                "error": {"code": "ok", "message": ""},
            }
        if url == "https://open.tiktokapis.com/v2/post/publish/video/init/":
            captured_init.update(kwargs["json"])
            return {
                "data": {
                    "publish_id": "pub-direct-1",
                    "upload_url": "https://upload.tiktokapis.example/direct",
                },
                "error": {"code": "ok", "message": ""},
            }
        if url == "https://upload.tiktokapis.example/direct":
            return {}
        if url == "https://open.tiktokapis.com/v2/post/publish/status/fetch/":
            return {
                "data": {
                    "status": "PUBLISH_COMPLETE",
                    "publicaly_available_post_id": [778899],
                },
                "error": {"code": "ok", "message": ""},
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = TikTokPublisher(
        client_key="tt-key",
        client_secret="tt-secret",
        request_fn=fake_request,
        sleep_fn=lambda _sec: None,
    )
    outcome = pub.publish(
        {"access_token": "tt-tok"},
        PublishPayload(
            video_path=video_path,
            title="Direct Short",
            description="Desc",
            privacy=requested_privacy,  # type: ignore[arg-type]
        ),
    )

    assert outcome.status == "SUCCEEDED"
    assert outcome.post_id == "778899"
    assert captured_init["post_info"]["privacy_level"] == expected_privacy_level


def test_tiktok_publish_raises_clear_error_on_failed_status(tmp_path: Path) -> None:
    video_path = _make_video_file(tmp_path, b"video-data")

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/":
            return {
                "data": {
                    "publish_id": "pub-fail-1",
                    "upload_url": "https://upload.tiktokapis.example/fail",
                },
                "error": {"code": "ok", "message": ""},
            }
        if url == "https://upload.tiktokapis.example/fail":
            return {}
        if url == "https://open.tiktokapis.com/v2/post/publish/status/fetch/":
            return {
                "data": {"status": "FAILED", "fail_reason": "file_format_check_failed"},
                "error": {"code": "ok", "message": ""},
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = TikTokPublisher(
        client_key="tt-key",
        client_secret="tt-secret",
        request_fn=fake_request,
        sleep_fn=lambda _sec: None,
    )
    with pytest.raises(RuntimeError, match="file_format_check_failed"):
        pub.publish(
            {"access_token": "tt-tok"},
            PublishPayload(
                video_path=video_path,
                title="Fail Short",
                description="",
                privacy="DRAFT",
            ),
        )


def test_youtube_default_credentials_and_channel_lookup_resilience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_path = _make_video_file(tmp_path)
    built_creds: list[Any] = []

    class FakeInsert:
        def next_chunk(self) -> tuple[Any, dict[str, Any]]:
            return (None, {"id": "yt-default-1"})

    class FakeVideos:
        def insert(self, **_kwargs: Any) -> FakeInsert:
            return FakeInsert()

    class FakeService:
        def videos(self) -> FakeVideos:
            return FakeVideos()

    def fake_build(service_name: str, version: str, *, credentials: Any, cache_discovery: bool) -> FakeService:
        assert service_name == "youtube"
        assert version == "v3"
        assert cache_discovery is False
        built_creds.append(credentials)
        return FakeService()

    monkeypatch.setattr("app.services.publishers.youtube.build", fake_build)

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://oauth2.googleapis.com/token":
            return {"access_token": "tok-a", "refresh_token": "ref-b", "expires_in": 3600}
        raise RuntimeError("channels endpoint unavailable")

    pub = YouTubePublisher(
        client_id="cid",
        client_secret="csec",
        request_fn=fake_request,
    )
    tokens = pub.exchange_code("code-1", "http://127.0.0.1:8000/cb")
    assert tokens["account_name"] is None
    assert tokens["access_token"] == "tok-a"

    out = pub.publish(
        tokens,
        PublishPayload(video_path=video_path, title="Short #Shorts", description="", privacy="PUBLIC"),
    )
    assert out.status == "SUCCEEDED"
    assert out.post_id == "yt-default-1"
    assert built_creds[0].token == "tok-a"
    assert built_creds[0].refresh_token == "ref-b"
    assert built_creds[0].token_uri == "https://oauth2.googleapis.com/token"
    assert built_creds[0].client_id == "cid"
    assert built_creds[0].client_secret == "csec"


def test_tiktok_publish_timeout_raises_runtime_error(tmp_path: Path) -> None:
    video_path = _make_video_file(tmp_path, b"video-data")

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/":
            return {
                "data": {"publish_id": "pub-slow", "upload_url": "https://upload.tiktokapis.example/slow"},
                "error": {"code": "ok", "message": ""},
            }
        if url == "https://upload.tiktokapis.example/slow":
            return {}
        if url == "https://open.tiktokapis.com/v2/post/publish/status/fetch/":
            return {"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok", "message": ""}}
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = TikTokPublisher(
        client_key="tt-key",
        client_secret="tt-secret",
        request_fn=fake_request,
        sleep_fn=lambda _sec: None,
        max_polls=2,
    )
    with pytest.raises(RuntimeError, match="timed out"):
        pub.publish(
            {"access_token": "tt-tok"},
            PublishPayload(video_path=video_path, title="Slow", description="", privacy="DRAFT"),
        )


def test_get_publishers_wires_youtube_and_tiktok(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        outputs_dir=tmp_path / "outputs",
        youtube_client_id="yt-cfg-id",
        youtube_client_secret="yt-cfg-sec",
        tiktok_client_key="tt-cfg-key",
        tiktok_client_secret="tt-cfg-sec",
    )
    publishers = get_publishers(settings)

    assert isinstance(publishers["youtube"], YouTubePublisher)
    assert isinstance(publishers["tiktok"], TikTokPublisher)
    assert publishers["youtube"].client_id == "yt-cfg-id"
    assert publishers["tiktok"].client_key == "tt-cfg-key"

    with pytest.raises(AppError) as fb_err:
        publishers["facebook"].build_auth_url("s", "http://127.0.0.1:8000/cb")
    assert fb_err.value.status_code == 503
    assert fb_err.value.code == "PLATFORM_NOT_CONFIGURED"

    with pytest.raises(AppError) as ig_err:
        publishers["instagram"].build_auth_url("s", "http://127.0.0.1:8000/cb")
    assert ig_err.value.status_code == 503
    assert ig_err.value.code == "PLATFORM_NOT_CONFIGURED"
