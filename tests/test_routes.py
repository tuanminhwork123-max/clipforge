from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
from typing import Any

from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.schemas import AppError, Clip, HeatmapPoint, Project, SubtitleCue, WordTiming
from app.services.highlights import ClipSuggestion
from app.services.youtube import VideoMetadata
from app.store import AppStore


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "project_root": tmp_path,
        "data_dir": tmp_path / "data",
        "outputs_dir": tmp_path / "outputs",
        "ffmpeg_path": "C:/ffmpeg/ffmpeg.exe",
        "ffprobe_path": "C:/ffmpeg/ffprobe.exe",
        "gemini_api_key": "test-gemini-key",
        "whisper_model": "medium",
        "port": 8000,
    }
    defaults.update(overrides)
    settings = Settings(**defaults)
    settings.ensure_dirs()
    return settings


def _make_project(project_id: str = "proj-1", clip_id: str = "clip-1") -> Project:
    return Project(
        id=project_id,
        youtube_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        video_id="dQw4w9WgXcQ",
        title="Insane Ranked Stream",
        duration_sec=600.0,
        heatmap=[HeatmapPoint(start_sec=10.0, end_sec=20.0, value=0.95)],
        clips=[
            Clip(
                id=clip_id,
                title="Ace Clutch",
                start_sec=10.0,
                end_sec=75.0,
                viral_score=92,
                reason="Chat went wild",
                hook_options=["WAIT FOR THE LAST SHOT", "He actually hit that"],
                hook_text="WAIT FOR THE LAST SHOT",
                subtitles=[],
            )
        ],
        created_at="2026-12-25T10:00:00+00:00",
        updated_at="2026-12-25T10:00:00+00:00",
    )


def test_analyze_project_persists_and_returns_camel_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    meta = VideoMetadata(
        video_id="dQw4w9WgXcQ",
        title="Epic 1v5 Stream",
        duration_sec=900.0,
        heatmap=[HeatmapPoint(start_sec=120.0, end_sec=130.0, value=0.99)],
        transcript_segments=[{"startSec": 120.0, "endSec": 124.0, "text": "No way!"}],
    )
    suggestions = [
        ClipSuggestion(
            title="Impossible 1v5",
            start_sec=110.0,
            end_sec=180.0,
            viral_score=95,
            reason="Heatmap spike + screaming reaction",
            hook_options=["WATCH HIS CROSSHAIR", "Unbelievable clutch"],
        ),
        ClipSuggestion(
            title="Funny Fail",
            start_sec=300.0,
            end_sec=365.0,
            viral_score=78,
            reason="Instant karma",
            hook_options=[],
        ),
    ]

    monkeypatch.setattr("app.routes.projects.fetch_video_context", lambda url: meta)
    monkeypatch.setattr(
        "app.routes.projects.find_streamer_highlights",
        lambda m, api_key, max_clips=8: suggestions,
    )

    res = client.post(
        "/api/projects/analyze",
        json={"youtubeUrl": "https://youtu.be/dQw4w9WgXcQ", "maxClips": 5},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["youtubeUrl"] == "https://youtu.be/dQw4w9WgXcQ"
    assert body["videoId"] == "dQw4w9WgXcQ"
    assert body["title"] == "Epic 1v5 Stream"
    assert body["durationSec"] == 900.0
    assert len(body["clips"]) == 2
    assert body["clips"][0]["hookText"] == "WATCH HIS CROSSHAIR"
    assert body["clips"][1]["hookText"] == ""

    persisted = store.get_project(body["id"])
    assert persisted is not None
    assert len(persisted.clips) == 2

    fetched = client.get(f"/api/projects/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


def test_list_projects_pagination_and_validation(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    for idx in range(3):
        proj = _make_project(project_id=f"proj-{idx}", clip_id=f"clip-{idx}").model_copy(
            update={
                "created_at": f"2026-12-25T10:0{idx}:00+00:00",
                "updated_at": f"2026-12-25T10:0{idx}:00+00:00",
            }
        )
        store.create_project(proj)

    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    res = client.get("/api/projects?page=1&pageSize=2")
    assert res.status_code == 200
    body = res.json()
    assert len(body["data"]) == 2
    assert body["data"][0]["id"] == "proj-2"
    assert body["pagination"] == {
        "page": 1,
        "pageSize": 2,
        "totalItems": 3,
        "totalPages": 2,
    }

    bad = client.get("/api/projects?page=0&pageSize=10")
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "VALIDATION_ERROR"


def test_clip_crud_and_idempotent_delete(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    store.create_project(_make_project())
    app = create_app(store=store, settings=_make_settings(tmp_path))
    client = TestClient(app)

    created = client.post(
        "/api/projects/proj-1/clips",
        json={"title": "Manual Highlight", "startSec": 120.0, "endSec": 195.0, "hookText": "Wait for it"},
    )
    assert created.status_code == 201
    clip_data = created.json()
    clip_id = clip_data["id"]
    assert clip_data["title"] == "Manual Highlight"
    assert clip_data["hookText"] == "Wait for it"

    patched = client.patch(
        f"/api/projects/proj-1/clips/{clip_id}",
        json={
            "hookText": "Updated Hook",
            "subtitles": [
                {
                    "id": "cue-1",
                    "startSec": 0.0,
                    "endSec": 1.2,
                    "text": "Insane play",
                    "words": [{"word": "Insane", "startSec": 0.0, "endSec": 0.6}],
                }
            ],
        },
    )
    assert patched.status_code == 200
    patched_body = patched.json()
    assert patched_body["hookText"] == "Updated Hook"
    assert len(patched_body["subtitles"]) == 1
    assert patched_body["subtitles"][0]["text"] == "Insane play"

    # Reject patching only endSec <= existing.startSec (120.0) or startSec >= existing.endSec (195.0)
    bad_patch = client.patch(
        f"/api/projects/proj-1/clips/{clip_id}",
        json={"endSec": 100.0},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_patch_start = client.patch(
        f"/api/projects/proj-1/clips/{clip_id}",
        json={"startSec": 195.0},
    )
    assert bad_patch_start.status_code == 422
    assert bad_patch_start.json()["error"]["code"] == "VALIDATION_ERROR"

    # Idempotent DELETE returns 204 twice when project exists
    del_1 = client.delete(f"/api/projects/proj-1/clips/{clip_id}")
    assert del_1.status_code == 204
    del_2 = client.delete(f"/api/projects/proj-1/clips/{clip_id}")
    assert del_2.status_code == 204

    # DELETE on missing project returns 404
    del_missing = client.delete("/api/projects/missing-proj/clips/clip-1")
    assert del_missing.status_code == 404


def test_transcribe_and_export_jobs_success_and_segment_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    store.create_project(_make_project())
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    download_calls: list[Path] = []

    def fake_download(url: str, start: float, end: float, out_path: Path, ffmpeg_path: str | None) -> Path:
        download_calls.append(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake-segment-mp4")
        return out_path

    def fake_transcribe(
        media_path: Path, model_name: str = "medium", ffmpeg_path: str | None = None
    ) -> list[SubtitleCue]:
        assert media_path.is_file()
        return [
            SubtitleCue(
                id="cue-1",
                start_sec=0.0,
                end_sec=1.5,
                text="Boom!",
                words=[WordTiming(word="Boom!", start_sec=0.0, end_sec=1.5, probability=0.98)],
            )
        ]

    def fake_render(
        input_path: Path,
        output_path: Path,
        hook_text: str,
        cues: list[SubtitleCue],
        ffmpeg_path: str | None,
        prefer_nvenc: bool = True,
    ) -> Path:
        assert input_path.is_file()
        assert hook_text == "WAIT FOR THE LAST SHOT"
        assert len(cues) == 1
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"rendered-mp4")
        return output_path

    monkeypatch.setattr("app.routes.clips.download_clip_segment", fake_download)
    monkeypatch.setattr("app.routes.clips.transcribe_segment", fake_transcribe)
    monkeypatch.setattr("app.routes.clips.render_streamer_short", fake_render)

    t_res = client.post("/api/projects/proj-1/clips/clip-1/transcribe")
    assert t_res.status_code == 202
    t_body = t_res.json()
    assert t_body["status"] == "IN_PROGRESS"

    t_job = client.get(f"/api/jobs/{t_body['jobId']}")
    assert t_job.status_code == 200
    assert t_job.json()["status"] == "COMPLETED"
    assert t_job.json()["progress"] == 100
    assert t_job.json()["result"]["subtitleCount"] == 1

    # Export reuses the already downloaded segment in cache_dir
    e_res = client.post("/api/projects/proj-1/clips/clip-1/export")
    assert e_res.status_code == 202
    e_body = e_res.json()

    e_job = client.get(f"/api/jobs/{e_body['jobId']}")
    assert e_job.status_code == 200
    assert e_job.json()["status"] == "COMPLETED"
    assert e_job.json()["progress"] == 100
    output_filename = e_job.json()["result"]["outputFilename"]
    assert output_filename == "proj-1_clip-1.mp4"
    assert len(download_calls) == 1

    updated_proj = store.get_project("proj-1")
    assert updated_proj is not None
    assert len(updated_proj.clips[0].subtitles) == 1
    assert updated_proj.clips[0].output_filename == output_filename


def test_batch_export_and_job_failure_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    proj.clips.append(
        Clip(
            id="clip-2",
            title="Second Clip",
            start_sec=100.0,
            end_sec=160.0,
            hook_text="Clip 2 Hook",
        )
    )
    store.create_project(proj)
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    def fake_download(url: str, start: float, end: float, out_path: Path, ffmpeg_path: str | None) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"seg")
        return out_path

    def fake_render(
        input_path: Path,
        output_path: Path,
        hook_text: str,
        cues: list[SubtitleCue],
        ffmpeg_path: str | None,
        prefer_nvenc: bool = True,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"mp4")
        return output_path

    monkeypatch.setattr("app.routes.clips.download_clip_segment", fake_download)
    monkeypatch.setattr("app.routes.clips.render_streamer_short", fake_render)

    batch_res = client.post(
        "/api/projects/proj-1/export-batch",
        json={"clipIds": ["clip-1", "clip-2"]},
    )
    assert batch_res.status_code == 202
    batch_job = client.get(f"/api/jobs/{batch_res.json()['jobId']}")
    assert batch_job.status_code == 200
    assert batch_job.json()["status"] == "COMPLETED"
    assert batch_job.json()["progress"] == 100
    assert len(batch_job.json()["result"]["outputs"]) == 2

    # Service AppError failure sets JobState to FAILED without crashing
    def failing_transcribe(*args: Any, **kwargs: Any) -> list[SubtitleCue]:
        raise AppError(500, "TRANSCRIPTION_ERROR", "Model crashed")

    monkeypatch.setattr("app.routes.clips.transcribe_segment", failing_transcribe)
    fail_res = client.post("/api/projects/proj-1/clips/clip-1/transcribe")
    assert fail_res.status_code == 202
    fail_job = client.get(f"/api/jobs/{fail_res.json()['jobId']}").json()
    assert fail_job["status"] == "FAILED"
    assert fail_job["error"] == {"code": "TRANSCRIPTION_ERROR", "message": "Model crashed"}

    # Unexpected RuntimeError failure also sets JobState to FAILED without crashing
    def crashing_render(*args: Any, **kwargs: Any) -> Path:
        raise RuntimeError("boom")

    monkeypatch.setattr("app.routes.clips.render_streamer_short", crashing_render)
    crash_res = client.post("/api/projects/proj-1/clips/clip-1/export")
    assert crash_res.status_code == 202
    crash_job = client.get(f"/api/jobs/{crash_res.json()['jobId']}").json()
    assert crash_job["status"] == "FAILED"
    assert crash_job["error"]["message"] == "boom"

    missing_job = client.get("/api/jobs/does-not-exist")
    assert missing_job.status_code == 404


def test_idempotency_key_in_progress_reused_and_completed_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    proj.clips.append(
        Clip(id="clip-2", title="Clip 2", start_sec=90.0, end_sec=150.0)
    )
    store.create_project(proj)
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    # Defer background task execution so we can observe IN_PROGRESS 409 state
    deferred_tasks: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []

    def capture_add_task(self: BackgroundTasks, func: Any, *args: Any, **kwargs: Any) -> None:
        deferred_tasks.append((func, args, kwargs))

    monkeypatch.setattr(BackgroundTasks, "add_task", capture_add_task)
    monkeypatch.setattr(
        "app.routes.clips.download_clip_segment",
        lambda url, start, end, out_path, ffmpeg_path: out_path.write_bytes(b"seg") or out_path,
    )
    monkeypatch.setattr(
        "app.routes.clips.render_streamer_short",
        lambda **kwargs: kwargs["output_path"].write_bytes(b"mp4") or kwargs["output_path"],
    )

    first = client.post(
        "/api/projects/proj-1/export-batch",
        headers={"Idempotency-Key": "idem-batch-1"},
        json={"clipIds": ["clip-1"]},
    )
    assert first.status_code == 202
    first_job_id = first.json()["jobId"]

    # Same key + same payload while IN_PROGRESS -> 409
    in_flight = client.post(
        "/api/projects/proj-1/export-batch",
        headers={"Idempotency-Key": "idem-batch-1"},
        json={"clipIds": ["clip-1"]},
    )
    assert in_flight.status_code == 409
    assert in_flight.json()["error"]["code"] == "IDEMPOTENCY_IN_PROGRESS"

    # Same key + DIFFERENT payload -> 422
    reused = client.post(
        "/api/projects/proj-1/export-batch",
        headers={"Idempotency-Key": "idem-batch-1"},
        json={"clipIds": ["clip-1", "clip-2"]},
    )
    assert reused.status_code == 422
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    # Run the deferred background worker to completion
    assert len(deferred_tasks) == 1
    func, args, kwargs = deferred_tasks[0]
    func(*args, **kwargs)

    # Same key + same payload after completion -> 202 cached replay, no new job
    replay = client.post(
        "/api/projects/proj-1/export-batch",
        headers={"Idempotency-Key": "idem-batch-1"},
        json={"clipIds": ["clip-1"]},
    )
    assert replay.status_code == 202
    assert replay.json() == {"jobId": first_job_id, "status": "IN_PROGRESS"}
    assert len(deferred_tasks) == 1


def test_outputs_endpoint_streams_mp4_and_blocks_traversal(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    settings = _make_settings(tmp_path)
    (tmp_path / "secret.txt").write_text("top-secret", encoding="utf-8")
    mp4_file = settings.outputs_dir / "proj-1_clip-1.mp4"
    mp4_file.write_bytes(b"fake-mp4-stream")

    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    ok = client.get("/api/outputs/proj-1_clip-1.mp4")
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "video/mp4"
    assert ok.content == b"fake-mp4-stream"

    missing = client.get("/api/outputs/missing.mp4")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    encoded_traversal = client.get("/api/outputs/..%2F..%2Fsecret.txt")
    assert encoded_traversal.status_code in {400, 404}
    assert encoded_traversal.json()["error"]["code"] in {"INVALID_FILENAME", "NOT_FOUND"}

    dot_traversal = client.get("/api/outputs/../secret.txt")
    assert dot_traversal.status_code in {400, 404}
    assert dot_traversal.json()["error"]["code"] in {"INVALID_FILENAME", "NOT_FOUND"}

    for bad_name in ("C:secret.mp4", "bad%00name.mp4"):
        bad_res = client.get(f"/api/outputs/{bad_name}")
        assert bad_res.status_code == 400
        assert bad_res.json()["error"]["code"] == "INVALID_FILENAME"


def test_concurrent_update_project_and_worker_mutations_preserve_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    proj.clips.append(
        Clip(
            id="clip-2",
            title="Second Clip",
            start_sec=100.0,
            end_sec=160.0,
            hook_text="Clip 2 Hook",
        )
    )
    store.create_project(proj)
    settings = _make_settings(tmp_path)

    # 1. Direct AppStore.update_project concurrency test
    import time

    barrier = threading.Barrier(2)

    def mutate_clip_title(cid: str, new_title: str) -> None:
        barrier.wait(timeout=2)

        def mutator(p: Project) -> None:
            time.sleep(0.05)
            for idx, c in enumerate(p.clips):
                if c.id == cid:
                    p.clips[idx] = c.model_copy(update={"title": new_title})

        store.update_project("proj-1", mutator)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(mutate_clip_title, "clip-1", "Updated One")
        f2 = pool.submit(mutate_clip_title, "clip-2", "Updated Two")
        f1.result()
        f2.result()

    after_store = store.get_project("proj-1")
    assert after_store is not None
    assert [c.title for c in after_store.clips] == ["Updated One", "Updated Two"]

    # 2. Concurrent transcribe (clip-1) + export (clip-2) workers preserve both updates
    from fastapi import BackgroundTasks

    (settings.cache_dir / "proj-1_clip-1.mp4").write_bytes(b"seg1")
    (settings.cache_dir / "proj-1_clip-2.mp4").write_bytes(b"seg2")

    work_barrier = threading.Barrier(2)

    def slow_transcribe(
        media_path: Path, model_name: str = "medium", ffmpeg_path: str | None = None
    ) -> list[SubtitleCue]:
        work_barrier.wait(timeout=2)
        return [SubtitleCue(id="cue-1", start_sec=0.0, end_sec=1.0, text="Hi")]

    def slow_render(
        input_path: Path,
        output_path: Path,
        hook_text: str,
        cues: list[SubtitleCue],
        ffmpeg_path: str | None,
        prefer_nvenc: bool = True,
    ) -> Path:
        work_barrier.wait(timeout=2)
        output_path.write_bytes(b"mp4")
        return output_path

    monkeypatch.setattr("app.routes.clips.transcribe_segment", slow_transcribe)
    monkeypatch.setattr("app.routes.clips.render_streamer_short", slow_render)

    queued: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(
        BackgroundTasks,
        "add_task",
        lambda self, fn, *a, **kw: queued.append((fn, a, kw)),
    )

    app = create_app(store=store, settings=settings)
    client = TestClient(app)
    r1 = client.post("/api/projects/proj-1/clips/clip-1/transcribe")
    r2 = client.post("/api/projects/proj-1/clips/clip-2/export")
    assert r1.status_code == 202 and r2.status_code == 202
    assert len(queued) == 2

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(queued[0][0], *queued[0][1], **queued[0][2])
        f2 = pool.submit(queued[1][0], *queued[1][1], **queued[1][2])
        f1.result()
        f2.result()

    final_proj = store.get_project("proj-1")
    assert final_proj is not None
    assert len(final_proj.clips[0].subtitles) == 1
    assert final_proj.clips[1].output_filename == "proj-1_clip-2.mp4"


def test_concurrent_ensure_segment_downloads_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.routes.clips import _ensure_segment

    proj = _make_project()
    clip = proj.clips[0]
    settings = _make_settings(tmp_path)

    download_count = 0
    count_lock = threading.Lock()
    entered = threading.Event()

    def slow_download(
        url: str, start: float, end: float, out_path: Path, ffmpeg_path: str | None
    ) -> Path:
        nonlocal download_count
        entered.set()
        threading.Event().wait(0.1)
        with count_lock:
            download_count += 1
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"atomic-segment")
        return out_path

    monkeypatch.setattr("app.routes.clips.download_clip_segment", slow_download)

    def worker() -> Path:
        return _ensure_segment(proj, clip, settings)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker)
        entered.wait(timeout=2)
        f2 = pool.submit(worker)
        p1 = f1.result()
        p2 = f2.result()

    assert download_count == 1
    assert p1 == p2
    assert p1.read_bytes() == b"atomic-segment"


def test_failed_idempotent_job_releases_key_for_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    store.create_project(_make_project())
    settings = _make_settings(tmp_path)
    (settings.cache_dir / "proj-1_clip-1.mp4").write_bytes(b"seg")
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    should_fail = True

    def flaky_transcribe(
        media_path: Path, model_name: str = "medium", ffmpeg_path: str | None = None
    ) -> list[SubtitleCue]:
        if should_fail:
            raise AppError(500, "TRANSCRIPTION_ERROR", "Temporary failure")
        return [SubtitleCue(id="cue-1", start_sec=0.0, end_sec=1.0, text="Recovered")]

    monkeypatch.setattr("app.routes.clips.transcribe_segment", flaky_transcribe)

    first = client.post(
        "/api/projects/proj-1/clips/clip-1/transcribe",
        headers={"Idempotency-Key": "idem-retry-1"},
    )
    assert first.status_code == 202
    first_job = client.get(f"/api/jobs/{first.json()['jobId']}").json()
    assert first_job["status"] == "FAILED"

    should_fail = False
    retry = client.post(
        "/api/projects/proj-1/clips/clip-1/transcribe",
        headers={"Idempotency-Key": "idem-retry-1"},
    )
    assert retry.status_code == 202
    retry_job = client.get(f"/api/jobs/{retry.json()['jobId']}").json()
    assert retry_job["status"] == "COMPLETED"
    assert retry_job["result"]["subtitleCount"] == 1


def test_patch_clip_clears_stale_output_filename(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    proj.clips[0] = proj.clips[0].model_copy(update={"output_filename": "proj-1_clip-1.mp4"})
    store.create_project(proj)
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    # Title-only edit keeps outputFilename
    title_only = client.patch(
        "/api/projects/proj-1/clips/clip-1",
        json={"title": "Renamed only"},
    )
    assert title_only.status_code == 200
    assert title_only.json()["outputFilename"] == "proj-1_clip-1.mp4"

    # Editing hookText invalidates exported outputFilename
    hook_edit = client.patch(
        "/api/projects/proj-1/clips/clip-1",
        json={"hookText": "Updated hook"},
    )
    assert hook_edit.status_code == 200
    assert hook_edit.json()["outputFilename"] is None


def test_patch_clip_persists_frame_ratio_and_clears_stale_output(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    proj.clips[0] = proj.clips[0].model_copy(update={"output_filename": "proj-1_clip-1.mp4"})
    store.create_project(proj)
    settings = _make_settings(tmp_path)
    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    res = client.patch(
        "/api/projects/proj-1/clips/clip-1",
        json={"frameRatio": "1:1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["frameRatio"] == "1:1"
    assert body["outputFilename"] is None


def test_delete_project_removes_json_cleans_cache_preserves_outputs_and_is_idempotent(
    tmp_path: Path,
) -> None:
    store = AppStore(tmp_path / "data")
    proj = _make_project()
    store.create_project(proj)
    settings = _make_settings(tmp_path)
    settings.ensure_dirs()

    cache_file = settings.cache_dir / "proj-1_clip-1.mp4"
    cache_file.write_bytes(b"cached-segment")
    other_cache = settings.cache_dir / "other_clip-1.mp4"
    other_cache.write_bytes(b"keep-other")
    out_file = settings.outputs_dir / "proj-1_clip-1.mp4"
    out_file.write_bytes(b"rendered-mp4")

    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    res1 = client.delete("/api/projects/proj-1")
    assert res1.status_code == 204
    assert not (store.projects_dir / "proj-1.json").exists()
    assert not cache_file.exists()
    assert other_cache.exists()
    assert out_file.exists()

    get_after = client.get("/api/projects/proj-1")
    assert get_after.status_code == 404

    res2 = client.delete("/api/projects/proj-1")
    assert res2.status_code == 204


def test_multi_video_project_workspace_v1_migration_and_source_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AppStore(tmp_path / "data")
    settings = _make_settings(tmp_path)
    settings.ensure_dirs()

    # 1. Seed a legacy v1 project JSON directly on disk (no "sources" / "name")
    legacy_path = store.projects_dir / "legacy-1.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(
        """{
  "id": "legacy-1",
  "youtubeUrl": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
  "videoId": "dQw4w9WgXcQ",
  "title": "Legacy Stream",
  "durationSec": 120.0,
  "heatmap": [{"startSec": 0.0, "endSec": 10.0, "value": 0.9}],
  "clips": [
    {
      "id": "clip-legacy",
      "title": "Old Clip",
      "startSec": 10.0,
      "endSec": 40.0,
      "viralScore": 90,
      "reason": "Peak",
      "hookOptions": ["Old hook"],
      "hookText": "Old hook",
      "frameRatio": "16:9",
      "subtitles": [],
      "outputFilename": "legacy-1_clip-legacy.mp4"
    }
  ],
  "createdAt": "2026-01-01T00:00:00Z",
  "updatedAt": "2026-01-01T00:00:00Z"
}""",
        encoding="utf-8",
    )

    app = create_app(store=store, settings=settings)
    client = TestClient(app)

    migrated = client.get("/api/projects/legacy-1")
    assert migrated.status_code == 200
    m_body = migrated.json()
    assert m_body["name"] == "Legacy Stream"
    assert len(m_body["sources"]) == 1
    assert m_body["sources"][0]["youtubeUrl"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert m_body["sources"][0]["clips"][0]["outputFilename"] == "legacy-1_clip-legacy.mp4"

    # 2. Create named workspace Project ("KSI")
    created_ws = client.post("/api/projects", json={"name": "KSI"})
    assert created_ws.status_code == 201
    ws = created_ws.json()
    ws_id = ws["id"]
    assert ws["name"] == "KSI"
    assert ws["sources"] == []

    # 3. Add two video links via POST /api/projects/{id}/sources/analyze
    def fake_fetch(url: str, **_kw: Any) -> VideoMetadata:
        if "VID_ONE_1111" in url:
            return VideoMetadata(
                video_id="VID_ONE_1111",
                title="KSI Video One",
                duration_sec=200.0,
                heatmap=[HeatmapPoint(start_sec=0.0, end_sec=10.0, value=0.8)],
                transcript_segments=[],
            )
        return VideoMetadata(
            video_id="VID_TWO_2222",
            title="KSI Video Two",
            duration_sec=300.0,
            heatmap=[HeatmapPoint(start_sec=50.0, end_sec=60.0, value=0.95)],
            transcript_segments=[],
        )

    def fake_highlights(meta: VideoMetadata, api_key: str, max_clips: int = 8) -> list[ClipSuggestion]:
        return [
            ClipSuggestion(
                title=f"Clip for {meta.video_id}",
                start_sec=10.0,
                end_sec=40.0,
                viral_score=88,
                reason="Funny",
                hook_options=[f"Hook {meta.video_id}"],
            )
        ]

    monkeypatch.setattr("app.routes.projects.fetch_video_context", fake_fetch)
    monkeypatch.setattr("app.routes.projects.find_streamer_highlights", fake_highlights)

    s1_res = client.post(
        f"/api/projects/{ws_id}/sources/analyze",
        json={"youtubeUrl": "https://www.youtube.com/watch?v=VID_ONE_1111", "geminiApiKey": "k"},
    )
    assert s1_res.status_code == 201
    s2_res = client.post(
        f"/api/projects/{ws_id}/sources/analyze",
        json={"youtubeUrl": "https://www.youtube.com/watch?v=VID_TWO_2222", "geminiApiKey": "k"},
    )
    assert s2_res.status_code == 201
    ws_after = s2_res.json()
    assert len(ws_after["sources"]) == 2
    source1, source2 = ws_after["sources"][0], ws_after["sources"][1]
    clip2_id = source2["clips"][0]["id"]

    # 4. Export clip from 2nd source uses 2nd source's youtubeUrl
    seen_dl_urls: list[str] = []

    def fake_download(url: str, start_sec: float, end_sec: float, out_path: Path, ffmpeg_path: str | None) -> Path:
        seen_dl_urls.append(url)
        out_path.write_bytes(b"seg")
        return out_path

    def fake_render(input_path: Path, output_path: Path, hook_text: str, cues: Any, ffmpeg_path: str | None, prefer_nvenc: bool = True) -> Path:
        output_path.write_bytes(b"mp4")
        return output_path

    monkeypatch.setattr("app.routes.clips.download_clip_segment", fake_download)
    monkeypatch.setattr("app.routes.clips.render_streamer_short", fake_render)

    exp_res = client.post(f"/api/projects/{ws_id}/clips/{clip2_id}/export")
    assert exp_res.status_code == 202
    assert client.get(f"/api/jobs/{exp_res.json()['jobId']}").json()["status"] == "COMPLETED"
    assert seen_dl_urls == ["https://www.youtube.com/watch?v=VID_TWO_2222"]

    # 5. Delete 2nd source: cleans clip2 cache, preserves clip2 output MP4, keeps source1
    out_file = settings.outputs_dir / f"{ws_id}_{clip2_id}.mp4"
    assert out_file.is_file()
    del_src = client.delete(f"/api/projects/{ws_id}/sources/{source2['id']}")
    assert del_src.status_code == 204
    assert not (settings.cache_dir / f"{ws_id}_{clip2_id}.mp4").exists()
    assert out_file.is_file()
    ws_final = client.get(f"/api/projects/{ws_id}").json()
    assert [s["id"] for s in ws_final["sources"]] == [source1["id"]]


