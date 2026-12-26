from __future__ import annotations

from pathlib import Path, PureWindowsPath
from subprocess import CompletedProcess

import pytest

from app.schemas import AppError, SubtitleCue, WordTiming
from app.services.renderer import build_ffmpeg_command, render_streamer_short


def _make_cue() -> SubtitleCue:
    return SubtitleCue(
        id="c1",
        startSec=0.2,
        endSec=1.8,
        text="Không thể tin nổi!",
        words=[
            WordTiming(word="Không", startSec=0.2, endSec=0.5),
            WordTiming(word="thể", startSec=0.5, endSec=0.8),
            WordTiming(word="tin", startSec=0.8, endSec=1.2),
            WordTiming(word="nổi!", startSec=1.2, endSec=1.8),
        ],
    )


def _get_flag_value(cmd: list[str], flag: str) -> str:
    idx = cmd.index(flag)
    return cmd[idx + 1]


def test_build_ffmpeg_command_required_output_flags_and_windows_path_escaping():
    cmd = build_ffmpeg_command(
        input_path=Path(r"C:\media\clip.mp4"),
        output_path=Path(r"C:\outputs\short.mp4"),
        hook_file=PureWindowsPath(r"C:\temp\job 1\hook.txt"),  # type: ignore[arg-type]
        ass_path=PureWindowsPath(r"C:\temp\job 1\subs.ass"),  # type: ignore[arg-type]
        encoder="h264_nvenc",
        ffmpeg_path="ffmpeg",
    )

    assert cmd[0] == "ffmpeg"
    assert "-map" in cmd
    map_indices = [i for i, token in enumerate(cmd) if token == "-map"]
    assert [cmd[i + 1] for i in map_indices] == ["[outv]", "0:a?"]

    assert _get_flag_value(cmd, "-c:v") == "h264_nvenc"
    assert _get_flag_value(cmd, "-c:a") == "aac"
    assert _get_flag_value(cmd, "-b:a") == "192k"
    assert _get_flag_value(cmd, "-pix_fmt") == "yuv420p"
    assert _get_flag_value(cmd, "-movflags") == "+faststart"
    assert cmd[-1] == str(Path(r"C:\outputs\short.mp4"))

    fc = _get_flag_value(cmd, "-filter_complex")
    assert "[0:v]split=2[bg][fg];" in fc
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=28,eq=brightness=-0.12[bg_blur];" in fc
    assert "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled];" in fc
    assert "[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2[base]" in fc
    assert r"drawtext=textfile='C\:/temp/job 1/hook.txt':expansion=none:" in fc
    assert r"ass='C\:/temp/job 1/subs.ass'[outv]" in fc
    assert "\\" not in fc.replace(r"\:", "")


def test_build_ffmpeg_command_empty_hook_and_cues_omits_drawtext_and_ass():
    cmd = build_ffmpeg_command(
        input_path=Path("in.mp4"),
        output_path=Path("out.mp4"),
        hook_file=None,
        ass_path=None,
        encoder="libx264",
        ffmpeg_path="ffmpeg",
    )

    assert _get_flag_value(cmd, "-c:v") == "libx264"
    assert _get_flag_value(cmd, "-preset") == "veryfast"
    assert _get_flag_value(cmd, "-crf") == "20"

    fc = _get_flag_value(cmd, "-filter_complex")
    assert "[0:v]split=2[bg][fg];" in fc
    assert "[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2[outv]" in fc
    assert "drawtext=" not in fc
    assert "ass=" not in fc


def test_render_nvenc_fallback_to_libx264(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    output_file = tmp_path / "nested" / "short.mp4"

    calls: list[list[str]] = []

    def fake_runner(cmd: list[str], **kwargs) -> CompletedProcess[str]:
        calls.append(cmd)
        if _get_flag_value(cmd, "-c:v") == "h264_nvenc":
            return CompletedProcess(cmd, returncode=1, stdout="", stderr="nvenc unavailable")
        return CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    result = render_streamer_short(
        input_path=input_file,
        output_path=output_file,
        hook_text="",
        cues=[],
        ffmpeg_path="ffmpeg",
        prefer_nvenc=True,
        runner=fake_runner,
    )

    assert result == output_file
    assert output_file.parent.is_dir()
    assert len(calls) == 2
    assert _get_flag_value(calls[0], "-c:v") == "h264_nvenc"
    assert _get_flag_value(calls[1], "-c:v") == "libx264"
    assert _get_flag_value(calls[1], "-preset") == "veryfast"
    assert _get_flag_value(calls[1], "-crf") == "20"


def test_render_prefer_nvenc_false_uses_libx264_directly(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    output_file = tmp_path / "short.mp4"

    calls: list[list[str]] = []

    def fake_runner(cmd: list[str], **kwargs) -> CompletedProcess[str]:
        calls.append(cmd)
        return CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    render_streamer_short(
        input_path=input_file,
        output_path=output_file,
        hook_text="",
        cues=[],
        ffmpeg_path="ffmpeg",
        prefer_nvenc=False,
        runner=fake_runner,
    )

    assert len(calls) == 1
    assert _get_flag_value(calls[0], "-c:v") == "libx264"
    assert _get_flag_value(calls[0], "-preset") == "veryfast"
    assert _get_flag_value(calls[0], "-crf") == "20"


def test_render_raises_render_error_when_both_encoders_fail_or_ffmpeg_missing(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    output_file = tmp_path / "short.mp4"

    def always_fail(cmd: list[str], **kwargs) -> CompletedProcess[str]:
        return CompletedProcess(cmd, returncode=1, stdout="", stderr="encode failed")

    with pytest.raises(AppError) as exc_info:
        render_streamer_short(
            input_path=input_file,
            output_path=output_file,
            hook_text="",
            cues=[],
            ffmpeg_path="ffmpeg",
            prefer_nvenc=True,
            runner=always_fail,
        )
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "RENDER_ERROR"

    for bad_ffmpeg in (None, "", "   "):
        with pytest.raises(AppError) as missing_exc:
            render_streamer_short(
                input_path=input_file,
                output_path=output_file,
                hook_text="",
                cues=[],
                ffmpeg_path=bad_ffmpeg,
                runner=always_fail,
            )
        assert missing_exc.value.status_code == 500
        assert missing_exc.value.code == "RENDER_ERROR"


def test_render_missing_input_raises_media_not_found(tmp_path):
    with pytest.raises(AppError) as exc_info:
        render_streamer_short(
            input_path=tmp_path / "missing.mp4",
            output_path=tmp_path / "out.mp4",
            hook_text="Hook",
            cues=[],
            ffmpeg_path="ffmpeg",
        )
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "MEDIA_NOT_FOUND"


def test_render_hook_text_utf8_wrapping_ass_and_temp_cleanup(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    output_file = tmp_path / "short.mp4"

    hook = "100% real: 'không thể tin nổi!' {wow}"
    cues = [_make_cue()]

    captured_hook_path: list[Path] = []
    captured_ass_path: list[Path] = []
    captured_hook_contents: list[str] = []
    captured_ass_contents: list[str] = []

    def inspect_runner(cmd: list[str], **kwargs) -> CompletedProcess[str]:
        fc = _get_flag_value(cmd, "-filter_complex")
        assert "drawtext=textfile='" in fc
        assert ":expansion=none:" in fc
        assert "text='" not in fc
        assert "ass='" in fc
        assert fc.endswith("[outv]")

        hook_token = fc.split("drawtext=textfile='", 1)[1].split("'", 1)[0]
        ass_token = fc.split("ass='", 1)[1].split("'", 1)[0]

        hook_path = Path(hook_token.replace(r"\:", ":"))
        ass_path = Path(ass_token.replace(r"\:", ":"))

        assert hook_path.is_file()
        assert ass_path.is_file()

        hook_bytes = hook_path.read_bytes()
        assert not hook_bytes.startswith(b"\xef\xbb\xbf")
        hook_content = hook_bytes.decode("utf-8")

        captured_hook_path.append(hook_path)
        captured_ass_path.append(ass_path)
        captured_hook_contents.append(hook_content)
        captured_ass_contents.append(ass_path.read_text(encoding="utf-8-sig"))

        return CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    render_streamer_short(
        input_path=input_file,
        output_path=output_file,
        hook_text=hook,
        cues=cues,
        ffmpeg_path="ffmpeg",
        prefer_nvenc=False,
        runner=inspect_runner,
    )

    assert len(captured_hook_contents) == 1
    lines = captured_hook_contents[0].splitlines()
    assert len(lines) >= 2
    assert all(len(line) <= 26 for line in lines)
    assert " ".join(lines) == hook

    assert "[Script Info]" in captured_ass_contents[0]
    assert "Dialogue:" in captured_ass_contents[0]

    # Temporary artifacts must be cleaned up after runner completes
    assert not captured_hook_path[0].exists()
    assert not captured_ass_path[0].exists()


def test_render_passes_utf8_encoding_kwargs_and_trims_long_stderr(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    output_file = tmp_path / "short.mp4"

    seen_kwargs: list[dict[str, object]] = []
    long_stderr = "prefix-" + ("a" * 700) + "-TAIL_MARKER"

    def capturing_runner(cmd: list[str], **kwargs) -> CompletedProcess[str]:
        seen_kwargs.append(kwargs)
        return CompletedProcess(cmd, returncode=1, stdout="", stderr=long_stderr)

    with pytest.raises(AppError) as exc_info:
        render_streamer_short(
            input_path=input_file,
            output_path=output_file,
            hook_text="",
            cues=[],
            ffmpeg_path="ffmpeg",
            prefer_nvenc=False,
            runner=capturing_runner,
        )

    assert len(seen_kwargs) == 1
    assert seen_kwargs[0]["capture_output"] is True
    assert seen_kwargs[0]["text"] is True
    assert seen_kwargs[0]["encoding"] == "utf-8"
    assert seen_kwargs[0]["errors"] == "replace"
    assert seen_kwargs[0]["check"] is False

    msg = exc_info.value.message
    assert msg.endswith("-TAIL_MARKER")
    assert "prefix-" not in msg
    assert len(msg.removeprefix("FFmpeg render failed: ")) <= 500


def test_build_ffmpeg_command_supports_16_9_1_1_and_9_16_frame_ratios(tmp_path):
    input_file = tmp_path / "segment.mp4"
    input_file.write_bytes(b"fake-mp4")
    cues = [_make_cue()]

    captured: dict[str, dict[str, str]] = {}

    for ratio in ("16:9", "1:1", "9:16"):
        out_file = tmp_path / f"out_{ratio.replace(':', '_')}.mp4"
        seen: dict[str, str] = {}

        def fake_runner(cmd: list[str], **kwargs) -> CompletedProcess[str]:
            fc = _get_flag_value(cmd, "-filter_complex")
            seen["fc"] = fc
            match_ass = [tok for tok in fc.split(",") if tok.startswith("ass='")]
            if match_ass:
                raw_path = match_ass[0][len("ass='") :].split("'", 1)[0].replace(r"\:", ":")
                seen["ass"] = Path(raw_path).read_text(encoding="utf-8-sig")
            return CompletedProcess(cmd, returncode=0, stdout="", stderr="")

        render_streamer_short(
            input_path=input_file,
            output_path=out_file,
            hook_text="Clip highlight test",
            cues=cues,
            ffmpeg_path="ffmpeg",
            prefer_nvenc=False,
            frame_ratio=ratio,
            runner=fake_runner,
        )
        captured[ratio] = seen

    # 16:9 keeps blurred video-frame background with lower hook & higher subtitles
    assert "[0:v]split=2[bg][fg];" in captured["16:9"]["fc"]
    assert "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled]" in captured["16:9"]["fc"]
    assert ":y=460-text_h/2:" in captured["16:9"]["fc"]
    assert ",380," in captured["16:9"]["ass"]

    # 1:1 center-crops square video onto blurred video-frame background
    assert "[0:v]split=2[bg][fg];" in captured["1:1"]["fc"]
    assert "crop='min(iw,ih)':'min(iw,ih)',scale=1080:1080[fg_scaled]" in captured["1:1"]["fc"]
    assert ":y=240-text_h/2:" in captured["1:1"]["fc"]
    assert ",230," in captured["1:1"]["ass"]

    # 9:16 fills the entire vertical canvas without background split
    assert "[bg_blur]" not in captured["9:16"]["fc"]
    assert "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920[base]" in captured["9:16"]["fc"]
    assert ":y=260-text_h/2:" in captured["9:16"]["fc"]
    assert ",320," in captured["9:16"]["ass"]
