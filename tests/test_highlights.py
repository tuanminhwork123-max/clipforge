from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.schemas import AppError, HeatmapPoint
from app.services.highlights import (
    ClipSuggestion,
    HighlightResponse,
    find_streamer_highlights,
)
from app.services.youtube import VideoMetadata


def _sample_heatmap() -> list[HeatmapPoint]:
    return [
        HeatmapPoint(start_sec=80.0, end_sec=90.0, value=0.45),
        HeatmapPoint(start_sec=90.0, end_sec=100.0, value=0.98),
        HeatmapPoint(start_sec=200.0, end_sec=210.0, value=0.87),
    ]


def _sample_transcript() -> list[dict[str, Any]]:
    return [
        {"startSec": 85.0, "endSec": 92.0, "text": "WAIT NO WAY HE JUST DID THAT"},
        {"startSec": 92.0, "endSec": 100.0, "text": "CHAT ARE YOU SEEING THIS?!"},
    ]


def test_find_streamer_highlights_parses_clamps_and_trims() -> None:
    meta = VideoMetadata(
        video_id="vid1",
        title="Speed loses it live",
        duration_sec=200.0,
        heatmap=_sample_heatmap(),
        transcript_segments=_sample_transcript(),
    )
    fake_parsed = HighlightResponse(
        clips=[
            ClipSuggestion(
                title="  Rage moment  ",
                start_sec=-10.0,
                end_sec=75.0,
                viral_score=120,
                reason="  Huge heatmap spike + screaming  ",
                hook_options=[
                    "  BRO ACTUALLY BROKE THE SETUP ",
                    "",
                    "WAIT FOR THE LAST 3 SECONDS",
                    "CHAT COULD NOT BELIEVE THIS",
                ],
            ),
            ClipSuggestion(
                title="Clamped to end",
                start_sec=130.0,
                end_sec=250.0,
                viral_score=-5,
                reason="Late climax",
                hook_options=["HE LOST IT AT THE END", "WATCH THE FACECAM", "NO WAY THAT LANDED"],
            ),
            ClipSuggestion(
                title="Invalid reversed clip",
                start_sec=120.0,
                end_sec=100.0,
                viral_score=80,
                reason="Bad range",
                hook_options=["A", "B", "C"],
            ),
            ClipSuggestion(
                title="Out of bounds zero length",
                start_sec=210.0,
                end_sec=240.0,
                viral_score=70,
                reason="Past end",
                hook_options=["A", "B", "C"],
            ),
            ClipSuggestion(
                title="Trimmed third valid clip",
                start_sec=20.0,
                end_sec=95.0,
                viral_score=75,
                reason="Should be trimmed by max_clips=2",
                hook_options=["A", "B", "C"],
            ),
        ]
    )

    captured_kwargs: dict[str, Any] = {}

    def fake_generate_content(**kwargs: Any) -> Any:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(parsed=fake_parsed)

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    results = find_streamer_highlights(
        meta,
        api_key="test-key",
        max_clips=2,
        client=fake_client,
    )

    assert captured_kwargs["model"] == "gemini-3.5-flash-lite"
    assert captured_kwargs["config"] == {
        "response_mime_type": "application/json",
        "response_schema": HighlightResponse,
    }

    assert len(results) == 2

    first = results[0]
    assert isinstance(first, ClipSuggestion)
    assert first.title == "Rage moment"
    assert first.start_sec == 0.0
    assert first.end_sec == 75.0
    assert first.viral_score == 100
    assert first.reason == "Huge heatmap spike + screaming"
    assert first.hook_options == [
        "BRO ACTUALLY BROKE THE SETUP",
        "WAIT FOR THE LAST 3 SECONDS",
        "CHAT COULD NOT BELIEVE THIS",
    ]

    second = results[1]
    assert second.start_sec == 130.0
    assert second.end_sec == 200.0
    assert second.viral_score == 0

    dumped = first.model_dump(by_alias=True)
    assert set(dumped.keys()) == {
        "title",
        "startSec",
        "endSec",
        "viralScore",
        "reason",
        "hookOptions",
    }


def test_find_streamer_highlights_heatmap_only_succeeds() -> None:
    meta = VideoMetadata(
        video_id="vid_heat",
        title="No Captions Stream",
        duration_sec=300.0,
        heatmap=_sample_heatmap(),
        transcript_segments=[],
    )
    fake_parsed = HighlightResponse(
        clips=[
            ClipSuggestion(
                title="Peak spike",
                start_sec=60.0,
                end_sec=140.0,
                viral_score=91,
                reason="Strong heatmap spike",
                hook_options=[
                    "EVERYONE REPLAYED THIS EXACT SECOND",
                    "WATCH CHAT EXPLODE RIGHT HERE",
                    "THIS MOMENT BROKE THE STREAM",
                ],
            )
        ]
    )
    captured_prompts: list[str] = []

    def fake_generate_content(**kwargs: Any) -> Any:
        captured_prompts.append(str(kwargs["contents"]))
        return SimpleNamespace(parsed=fake_parsed)

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    results = find_streamer_highlights(meta, api_key="k", client=fake_client)
    assert len(results) == 1
    assert len(captured_prompts) == 1
    assert "No transcript available" in captured_prompts[0]


def test_find_streamer_highlights_transcript_only_succeeds() -> None:
    meta = VideoMetadata(
        video_id="vid_txt",
        title="No Heatmap Stream",
        duration_sec=300.0,
        heatmap=[],
        transcript_segments=_sample_transcript(),
    )
    fake_parsed = HighlightResponse(
        clips=[
            ClipSuggestion(
                title="Punchline clip",
                start_sec=50.0,
                end_sec=120.0,
                viral_score=88,
                reason="Funny reaction in transcript",
                hook_options=[
                    "HE IMMEDIATELY REGRETTED SAYING THIS",
                    "WAIT UNTIL HE SEES CHAT",
                    "THIS QUOTE AGED TERRIBLY FAST",
                ],
            )
        ]
    )
    captured_prompts: list[str] = []

    def fake_generate_content(**kwargs: Any) -> Any:
        captured_prompts.append(str(kwargs["contents"]))
        return SimpleNamespace(parsed=fake_parsed)

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    results = find_streamer_highlights(meta, api_key="k", client=fake_client)
    assert len(results) == 1
    assert len(captured_prompts) == 1
    assert "No Most Replayed heatmap" in captured_prompts[0]


def test_find_streamer_highlights_empty_heatmap_and_transcript_returns_empty_without_gemini() -> None:
    meta = VideoMetadata(
        video_id="vid_empty",
        title="Empty VOD",
        duration_sec=600.0,
        heatmap=[],
        transcript_segments=[],
    )
    called = False

    def fake_generate_content(**kwargs: Any) -> Any:
        nonlocal called
        called = True
        return SimpleNamespace(parsed=None)

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    results = find_streamer_highlights(meta, api_key="test-key", client=fake_client)
    assert results == []
    assert called is False

    # Also works without a Gemini API key when both heatmap and transcript are empty
    assert find_streamer_highlights(meta, api_key="", client=None) == []


@pytest.mark.parametrize("bad_key", ["", "   "])
def test_find_streamer_highlights_missing_api_key_raises_config_error(bad_key: str) -> None:
    meta = VideoMetadata(
        video_id="vid1",
        title="Test",
        duration_sec=300.0,
        heatmap=_sample_heatmap(),
        transcript_segments=_sample_transcript(),
    )

    with pytest.raises(AppError) as exc_info:
        find_streamer_highlights(meta, api_key=bad_key, client=None)

    err = exc_info.value
    assert err.status_code == 400
    assert err.code == "CONFIG_ERROR"
    assert "Gemini API key is required" in err.message


def test_find_streamer_highlights_empty_or_invalid_parsed_raises_502() -> None:
    meta = VideoMetadata(
        video_id="vid1",
        title="Test",
        duration_sec=300.0,
        heatmap=_sample_heatmap(),
        transcript_segments=_sample_transcript(),
    )

    for bad_parsed in (None, {}, "not-a-model"):
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **kw: SimpleNamespace(parsed=bad_parsed)
            )
        )
        with pytest.raises(AppError) as exc_info:
            find_streamer_highlights(meta, api_key="k", client=fake_client)
        assert exc_info.value.status_code == 502
        assert exc_info.value.code == "HIGHLIGHT_GENERATION_ERROR"


def test_find_streamer_highlights_sdk_error_raises_502() -> None:
    meta = VideoMetadata(
        video_id="vid1",
        title="Test",
        duration_sec=300.0,
        heatmap=_sample_heatmap(),
        transcript_segments=_sample_transcript(),
    )

    def boom(**kwargs: Any) -> Any:
        raise RuntimeError("503 Unavailable")

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=boom))

    with pytest.raises(AppError) as exc_info:
        find_streamer_highlights(meta, api_key="k", client=fake_client)

    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "HIGHLIGHT_GENERATION_ERROR"
    assert "503 Unavailable" in exc_info.value.message


def test_find_streamer_highlights_prompt_instructions_and_banned_cliches() -> None:
    meta = VideoMetadata(
        video_id="vid1",
        title="Chaos Ranked Stream",
        duration_sec=1800.0,
        heatmap=_sample_heatmap(),
        transcript_segments=_sample_transcript(),
    )
    captured: dict[str, Any] = {}

    def fake_generate_content(**kwargs: Any) -> Any:
        captured["prompt"] = kwargs["contents"]
        return SimpleNamespace(parsed=HighlightResponse(clips=[]))

    fake_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    find_streamer_highlights(meta, api_key="k", max_clips=8, client=fake_client)
    prompt = captured["prompt"]

    assert "Chaos Ranked Stream" in prompt
    assert "heatmap" in prompt.lower()
    assert "punchline" in prompt.lower() or "chaos" in prompt.lower()
    assert "60" in prompt and "120" in prompt
    assert "3" in prompt and "5–10" in prompt or "5-10" in prompt
    assert "Bạn có biết" in prompt
    assert "In this video" in prompt
    assert "Did you know" in prompt
    assert "strictly in natural English" in prompt
    assert "WAIT NO WAY HE JUST DID THAT" in prompt
    assert "90.0" in prompt or "90.0s" in prompt


def test_find_streamer_highlights_creates_genai_client_and_handles_zero_duration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meta = VideoMetadata(
        video_id="vid_zero",
        title="Unknown Duration Stream",
        duration_sec=0.0,
        heatmap=_sample_heatmap(),
        transcript_segments=[],
    )
    created_keys: list[str] = []
    fake_parsed = HighlightResponse(
        clips=[
            ClipSuggestion(
                title="Valid without upper clamp",
                start_sec=15.0,
                end_sec=95.0,
                viral_score=84,
                reason="Peak activity",
                hook_options=["H1", "H2", "H3"],
            ),
            ClipSuggestion(
                title="Non-finite dropped",
                start_sec=float("nan"),
                end_sec=50.0,
                viral_score=50,
                reason="Invalid",
                hook_options=["A", "B", "C"],
            ),
        ]
    )

    def fake_client_factory(*, api_key: str) -> Any:
        created_keys.append(api_key)
        return SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **kw: SimpleNamespace(parsed=fake_parsed)
            )
        )

    monkeypatch.setattr("app.services.highlights.genai.Client", fake_client_factory)

    results = find_streamer_highlights(meta, api_key="  live-key  ", client=None)

    assert created_keys == ["live-key"]
    assert len(results) == 1
    assert results[0].start_sec == 15.0
    assert results[0].end_sec == 95.0

