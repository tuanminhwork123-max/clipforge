from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from app.schemas import AppError, SubtitleCue, WordTiming
from app.services import transcriber
from app.services.subtitles import build_ass_subtitles
from app.services.transcriber import transcribe_segment


def test_build_ass_escapes_braces_backslashes_newlines_and_preserves_diacritics(tmp_path):
    cues = [
        SubtitleCue(
            id="c1",
            startSec=0.5,
            endSec=2.4,
            text="Anh ấy {thật sự} làm vậy luôn 100%!",
            words=[
                WordTiming(word="Anh", startSec=0.5, endSec=0.8),
                WordTiming(word="ấy", startSec=0.8, endSec=1.1),
            ],
        ),
        SubtitleCue(
            id="c2",
            startSec=2.5,
            endSec=4.0,
            text="Dòng một\nC:\\clip\\test",
            words=[],
        ),
    ]
    out = tmp_path / "nested" / "subs.ass"
    result = build_ass_subtitles(cues, out)

    assert result == out
    raw_bytes = out.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")

    content = out.read_text(encoding="utf-8-sig")
    assert "[Script Info]" in content
    assert "PlayResX: 1080" in content
    assert "PlayResY: 1920" in content
    assert "[V4+ Styles]" in content
    assert ",240," in content
    assert "&H0000FFFF" in content
    assert "&H00FFFFFF" in content
    assert "[Events]" in content

    dialogue_lines = [line for line in content.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2

    # Vietnamese diacritics preserved & braces/backslashes/newlines escaped
    assert "Anh ấy" in dialogue_lines[0]
    assert r"\{thật sự\}" in dialogue_lines[0]
    assert re.search(r"(?<!\\)\{thật", dialogue_lines[0]) is None
    assert "100%!" in dialogue_lines[0]

    assert r"Dòng một\NC:\\clip\\test" in dialogue_lines[1]


def test_build_ass_wraps_long_lines_with_newline_marker(tmp_path):
    long_text = "Đây là một câu phụ đề rất dài cần phải xuống dòng gọn gàng trên màn hình dọc"
    cues = [
        SubtitleCue(
            id="c1",
            startSec=0.0,
            endSec=3.5,
            text=long_text,
            words=[],
        )
    ]
    out = tmp_path / "wrapped.ass"
    build_ass_subtitles(cues, out)

    content = out.read_text(encoding="utf-8-sig")
    dialogue = next(line for line in content.splitlines() if line.startswith("Dialogue:"))
    payload = dialogue.split(",", maxsplit=9)[9]
    assert r"\N" in payload
    for part in payload.split(r"\N"):
        assert len(part) <= 34


def test_build_ass_word_level_karaoke_and_manual_edit_fallback(tmp_path):
    words = [
        WordTiming(word=" Chào", startSec=0.0, endSec=0.3),
        WordTiming(word="mừng", startSec=0.3, endSec=0.6),
        WordTiming(word="anh", startSec=0.6, endSec=0.9),
        WordTiming(word="em", startSec=0.9, endSec=1.2),
        WordTiming(word="đã", startSec=1.2, endSec=1.5),
        WordTiming(word="quay", startSec=1.5, endSec=1.8),
        WordTiming(word="trở", startSec=1.8, endSec=2.1),
        WordTiming(word="lại", startSec=2.1, endSec=2.4),
        WordTiming(word="kênh", startSec=2.4, endSec=2.7),
        WordTiming(word="này!", startSec=2.7, endSec=3.0),
    ]
    cues = [
        SubtitleCue(
            id="c1",
            startSec=0.0,
            endSec=3.0,
            text="Chào mừng anh em đã quay trở lại kênh này!",
            words=words,
        ),
        SubtitleCue(
            id="c2",
            startSec=3.2,
            endSec=4.5,
            text="Edited manually without words",
            words=[],
        ),
    ]
    out = tmp_path / "karaoke.ass"
    build_ass_subtitles(cues, out)

    content = out.read_text(encoding="utf-8-sig")
    dialogues = [line for line in content.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == 2

    # First cue uses unescaped \k karaoke tags and wraps long text
    assert r"{\k30}Chào" in dialogues[0]
    assert r"\{\k" not in dialogues[0]
    assert r"\N" in dialogues[0]

    # Second cue uses plain text fallback without \k tags
    assert r"\k" not in dialogues[1]
    assert dialogues[1].endswith(",,Edited manually without words")


def test_build_ass_empty_cues_writes_valid_header_with_zero_dialogues(tmp_path):
    out = tmp_path / "sub" / "empty.ass"
    build_ass_subtitles([], out)

    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    content = out.read_text(encoding="utf-8-sig")
    assert "[Script Info]" in content
    assert "PlayResX: 1080" in content
    assert "PlayResY: 1920" in content
    assert "[V4+ Styles]" in content
    assert "[Events]" in content
    assert "Dialogue:" not in content


def test_build_ass_formats_centisecond_timestamps_without_overflow(tmp_path):
    cues = [
        SubtitleCue(
            id="c1",
            startSec=59.999,
            endSec=3661.25,
            text="Timestamp check",
            words=[],
        )
    ]
    out = tmp_path / "times.ass"
    build_ass_subtitles(cues, out)
    content = out.read_text(encoding="utf-8-sig")
    dialogue = next(line for line in content.splitlines() if line.startswith("Dialogue:"))
    assert "Dialogue: 0,0:01:00.00,1:01:01.25,Default," in dialogue


def test_transcribe_segment_raises_404_when_media_missing(tmp_path):
    missing = tmp_path / "missing.mp4"
    with pytest.raises(AppError) as exc_info:
        transcribe_segment(missing)

    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "MEDIA_NOT_FOUND"


def test_transcribe_segment_groups_words_with_punctuation_and_pause_breaks(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"fake-media")

    def make_word(text: str, start: float, end: float, prob: float = 0.95):
        return SimpleNamespace(word=text, start=start, end=end, probability=prob)

    seg1_words = [
        make_word(f" w{i}", i * 0.2, (i + 1) * 0.2)
        for i in range(10)
    ]
    seg2_words = [
        make_word(" Quá", 2.5, 2.7),
        make_word("đỉnh!", 2.7, 3.0),
        make_word(" Anh", 3.1, 3.3),
        make_word("em", 3.3, 3.5),
        make_word("thấy", 3.5, 3.7),
        make_word("sao", 3.7, 3.9),
    ]
    seg3_words = [
        make_word(" Đợi", 4.0, 4.2),
        make_word("chút", 4.2, 4.4),
        # 0.8s pause (> 0.6s) triggers chunk boundary
        make_word(" được", 5.2, 5.4),
        make_word("rồi", 5.4, 5.6),
    ]

    segments = [
        SimpleNamespace(start=0.0, end=2.0, text="w0..w9", words=seg1_words),
        SimpleNamespace(start=2.5, end=3.9, text="Quá đỉnh! Anh em thấy sao", words=seg2_words),
        SimpleNamespace(start=4.0, end=5.6, text="Đợi chút được rồi", words=seg3_words),
    ]

    calls: list[tuple[str, int, bool, str | None]] = []

    class FakeModel:
        def transcribe(
            self,
            path: str,
            *,
            language: str | None = None,
            beam_size: int = 5,
            word_timestamps: bool = True,
        ):
            calls.append((path, beam_size, word_timestamps, language))
            return iter(segments), SimpleNamespace(language="en")

    cues = transcribe_segment(media, whisper_model=FakeModel())

    assert calls == [(str(media), 5, True, "en")]
    assert [cue.text for cue in cues] == [
        "w0 w1 w2 w3 w4 w5",
        "w6 w7 w8 w9",
        "Quá đỉnh!",
        "Anh em thấy sao",
        "Đợi chút",
        "được rồi",
    ]
    assert cues[0].start_sec == 0.0
    assert cues[0].end_sec == 1.2
    assert len(cues[0].words) == 6
    assert cues[0].words[0].word == "w0"
    assert cues[0].words[0].probability == 0.95
    assert all(cue.id for cue in cues)


def test_transcribe_segment_falls_back_to_segment_level_without_words(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"fake-media")

    segments = [
        SimpleNamespace(start=1.25, end=3.75, text="  Segment fallback text  ", words=None),
        SimpleNamespace(start=4.0, end=5.0, text="   ", words=[]),
    ]

    class FakeModel:
        def transcribe(self, path: str, **kwargs):
            return segments, SimpleNamespace(language="vi")

    cues = transcribe_segment(media, whisper_model=FakeModel())
    assert len(cues) == 1
    assert cues[0].start_sec == 1.25
    assert cues[0].end_sec == 3.75
    assert cues[0].text == "Segment fallback text"
    assert cues[0].words == []


def test_transcribe_segment_caches_cuda_model_and_falls_back_to_cpu(tmp_path, monkeypatch):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"fake-media")

    monkeypatch.setattr(transcriber, "_MODEL_CACHE", {})
    init_calls: list[tuple[str, str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, device: str = "auto", compute_type: str = "default"):
            init_calls.append((model_name, device, compute_type))
            if model_name == "cpu-fallback-model" and device == "cuda":
                raise RuntimeError("CUDA not available")
            self.device = device

        def transcribe(self, path: str, **kwargs):
            return [SimpleNamespace(start=0.0, end=1.0, text=f"from-{self.device}", words=[])], None

    monkeypatch.setattr(transcriber, "WhisperModel", FakeWhisperModel)

    # First call initializes CUDA model and caches it; second call reuses cache
    cues_1 = transcribe_segment(media, model_name="medium")
    cues_2 = transcribe_segment(media, model_name="medium")
    assert cues_1[0].text == "from-cuda"
    assert cues_2[0].text == "from-cuda"
    assert init_calls == [("medium", "cuda", "int8_float16")]

    # Second model raises on CUDA -> falls back to cpu/int8 and caches it
    cues_cpu_1 = transcribe_segment(media, model_name="cpu-fallback-model")
    cues_cpu_2 = transcribe_segment(media, model_name="cpu-fallback-model")
    assert cues_cpu_1[0].text == "from-cpu"
    assert cues_cpu_2[0].text == "from-cpu"
    assert init_calls == [
        ("medium", "cuda", "int8_float16"),
        ("cpu-fallback-model", "cuda", "int8_float16"),
        ("cpu-fallback-model", "cpu", "int8"),
    ]


def test_transcribe_segment_decodes_via_ffmpeg_and_falls_back_on_runtime_cuda_error(
    tmp_path, monkeypatch
):
    import numpy as np

    media = tmp_path / "clip.mp4"
    media.write_bytes(b"fake-media")
    monkeypatch.setattr(transcriber, "_MODEL_CACHE", {})

    ffmpeg_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        ffmpeg_cmds.append(cmd)
        pcm = np.array([0.25, -0.25, 0.5, -0.5], dtype=np.float32).tobytes()
        return SimpleNamespace(returncode=0, stdout=pcm, stderr=b"")

    monkeypatch.setattr(transcriber.subprocess, "run", fake_run)

    init_calls: list[tuple[str, str]] = []
    inputs_seen: list[object] = []

    class FakeRuntimeCudaFailModel:
        def __init__(self, model_name: str, device: str = "auto", compute_type: str = "default"):
            init_calls.append((model_name, device))
            self.device = device

        def transcribe(self, audio_input, **kwargs):
            inputs_seen.append(audio_input)
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return [SimpleNamespace(start=0.0, end=1.0, text="cpu runtime fallback", words=[])], None

    monkeypatch.setattr(transcriber, "WhisperModel", FakeRuntimeCudaFailModel)

    cues = transcribe_segment(media, model_name="base", ffmpeg_path="bin/ffmpeg.exe")
    assert cues[0].text == "cpu runtime fallback"
    assert init_calls == [("base", "cuda"), ("base", "cpu")]
    assert len(ffmpeg_cmds) == 1
    assert isinstance(inputs_seen[0], np.ndarray)
    assert inputs_seen[0].dtype == np.float32
