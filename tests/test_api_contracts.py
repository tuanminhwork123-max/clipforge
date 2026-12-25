from pathlib import Path

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config import Settings
from app.main import create_app
from app.schemas import (
    AppError,
    Clip,
    CreateClipRequest,
    HeatmapPoint,
    Project,
    SubtitleCue,
    WordTiming,
)
from app.store import AppStore


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        outputs_dir=tmp_path / "outputs",
        ffmpeg_path=None,
        ffprobe_path=None,
        gemini_api_key="",
        whisper_model="medium",
        port=8000,
    )


def test_health_and_404_error_envelope(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert {
        "status",
        "ffmpegReady",
        "nvencAvailable",
        "cudaAvailable",
        "geminiConfigured",
    }.issubset(body.keys())

    missing = client.get("/api/projects/nonexistent-id")
    assert missing.status_code == 404
    err = missing.json()
    assert err["error"]["code"] == "NOT_FOUND"
    assert isinstance(err["error"]["message"], str)
    assert "details" in err["error"]


def test_unified_error_handlers_for_validation_http_and_unhandled(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))

    class EchoBody(BaseModel):
        count: int

    probe_router = APIRouter()

    @probe_router.post("/api/_test/validate")
    def _validate(payload: EchoBody) -> dict[str, int]:
        return {"count": payload.count}

    @probe_router.get("/api/_test/crash")
    def _crash() -> None:
        raise RuntimeError("secret-internal-trace-marker")

    app.include_router(probe_router)
    client = TestClient(app, raise_server_exceptions=False)

    val_res = client.post("/api/_test/validate", json={"count": "not-an-int"})
    assert val_res.status_code == 422
    val_err = val_res.json()
    assert val_err["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(val_err["error"]["details"], list)

    not_found_res = client.get("/api/does-not-exist-anywhere")
    assert not_found_res.status_code == 404
    assert not_found_res.json()["error"]["code"] == "NOT_FOUND"

    crash_res = client.get("/api/_test/crash")
    assert crash_res.status_code == 500
    crash_err = crash_res.json()
    assert crash_err["error"]["code"] == "INTERNAL_ERROR"
    assert "secret-internal-trace-marker" not in crash_err["error"]["message"]


def test_model_validator_value_error_serializes_cleanly(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))

    probe_router = APIRouter()

    @probe_router.post("/api/_test/clip")
    def _clip(payload: CreateClipRequest) -> dict[str, float]:
        return {"startSec": payload.start_sec, "endSec": payload.end_sec}

    app.include_router(probe_router)
    client = TestClient(app)

    res = client.post("/api/_test/clip", json={"startSec": 40.0, "endSec": 10.0})
    assert res.status_code == 422
    body = res.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)
    assert "endSec must be greater than startSec" in str(body["error"]["details"])


@pytest.mark.parametrize("bad_id", ["", ".", "..", "a/b", "a\\b", "foo:bar", "proj.json"])
def test_store_rejects_invalid_project_ids(tmp_path: Path, bad_id: str) -> None:
    store = AppStore(tmp_path / "data")
    with pytest.raises(AppError) as exc_info:
        store.get_project(bad_id)
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "INVALID_ID"


def test_app_store_idempotency_lifecycle(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")

    assert store.claim_idempotency("key-1", "hash-a") is None

    with pytest.raises(AppError) as in_flight:
        store.claim_idempotency("key-1", "hash-a")
    assert in_flight.value.status_code == 409
    assert in_flight.value.code == "IDEMPOTENCY_IN_PROGRESS"

    with pytest.raises(AppError) as mismatch:
        store.claim_idempotency("key-1", "hash-b")
    assert mismatch.value.status_code == 422
    assert mismatch.value.code == "IDEMPOTENCY_KEY_REUSED"

    store.complete_idempotency("key-1", "job-123")
    replay = store.claim_idempotency("key-1", "hash-a")
    assert replay is not None
    assert replay["jobId"] == "job-123"

    with pytest.raises(AppError) as completed_mismatch:
        store.claim_idempotency("key-1", "hash-b")
    assert completed_mismatch.value.status_code == 422
    assert completed_mismatch.value.code == "IDEMPOTENCY_KEY_REUSED"

    assert store.claim_idempotency("key-2", "hash-x") is None
    store.fail_idempotency("key-2")
    assert store.claim_idempotency("key-2", "hash-x") is None


def test_store_project_and_job_isolation(tmp_path: Path) -> None:
    repo_data = Path(__file__).resolve().parents[1] / "data"
    existed_before = repo_data.exists()

    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    project = Project(
        id="proj-1",
        youtube_url="https://youtu.be/dQw4w9WgXcQ",
        video_id="dQw4w9WgXcQ",
        title="Stream Highlights",
        duration_sec=120.0,
        heatmap=[HeatmapPoint(start_sec=10.0, end_sec=20.0, value=0.9)],
        clips=[
            Clip(
                id="clip-1",
                title="Clutch play",
                start_sec=10.0,
                end_sec=70.0,
                viral_score=91,
                reason="Chat exploded",
                hook_options=["Wait for it", "Insane clutch"],
                hook_text="Wait for it",
                subtitles=[
                    SubtitleCue(
                        id="cue-1",
                        start_sec=0.0,
                        end_sec=1.5,
                        text="No way",
                        words=[WordTiming(word="No", start_sec=0.0, end_sec=0.5)],
                    )
                ],
            )
        ],
        created_at="2026-12-25T00:00:00+00:00",
        updated_at="2026-12-25T00:00:00+00:00",
    )
    store.create_project(project)

    fetched = client.get("/api/projects/proj-1")
    assert fetched.status_code == 200
    payload = fetched.json()
    assert payload["youtubeUrl"] == "https://youtu.be/dQw4w9WgXcQ"
    assert payload["clips"][0]["hookText"] == "Wait for it"
    assert payload["clips"][0]["subtitles"][0]["startSec"] == 0.0

    listed, total = store.list_projects(page=1, page_size=10)
    assert total == 1
    assert listed[0].clip_count == 1

    job = store.create_job("transcribe")
    assert job.status == "IN_PROGRESS"
    updated = store.update_job(job.id, status="COMPLETED", progress=100, result={"ok": True})
    assert updated.status == "COMPLETED"
    assert store.get_job(job.id).result == {"ok": True}

    assert (tmp_path / "data" / "projects" / "proj-1.json").exists()
    if not existed_before:
        assert not repo_data.exists()


def test_resolve_binary_prefers_local_bin_and_camel_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import resolve_binary
    from app.schemas import AnalyzeProjectRequest, CreateClipRequest

    monkeypatch.setattr("app.config.shutil.which", lambda name: f"C:/system/{name}.exe")
    assert resolve_binary("ffmpeg", tmp_path) == "C:/system/ffmpeg.exe"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    local_ffmpeg = bin_dir / "ffmpeg.exe"
    local_ffmpeg.write_bytes(b"")
    assert resolve_binary("ffmpeg", tmp_path) == str(local_ffmpeg)

    req = AnalyzeProjectRequest.model_validate({"youtubeUrl": "https://youtu.be/abc", "maxClips": 5})
    assert req.youtube_url == "https://youtu.be/abc"
    assert req.max_clips == 5

    with pytest.raises(ValueError):
        CreateClipRequest(start_sec=30.0, end_sec=10.0)


def test_root_serves_studio_html(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "ClipForge" in res.text
    for marker in (
        'id="analyzeForm"',
        'id="shortsPreview"',
        'id="embedFallbackBanner"',
        'id="subtitleTableBody"',
        'rel="icon"',
        'name="description"',
        'id="heatmapStrip" class="heatmap-strip" role="img"',
        "/static/css/tokens.css",
    ):
        assert marker in res.text


def test_static_assets_and_design_system_compliance(tmp_path: Path) -> None:
    import re

    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    assets = [
        "/static/css/tokens.css",
        "/static/css/app.css",
        "/static/js/api.js",
        "/static/js/player.js",
        "/static/js/editor.js",
        "/static/js/social.js",
        "/static/js/app.js",
    ]
    for asset_path in assets:
        res = client.get(asset_path)
        assert res.status_code == 200, f"Missing static asset: {asset_path}"

    repo_root = Path(__file__).resolve().parents[1]
    assert (repo_root / "web" / "js" / "social.js").is_file()
    master_tokens = (repo_root / "design-system" / "clipforge" / "tokens.css").read_text(encoding="utf-8")
    web_tokens = (repo_root / "web" / "css" / "tokens.css").read_text(encoding="utf-8")
    assert web_tokens == master_tokens

    app_css = (repo_root / "web" / "css" / "app.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in app_css
    assert "cursor: pointer" in app_css
    assert "--color-ring" in app_css

    player_js = (repo_root / "web" / "js" / "player.js").read_text(encoding="utf-8")
    assert "101" in player_js
    assert "150" in player_js

    emoji_pattern = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    for ui_file in [repo_root / "web" / "index.html", *(repo_root / "web" / "js").glob("*.js")]:
        content = ui_file.read_text(encoding="utf-8")
        assert not emoji_pattern.search(content), f"Emoji detected in {ui_file.name}"


def test_studio_html_includes_social_connect_and_publish_ui(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    res = client.get("/")
    assert res.status_code == 200
    for marker in (
        'id="socialAccountsBtn"',
        'id="socialAccountsPanel"',
        'id="socialAccountsList"',
        'id="publishClipBtn"',
        'id="publishModal"',
        'id="publishResultsList"',
        'role="dialog"',
        'aria-modal="true"',
        'id="publishPlatformsLabel"',
        'role="group"',
        'aria-labelledby="publishPlatformsLabel"',
    ):
        assert marker in res.text

    repo_root = Path(__file__).resolve().parents[1]
    app_css = (repo_root / "web" / "css" / "app.css").read_text(encoding="utf-8")
    assert ".project-picker {\n  display: flex;\n  flex-wrap: wrap;" in app_css
    assert ".publish-platform-option.is-disabled input" in app_css

    social_js = (repo_root / "web" / "js" / "social.js").read_text(encoding="utf-8")
    assert "document.activeElement" in social_js
    assert 'e.key === "Tab"' in social_js
    assert "event.source" in social_js
    assert "if (!state.oauthPopup || event.source !== state.oauthPopup)" in social_js

    player_js = (repo_root / "web" / "js" / "player.js").read_text(encoding="utf-8")
    assert "this.currentStartSec" in player_js
    assert "tag.onerror" in player_js

    app_js = (repo_root / "web" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'querySelector("span")' in app_js
    assert "if (!saved) return;" in app_js
    assert "targetProjectId" in app_js


def test_host_and_cross_origin_mutation_guards(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    bad_host = client.get("/api/health", headers={"Host": "rebind.evil.com:8000"})
    assert bad_host.status_code == 403
    assert bad_host.json()["error"]["code"] == "FORBIDDEN_HOST"

    bad_origin = client.post(
        "/api/social/youtube/connect",
        headers={"Host": "127.0.0.1:8000", "Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "FORBIDDEN_ORIGIN"

    cross_site = client.delete(
        "/api/social/youtube/disconnect",
        headers={"Host": "127.0.0.1:8000", "Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403
    assert cross_site.json()["error"]["code"] == "FORBIDDEN_ORIGIN"

    ok_local = client.delete(
        "/api/social/youtube/disconnect",
        headers={
            "Host": "127.0.0.1:8000",
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert ok_local.status_code == 204



