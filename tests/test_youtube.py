from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.schemas import AppError, HeatmapPoint
from app.services.youtube import (
    VideoMetadata,
    _default_subtitle_fetcher,
    download_clip_segment,
    extract_youtube_id,
    fetch_video_context,
    parse_heatmap_and_transcript,
)


@pytest.mark.parametrize(
    ("url", "expected_id"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch/?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("http://youtube.com/watch?v=dQw4w9WgXcQ&t=42s", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/watch?feature=share&v=abcDEF_1234", "abcDEF_1234"),
        ("https://youtu.be/dQw4w9WgXcQ?t=42", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ/", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ?si=xyz", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_extract_youtube_id_variants(url: str, expected_id: str) -> None:
    assert extract_youtube_id(url) == expected_id


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "not-a-url",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/watch?v=too_short",
        "https://www.youtube.com/channel/UC_x5XG1OV2P6uZZ5FSM9Ttw",
        "https://youtu.be/",
        "ftp://youtu.be/dQw4w9WgXcQ",
    ],
)
def test_extract_youtube_id_invalid_raises_value_error(bad_url: str) -> None:
    with pytest.raises(ValueError):
        extract_youtube_id(bad_url)


def test_parse_heatmap_and_transcript_missing_fields_returns_empty() -> None:
    heatmap, transcript = parse_heatmap_and_transcript(
        {"id": "abc", "title": "VOD", "duration": 600}
    )
    assert heatmap == []
    assert transcript == []


def test_parse_heatmap_and_transcript_with_json3_subtitles() -> None:
    info = {
        "id": "dQw4w9WgXcQ",
        "title": "Stream Highlights",
        "duration": 600,
        "heatmap": [
            {"start_time": 0.0, "end_time": 10.0, "value": 0.25},
            {"start_time": 10.0, "end_time": 20.0, "value": 1.4},
            {"start_time": 20.0, "end_time": 30.0, "value": -0.2},
        ],
        "subtitles": {
            "en": [
                {"ext": "vtt", "url": "https://subs.test/en.vtt"},
                {"ext": "json3", "url": "https://subs.test/en.json3"},
            ]
        },
        "automatic_captions": {
            "en": [{"ext": "json3", "url": "https://subs.test/auto.json3"}]
        },
    }
    json3_payload = json.dumps(
        {
            "events": [
                {"tStartMs": 1500, "dDurationMs": 2200, "segs": [{"utf8": "Hello "}, {"utf8": "chat!"}]},
                {"tStartMs": 4000, "dDurationMs": 500, "segs": [{"utf8": "\n"}]},
                {"tStartMs": 5000, "dDurationMs": 1800, "segs": [{"utf8": "Huge   play"}]},
            ]
        }
    )
    fetched_urls: list[str] = []

    def fake_fetcher(url: str) -> str:
        fetched_urls.append(url)
        return json3_payload

    heatmap, transcript = parse_heatmap_and_transcript(info, subtitle_fetcher=fake_fetcher)

    assert fetched_urls == ["https://subs.test/en.json3"]
    assert heatmap == [
        HeatmapPoint(start_sec=0.0, end_sec=10.0, value=0.25),
        HeatmapPoint(start_sec=10.0, end_sec=20.0, value=1.0),
        HeatmapPoint(start_sec=20.0, end_sec=30.0, value=0.0),
    ]
    assert transcript == [
        {"startSec": 1.5, "endSec": 3.7, "text": "Hello chat!"},
        {"startSec": 5.0, "endSec": 6.8, "text": "Huge play"},
    ]


def test_parse_heatmap_and_transcript_with_vtt_and_fallback_resilience() -> None:
    info = {
        "id": "dQw4w9WgXcQ",
        "automatic_captions": {
            "en-US": [{"ext": "vtt", "url": "https://subs.test/auto.vtt"}],
        },
    }
    vtt_payload = (
        "WEBVTT\n\n"
        "00:01.200 --> 00:03.500\n"
        "<c>First</c> line &amp; more\n\n"
        "00:01:02.000 --> 00:01:04.250\n"
        "Second cue\n"
    )

    heatmap, transcript = parse_heatmap_and_transcript(
        info, subtitle_fetcher=lambda _url: vtt_payload
    )
    assert heatmap == []
    assert transcript == [
        {"startSec": 1.2, "endSec": 3.5, "text": "First line & more"},
        {"startSec": 62.0, "endSec": 64.25, "text": "Second cue"},
    ]

    # Broken subtitle fetcher or malformed payload must never raise
    _, broken_transcript = parse_heatmap_and_transcript(
        info,
        subtitle_fetcher=lambda _url: (_ for _ in ()).throw(RuntimeError("network down")),
    )
    assert broken_transcript == []


def test_parse_heatmap_and_transcript_locks_english_and_skips_arabic() -> None:
    ar_sub = {
        "id": "vid1",
        "subtitles": {"ar": [{"ext": "json3", "url": "https://subs.test/ar.json3"}]},
        "automatic_captions": {
            "ar": [{"ext": "json3", "url": "https://subs.test/ar_auto.json3"}],
            "en": [{"ext": "json3", "url": "https://subs.test/en_auto.json3"}],
        },
    }
    fetched: list[str] = []

    def fake_fetcher(url: str) -> str:
        fetched.append(url)
        return json.dumps({"events": [{"tStartMs": 1000, "dDurationMs": 1000, "segs": [{"utf8": "Hello"}]}]})

    _, transcript = parse_heatmap_and_transcript(ar_sub, subtitle_fetcher=fake_fetcher)
    assert fetched == ["https://subs.test/en_auto.json3"]
    assert transcript == [{"startSec": 1.0, "endSec": 2.0, "text": "Hello"}]

    ar_only = {
        "id": "vid2",
        "subtitles": {"ar": [{"ext": "json3", "url": "https://subs.test/ar.json3"}]},
        "automatic_captions": {"ar": [{"ext": "json3", "url": "https://subs.test/ar_auto.json3"}]},
    }
    fetched.clear()
    _, ar_only_transcript = parse_heatmap_and_transcript(ar_only, subtitle_fetcher=fake_fetcher)
    assert fetched == []
    assert ar_only_transcript == []


def test_fetch_video_context_uses_ydl_without_downloading() -> None:
    captured: dict[str, Any] = {}

    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            captured["opts"] = opts

        def __enter__(self) -> FakeYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            captured["url"] = url
            captured["download"] = download
            return {
                "id": "dQw4w9WgXcQ",
                "title": "Test VOD",
                "duration": 321.5,
                "heatmap": [{"start_time": 5.0, "end_time": 15.0, "value": 0.85}],
            }

    meta = fetch_video_context(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ydl_factory=FakeYDL,
    )
    assert isinstance(meta, VideoMetadata)
    assert meta.video_id == "dQw4w9WgXcQ"
    assert meta.title == "Test VOD"
    assert meta.duration_sec == 321.5
    assert meta.heatmap == [HeatmapPoint(start_sec=5.0, end_sec=15.0, value=0.85)]
    assert meta.transcript_segments == []
    assert captured["download"] is False
    assert captured["opts"]["skip_download"] is True
    assert captured["opts"]["writesubtitles"] is True
    assert captured["opts"]["writeautomaticsub"] is True
    assert captured["opts"]["noplaylist"] is True


def test_fetch_video_context_raises_app_error_on_invalid_url_or_yt_dlp_failure() -> None:
    with pytest.raises(AppError) as bad_url_err:
        fetch_video_context("https://example.com/nope")
    assert bad_url_err.value.status_code == 400

    class FailingYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> FailingYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            raise RuntimeError("yt-dlp error")

    with pytest.raises(AppError) as ydl_err:
        fetch_video_context(
            "https://youtu.be/dQw4w9WgXcQ",
            ydl_factory=FailingYDL,
        )
    assert ydl_err.value.status_code == 502


def test_download_clip_segment_validates_range_and_configures_yt_dlp(tmp_path: Path) -> None:
    out_file = tmp_path / "clips" / "clip-1.mp4"

    with pytest.raises(AppError):
        download_clip_segment(
            "https://youtu.be/dQw4w9WgXcQ",
            start_sec=-1.0,
            end_sec=10.0,
            output_path=out_file,
            ffmpeg_path=None,
        )

    with pytest.raises(AppError):
        download_clip_segment(
            "https://youtu.be/dQw4w9WgXcQ",
            start_sec=20.0,
            end_sec=20.0,
            output_path=out_file,
            ffmpeg_path=None,
        )

    captured: dict[str, Any] = {}

    class FakeDownloadYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            captured["opts"] = opts

        def __enter__(self) -> FakeDownloadYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def download(self, urls: list[str]) -> int:
            captured["urls"] = urls
            Path(captured["opts"]["outtmpl"]).write_bytes(b"mp4-bytes")
            return 0

    ffmpeg_bin = tmp_path / "bin" / "ffmpeg.exe"
    result = download_clip_segment(
        "https://youtu.be/dQw4w9WgXcQ",
        start_sec=12.5,
        end_sec=42.5,
        output_path=out_file,
        ffmpeg_path=str(ffmpeg_bin),
        ydl_factory=FakeDownloadYDL,
    )

    assert result == out_file
    assert out_file.exists()
    opts = captured["opts"]
    assert opts["force_keyframes_at_cuts"] is True
    assert opts["noplaylist"] is True
    assert opts["outtmpl"] == str(out_file)
    assert opts["merge_output_format"] == "mp4"
    assert opts["format"] == "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b"
    assert opts["ffmpeg_location"] == str(ffmpeg_bin.parent)
    ranges = list(opts["download_ranges"]({"duration": 600}, None))
    assert ranges == [{"start_time": 12.5, "end_time": 42.5}]


def test_default_subtitle_fetcher_rejects_non_http_and_caps_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        _default_subtitle_fetcher("file:///etc/passwd")

    with pytest.raises(ValueError):
        _default_subtitle_fetcher("https:///missing-host")

    read_sizes: list[int] = []

    class FakeResp:
        def __enter__(self) -> FakeResp:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self, n: int = -1) -> bytes:
            read_sizes.append(n)
            return b"WEBVTT\n\n"

    monkeypatch.setattr("app.services.youtube.urlopen", lambda _req, timeout=15: FakeResp())
    assert _default_subtitle_fetcher("https://subs.test/sub.vtt") == "WEBVTT\n\n"
    assert read_sizes == [5 * 1024 * 1024]


def test_download_clip_segment_rejects_invalid_url_and_handles_502_failures(tmp_path: Path) -> None:
    out_file = tmp_path / "clips" / "fail.mp4"

    with pytest.raises(AppError) as bad_url:
        download_clip_segment(
            "https://example.com/not-youtube",
            start_sec=0.0,
            end_sec=10.0,
            output_path=out_file,
            ffmpeg_path=None,
        )
    assert bad_url.value.status_code == 400
    assert bad_url.value.code == "INVALID_YOUTUBE_URL"

    class FailingYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> FailingYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def download(self, _urls: list[str]) -> int:
            raise RuntimeError("yt-dlp network failure")

    with pytest.raises(AppError) as ydl_err:
        download_clip_segment(
            "https://youtu.be/dQw4w9WgXcQ",
            start_sec=0.0,
            end_sec=10.0,
            output_path=out_file,
            ffmpeg_path=None,
            ydl_factory=FailingYDL,
        )
    assert ydl_err.value.status_code == 502

    class NoOutputYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> NoOutputYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def download(self, _urls: list[str]) -> int:
            return 0

    with pytest.raises(AppError) as missing_err:
        download_clip_segment(
            "https://youtu.be/dQw4w9WgXcQ",
            start_sec=0.0,
            end_sec=10.0,
            output_path=out_file,
            ffmpeg_path=None,
            ydl_factory=NoOutputYDL,
        )
    assert missing_err.value.status_code == 502


def test_parse_heatmap_and_json3_handles_non_finite_and_null_fields() -> None:
    info = {
        "id": "dQw4w9WgXcQ",
        "heatmap": [
            {"start_time": float("nan"), "end_time": 10.0, "value": 0.5},
            {"start_time": 0.0, "end_time": float("inf"), "value": 0.5},
            {"start_time": 10.0, "end_time": 20.0, "value": float("nan")},
            {"start_time": 20.0, "end_time": 30.0, "value": 0.75},
        ],
        "subtitles": {
            "en": [
                {
                    "ext": "json3",
                    "data": json.dumps(
                        {
                            "events": [
                                {
                                    "tStartMs": None,
                                    "dDurationMs": None,
                                    "segs": [{"utf8": "Intro"}],
                                }
                            ]
                        }
                    ),
                }
            ]
        },
    }
    heatmap, transcript = parse_heatmap_and_transcript(info)
    assert heatmap == [HeatmapPoint(start_sec=20.0, end_sec=30.0, value=0.75)]
    assert transcript == [{"startSec": 0.0, "endSec": 0.0, "text": "Intro"}]


def test_ytdlp_cookie_options_file_browser_and_missing_file(tmp_path: Path) -> None:
    captured: list[dict[str, Any]] = []
    cookies_file = tmp_path / "youtube_cookies.txt"
    orig_content = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tGPS\t1\n"
    cookies_file.write_text(orig_content, encoding="utf-8")
    out_file = tmp_path / "seg.mp4"
    seen_cookie_contents: list[str] = []

    class CaptureYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts
            captured.append(opts)

        def __enter__(self) -> CaptureYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            cf = self.opts.get("cookiefile")
            if cf:
                seen_cookie_contents.append(Path(cf).read_text(encoding="utf-8"))
                Path(cf).write_text("MUTATED_BY_YTDLP", encoding="utf-8")
            return {"id": "dQw4w9WgXcQ", "title": "Test", "duration": 60}

        def download(self, _urls: list[str]) -> int:
            cf = self.opts.get("cookiefile")
            if cf:
                seen_cookie_contents.append(Path(cf).read_text(encoding="utf-8"))
                Path(cf).write_text("MUTATED_BY_YTDLP", encoding="utf-8")
            out_file.write_bytes(b"mp4")
            return 0

    fetch_video_context(
        "https://youtu.be/dQw4w9WgXcQ",
        ydl_factory=CaptureYDL,
        cookies_file=str(cookies_file),
    )
    meta_cf = Path(captured[-1]["cookiefile"])
    assert str(meta_cf) != str(cookies_file)
    assert not meta_cf.exists()
    assert seen_cookie_contents[-1] == orig_content
    assert cookies_file.read_text(encoding="utf-8") == orig_content
    assert captured[-1]["ignore_no_formats_error"] is True
    assert "node" in captured[-1]["js_runtimes"]
    assert "ejs:github" in captured[-1]["remote_components"]
    assert "cookiesfrombrowser" not in captured[-1]

    download_clip_segment(
        "https://youtu.be/dQw4w9WgXcQ",
        start_sec=0.0,
        end_sec=10.0,
        output_path=out_file,
        ffmpeg_path=None,
        ydl_factory=CaptureYDL,
        cookies_file=str(cookies_file),
    )
    dl_cf = Path(captured[-1]["cookiefile"])
    assert str(dl_cf) != str(cookies_file)
    assert not dl_cf.exists()
    assert seen_cookie_contents[-1] == orig_content
    assert cookies_file.read_text(encoding="utf-8") == orig_content
    assert "node" in captured[-1]["js_runtimes"]
    assert "ejs:github" in captured[-1]["remote_components"]

    with pytest.raises(AppError) as missing_err:
        fetch_video_context(
            "https://youtu.be/dQw4w9WgXcQ",
            ydl_factory=CaptureYDL,
            cookies_file=str(tmp_path / "missing_cookies.txt"),
        )
    assert missing_err.value.status_code == 400
    assert missing_err.value.code == "CONFIG_ERROR"

    fetch_video_context(
        "https://youtu.be/dQw4w9WgXcQ",
        ydl_factory=CaptureYDL,
        cookies_from_browser="firefox",
    )
    assert captured[-1]["cookiesfrombrowser"] == ("firefox",)

    fetch_video_context(
        "https://youtu.be/dQw4w9WgXcQ",
        ydl_factory=CaptureYDL,
        cookies_from_browser="edge:Profile 1",
    )
    assert captured[-1]["cookiesfrombrowser"] == ("edge", "Profile 1")


def test_download_clip_segment_adds_ffmpeg_dir_to_path_for_ytdlp_partial_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    custom_bin = tmp_path / "custom_bin"
    custom_bin.mkdir()
    ffmpeg_bin = custom_bin / "ffmpeg.exe"
    ffmpeg_bin.write_bytes(b"exe")
    out_file = tmp_path / "seg.mp4"

    monkeypatch.setenv("PATH", "")
    prior_ctx = FFmpegPostProcessor._ffmpeg_location.get()
    seen: dict[str, Any] = {}

    class CaptureYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            seen["opts"] = opts

        def __enter__(self) -> CaptureYDL:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def download(self, _urls: list[str]) -> int:
            seen["path_entries"] = os.environ.get("PATH", "").split(os.pathsep)
            seen["ctx_location"] = FFmpegPostProcessor._ffmpeg_location.get()
            out_file.write_bytes(b"mp4")
            return 0

    download_clip_segment(
        "https://youtu.be/dQw4w9WgXcQ",
        start_sec=0.0,
        end_sec=10.0,
        output_path=out_file,
        ffmpeg_path=str(ffmpeg_bin),
        ydl_factory=CaptureYDL,
    )

    assert seen["opts"]["ffmpeg_location"] == str(custom_bin)
    assert str(custom_bin) in seen["path_entries"]
    assert seen["ctx_location"] == str(custom_bin)
    assert FFmpegPostProcessor._ffmpeg_location.get() == prior_ctx
