from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import Settings
from app.schemas import AppError, PublishOutcome
from app.services.publishers import get_publishers
from app.services.publishers.base import PublishPayload, SocialPublisher
from app.services.publishers.facebook import FacebookReelsPublisher
from app.services.publishers.instagram import InstagramReelsPublisher
from app.services.publishers.tiktok import TikTokPublisher
from app.services.publishers.youtube import YouTubePublisher


def _make_video_file(tmp_path: Path, data: bytes = b"mp4-meta-payload") -> Path:
    path = tmp_path / "reel.mp4"
    path.write_bytes(data)
    return path


def test_facebook_build_auth_url_and_missing_credentials() -> None:
    unconfigured = FacebookReelsPublisher(app_id="", app_secret="")
    with pytest.raises(AppError) as exc_info:
        unconfigured.build_auth_url("state-fb", "http://127.0.0.1:8000/cb")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "PLATFORM_NOT_CONFIGURED"

    with pytest.raises(AppError) as exc_info2:
        unconfigured.exchange_code("code-fb", "http://127.0.0.1:8000/cb")
    assert exc_info2.value.status_code == 503
    assert exc_info2.value.code == "PLATFORM_NOT_CONFIGURED"

    pub = FacebookReelsPublisher(app_id="meta-app-1", app_secret="meta-secret-1")
    assert isinstance(pub, SocialPublisher)
    caps = pub.capabilities()
    assert caps.supports_direct_public is True
    assert caps.supports_draft is True

    auth_url = pub.build_auth_url(
        "csrf-fb", "http://127.0.0.1:8000/api/social/facebook/callback"
    )
    parsed = urlparse(auth_url)
    assert (
        f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        == "https://www.facebook.com/v21.0/dialog/oauth"
    )
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["meta-app-1"]
    assert qs["redirect_uri"] == ["http://127.0.0.1:8000/api/social/facebook/callback"]
    assert qs["state"] == ["csrf-fb"]
    assert qs["response_type"] == ["code"]
    scopes = qs["scope"][0].split(",")
    assert "pages_show_list" in scopes
    assert "pages_read_engagement" in scopes
    assert "pages_manage_posts" in scopes


def test_facebook_exchange_code_discovers_page_and_redacts_secrets() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        calls.append((method, url, kwargs))
        if url == "https://graph.facebook.com/v21.0/oauth/access_token":
            return {"access_token": "USER_TOKEN_SECRET", "expires_in": 5184000}
        if url == "https://graph.facebook.com/v21.0/me/accounts":
            return {
                "data": [
                    {
                        "id": "page_101",
                        "name": "ClipForge Gaming Page",
                        "access_token": "PAGE_TOKEN_SECRET",
                    },
                    {
                        "id": "page_202",
                        "name": "Second Page",
                        "access_token": "PAGE_2_TOKEN",
                    },
                ]
            }
        raise AssertionError(f"Unexpected URL: {method} {url}")

    pub = FacebookReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_APP_SECRET_VAL",
        request_fn=fake_request,
    )
    tokens = pub.exchange_code("fb-code-1", "http://127.0.0.1:8000/cb")

    assert tokens["page_id"] == "page_101"
    assert tokens["page_access_token"] == "PAGE_TOKEN_SECRET"
    assert tokens["access_token"] == "PAGE_TOKEN_SECRET"
    assert tokens["account_name"] == "ClipForge Gaming Page"
    assert tokens["expires_at"] is not None

    assert calls[0][0] == "GET"
    assert calls[0][2]["params"]["client_id"] == "meta-app-1"
    assert calls[0][2]["params"]["client_secret"] == "META_APP_SECRET_VAL"
    assert calls[0][2]["params"]["code"] == "fb-code-1"
    assert calls[1][0] == "GET"
    assert calls[1][2]["params"]["access_token"] == "USER_TOKEN_SECRET"
    assert "instagram_business_account{id,username}" in calls[1][2]["params"]["fields"]

    # No managed Pages -> clear error
    def no_pages_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://graph.facebook.com/v21.0/oauth/access_token":
            return {"access_token": "USER_TOKEN_SECRET"}
        return {"data": []}

    pub_no_pages = FacebookReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_APP_SECRET_VAL",
        request_fn=no_pages_request,
    )
    with pytest.raises(RuntimeError, match="Facebook Page") as no_page_exc:
        pub_no_pages.exchange_code("fb-code-1", "http://127.0.0.1:8000/cb")
    assert "USER_TOKEN_SECRET" not in str(no_page_exc.value)
    assert "META_APP_SECRET_VAL" not in str(no_page_exc.value)

    # Error on token exchange must never leak app_secret
    def leaky_token_error(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "error": {
                "message": "Invalid app secret META_APP_SECRET_VAL",
                "code": 1,
            }
        }

    pub_err = FacebookReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_APP_SECRET_VAL",
        request_fn=leaky_token_error,
    )
    with pytest.raises(RuntimeError) as err_exc:
        pub_err.exchange_code("bad", "http://127.0.0.1:8000/cb")
    assert "META_APP_SECRET_VAL" not in str(err_exc.value)

    # Error on me/accounts must never leak user access_token or app_secret
    def leaky_accounts_error(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://graph.facebook.com/v21.0/oauth/access_token":
            return {"access_token": "USER_TOKEN_SECRET"}
        return {
            "error": {
                "message": "Invalid OAuth token USER_TOKEN_SECRET for META_APP_SECRET_VAL",
                "code": 190,
            }
        }

    pub_acct_err = FacebookReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_APP_SECRET_VAL",
        request_fn=leaky_accounts_error,
    )
    with pytest.raises(RuntimeError) as acct_exc:
        pub_acct_err.exchange_code("good-code", "http://127.0.0.1:8000/cb")
    assert "META_APP_SECRET_VAL" not in str(acct_exc.value)
    assert "USER_TOKEN_SECRET" not in str(acct_exc.value)


@pytest.mark.parametrize(
    ("privacy", "expected_video_state", "omit_upload_url"),
    [
        ("PUBLIC", "PUBLISHED", False),
        ("PRIVATE", "PUBLISHED", True),
        ("DRAFT", "DRAFT", False),
    ],
)
def test_facebook_publish_3step_resumable_upload(
    tmp_path: Path,
    privacy: str,
    expected_video_state: str,
    omit_upload_url: bool,
) -> None:
    raw_bytes = b"0123456789abcdef" * 4
    video_path = _make_video_file(tmp_path, raw_bytes)
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        calls.append((method, url, kwargs))
        if url == "https://graph.facebook.com/v21.0/page_101/video_reels":
            phase = kwargs["data"]["upload_phase"]
            if phase == "start":
                if omit_upload_url:
                    return {"video_id": "fb_vid_77"}
                return {
                    "video_id": "fb_vid_77",
                    "upload_url": "https://rupload.facebook.com/video-upload/v21.0/fb_vid_77",
                }
            if phase == "finish":
                return {"success": True, "post_id": "page_101_post_99"}
        if url == "https://rupload.facebook.com/video-upload/v21.0/fb_vid_77":
            return {"success": True}
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = FacebookReelsPublisher(
        app_id="meta-app-1", app_secret="meta-secret-1", request_fn=fake_request
    )
    outcome = pub.publish(
        {"page_id": "page_101", "page_access_token": "FB_PAGE_TOK"},
        PublishPayload(
            video_path=video_path,
            title="Insane Clutch",
            description="Ranked highlight",
            privacy=privacy,  # type: ignore[arg-type]
        ),
    )

    assert outcome == PublishOutcome(
        status="SUCCEEDED",
        post_id="page_101_post_99",
        post_url="https://www.facebook.com/reel/fb_vid_77",
    )

    assert len(calls) == 3
    # Step 1: start
    assert calls[0][0] == "POST"
    assert calls[0][1] == "https://graph.facebook.com/v21.0/page_101/video_reels"
    assert calls[0][2]["data"]["upload_phase"] == "start"
    assert calls[0][2]["data"]["access_token"] == "FB_PAGE_TOK"
    # Step 2: binary upload
    assert calls[1][0] == "POST"
    assert calls[1][1] == "https://rupload.facebook.com/video-upload/v21.0/fb_vid_77"
    assert calls[1][2]["headers"]["Authorization"] == "OAuth FB_PAGE_TOK"
    assert calls[1][2]["headers"]["offset"] == "0"
    assert calls[1][2]["headers"]["file_size"] == str(len(raw_bytes))
    assert calls[1][2]["headers"]["Content-Type"] == "application/octet-stream"
    assert calls[1][2]["content"] == raw_bytes
    # Step 3: finish
    assert calls[2][0] == "POST"
    assert calls[2][1] == "https://graph.facebook.com/v21.0/page_101/video_reels"
    assert calls[2][2]["data"]["upload_phase"] == "finish"
    assert calls[2][2]["data"]["video_id"] == "fb_vid_77"
    assert calls[2][2]["data"]["video_state"] == expected_video_state
    assert "Insane Clutch" in calls[2][2]["data"]["description"]
    assert "Ranked highlight" in calls[2][2]["data"]["description"]


def test_facebook_publish_validates_inputs_and_redacts_tokens(tmp_path: Path) -> None:
    video_path = _make_video_file(tmp_path)
    empty_path = tmp_path / "empty.mp4"
    empty_path.write_bytes(b"")

    pub = FacebookReelsPublisher(app_id="aid", app_secret="sec")

    with pytest.raises(RuntimeError, match="page_id|access_token"):
        pub.publish(
            {"access_token": "tok"},
            PublishPayload(video_path=video_path, title="T", description="", privacy="PUBLIC"),
        )
    with pytest.raises(RuntimeError, match="page_id|access_token"):
        pub.publish(
            {"page_id": "p1"},
            PublishPayload(video_path=video_path, title="T", description="", privacy="PUBLIC"),
        )
    with pytest.raises(RuntimeError, match="not found"):
        pub.publish(
            {"page_id": "p1", "access_token": "tok"},
            PublishPayload(
                video_path=tmp_path / "missing.mp4",
                title="T",
                description="",
                privacy="PUBLIC",
            ),
        )
    with pytest.raises(RuntimeError, match="empty"):
        pub.publish(
            {"page_id": "p1", "access_token": "tok"},
            PublishPayload(video_path=empty_path, title="T", description="", privacy="PUBLIC"),
        )

    def failing_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        return {"error": {"message": "Bad token SUPER_PAGE_TOKEN"}}

    pub_fail = FacebookReelsPublisher(app_id="aid", app_secret="sec", request_fn=failing_request)
    with pytest.raises(RuntimeError) as exc_info:
        pub_fail.publish(
            {"page_id": "p1", "page_access_token": "SUPER_PAGE_TOKEN"},
            PublishPayload(video_path=video_path, title="T", description="", privacy="PUBLIC"),
        )
    assert "SUPER_PAGE_TOKEN" not in str(exc_info.value)


def test_instagram_build_auth_url_and_missing_credentials() -> None:
    unconfigured = InstagramReelsPublisher(app_id="", app_secret="")
    with pytest.raises(AppError) as exc_info:
        unconfigured.build_auth_url("state-ig", "http://127.0.0.1:8000/cb")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "PLATFORM_NOT_CONFIGURED"

    with pytest.raises(AppError) as exc_info2:
        unconfigured.exchange_code("code-ig", "http://127.0.0.1:8000/cb")
    assert exc_info2.value.status_code == 503
    assert exc_info2.value.code == "PLATFORM_NOT_CONFIGURED"

    pub = InstagramReelsPublisher(app_id="meta-app-1", app_secret="meta-secret-1")
    assert isinstance(pub, SocialPublisher)
    caps = pub.capabilities()
    assert caps.supports_direct_public is True
    assert caps.supports_draft is False

    auth_url = pub.build_auth_url(
        "csrf-ig", "http://127.0.0.1:8000/api/social/instagram/callback"
    )
    parsed = urlparse(auth_url)
    assert (
        f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        == "https://www.facebook.com/v21.0/dialog/oauth"
    )
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["meta-app-1"]
    assert qs["redirect_uri"] == ["http://127.0.0.1:8000/api/social/instagram/callback"]
    assert qs["state"] == ["csrf-ig"]
    assert qs["response_type"] == ["code"]
    scopes = qs["scope"][0].split(",")
    assert "instagram_basic" in scopes
    assert "instagram_content_publish" in scopes
    assert "pages_show_list" in scopes


def test_instagram_exchange_code_discovers_linked_account_and_errors() -> None:
    def multi_page_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://graph.facebook.com/v21.0/oauth/access_token":
            return {"access_token": "IG_USER_TOK", "expires_in": 3600}
        if url == "https://graph.facebook.com/v21.0/me/accounts":
            return {
                "data": [
                    {"id": "page_no_ig", "name": "Unlinked Page", "access_token": "p_tok_1"},
                    {
                        "id": "page_with_ig",
                        "name": "Creator Page",
                        "access_token": "p_tok_2",
                        "instagram_business_account": {
                            "id": "17841400999",
                            "username": "clipforge_creator",
                        },
                    },
                ]
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = InstagramReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_SECRET_IG",
        request_fn=multi_page_request,
    )
    tokens = pub.exchange_code("ig-code-1", "http://127.0.0.1:8000/cb")
    assert tokens["ig_user_id"] == "17841400999"
    assert tokens["account_name"] == "clipforge_creator"
    assert tokens["access_token"] == "IG_USER_TOK"
    assert tokens["expires_at"] is not None

    # No Instagram Business Account linked to any Page -> clear error
    def no_ig_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url == "https://graph.facebook.com/v21.0/oauth/access_token":
            return {"access_token": "IG_USER_TOK"}
        return {
            "data": [
                {"id": "page_no_ig", "name": "Unlinked Page", "access_token": "p_tok_1"}
            ]
        }

    pub_no_ig = InstagramReelsPublisher(
        app_id="meta-app-1",
        app_secret="META_SECRET_IG",
        request_fn=no_ig_request,
    )
    with pytest.raises(RuntimeError, match="Instagram Business Account") as exc_info:
        pub_no_ig.exchange_code("ig-code-1", "http://127.0.0.1:8000/cb")
    assert "META_SECRET_IG" not in str(exc_info.value)
    assert "IG_USER_TOK" not in str(exc_info.value)


def test_instagram_publish_4step_resumable_upload_and_poll(tmp_path: Path) -> None:
    raw_bytes = b"1" * 2048
    video_path = _make_video_file(tmp_path, raw_bytes)
    calls: list[tuple[str, str, dict[str, Any]]] = []
    sleeps: list[float] = []
    poll_count = 0

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        nonlocal poll_count
        calls.append((method, url, kwargs))
        if url == "https://graph.facebook.com/v21.0/17841400/media":
            return {
                "id": "cont_1",
                "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/cont_1",
            }
        if url == "https://rupload.facebook.com/ig-api-upload/v21.0/cont_1":
            return {"success": True}
        if url == "https://graph.facebook.com/v21.0/cont_1":
            poll_count += 1
            if poll_count == 1:
                return {"status_code": "IN_PROGRESS"}
            return {"status_code": "FINISHED"}
        if url == "https://graph.facebook.com/v21.0/17841400/media_publish":
            return {"id": "ig_media_99"}
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = InstagramReelsPublisher(
        app_id="aid",
        app_secret="sec",
        request_fn=fake_request,
        sleep_fn=sleeps.append,
        max_polls=5,
        poll_interval_sec=1.5,
    )
    outcome = pub.publish(
        token_data={"access_token": "IG_TOK", "ig_user_id": "17841400"},
        payload=PublishPayload(
            video_path=video_path,
            title="Insane Clip",
            description="#gaming #shorts",
            privacy="PUBLIC",
        ),
    )

    assert outcome == PublishOutcome(status="SUCCEEDED", post_id="ig_media_99")
    assert sleeps == [1.5]
    assert calls[0][0] == "POST"
    assert calls[0][2]["data"]["media_type"] == "REELS"
    assert calls[0][2]["data"]["upload_type"] == "resumable"
    assert "Insane Clip" in calls[0][2]["data"]["caption"]
    assert "#gaming #shorts" in calls[0][2]["data"]["caption"]
    assert calls[1][0] == "POST"
    assert calls[1][1] == "https://rupload.facebook.com/ig-api-upload/v21.0/cont_1"
    assert calls[1][2]["headers"]["Authorization"] == "OAuth IG_TOK"
    assert calls[1][2]["headers"]["offset"] == "0"
    assert calls[1][2]["headers"]["file_size"] == str(len(raw_bytes))
    assert calls[1][2]["headers"]["Content-Type"] == "application/octet-stream"
    assert calls[1][2]["content"] == raw_bytes
    assert calls[2][0] == "GET"
    assert calls[2][2]["params"]["fields"] == "status_code,status"
    assert calls[4][0] == "POST"
    assert calls[4][2]["data"]["creation_id"] == "cont_1"


@pytest.mark.parametrize("bad_status", ["ERROR", "EXPIRED"])
def test_instagram_publish_fails_on_container_error_and_redacts_token(
    tmp_path: Path, bad_status: str
) -> None:
    video_path = _make_video_file(tmp_path)

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url.endswith("/media"):
            return {"id": "cont_err"}
        if url == "https://rupload.facebook.com/ig-api-upload/v21.0/cont_err":
            return {"success": True}
        if url == "https://graph.facebook.com/v21.0/cont_err":
            return {
                "status_code": bad_status,
                "status": f"Codec rejected for token IG_SECRET_TOK ({bad_status})",
            }
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = InstagramReelsPublisher(
        app_id="aid",
        app_secret="sec",
        request_fn=fake_request,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(RuntimeError, match=bad_status) as exc_info:
        pub.publish(
            {"access_token": "IG_SECRET_TOK", "ig_user_id": "17841400"},
            PublishPayload(video_path=video_path, title="Bad", description="", privacy="PUBLIC"),
        )
    assert "IG_SECRET_TOK" not in str(exc_info.value)


def test_instagram_publish_timeout_skips_trailing_sleep(tmp_path: Path) -> None:
    video_path = _make_video_file(tmp_path)
    sleeps: list[float] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if url.endswith("/media"):
            return {"id": "cont_slow", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/cont_slow"}
        if "rupload.facebook.com" in url:
            return {"success": True}
        if url == "https://graph.facebook.com/v21.0/cont_slow":
            return {"status_code": "IN_PROGRESS"}
        raise AssertionError(f"Unexpected call: {method} {url}")

    pub = InstagramReelsPublisher(
        app_id="aid",
        app_secret="sec",
        request_fn=fake_request,
        sleep_fn=sleeps.append,
        max_polls=3,
        poll_interval_sec=0.5,
    )
    with pytest.raises(RuntimeError, match="timed out"):
        pub.publish(
            {"access_token": "IG_TOK", "ig_user_id": "17841400"},
            PublishPayload(video_path=video_path, title="Slow", description="", privacy="PUBLIC"),
        )
    assert sleeps == [0.5, 0.5]


def test_get_publishers_wires_all_four_platforms(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        outputs_dir=tmp_path / "outputs",
        youtube_client_id="yt-id",
        youtube_client_secret="yt-sec",
        tiktok_client_key="tt-key",
        tiktok_client_secret="tt-sec",
        meta_app_id="meta-id",
        meta_app_secret="meta-sec",
    )
    publishers = get_publishers(settings)

    assert set(publishers.keys()) == {"youtube", "tiktok", "facebook", "instagram"}
    assert isinstance(publishers["youtube"], YouTubePublisher)
    assert isinstance(publishers["tiktok"], TikTokPublisher)
    assert isinstance(publishers["facebook"], FacebookReelsPublisher)
    assert isinstance(publishers["instagram"], InstagramReelsPublisher)
    assert publishers["facebook"].app_id == "meta-id"
    assert publishers["instagram"].app_id == "meta-id"
